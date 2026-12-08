"""限定字段调整执行方案，保留原审批快照并记录真实变更。"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditService
from app.core.exceptions import (
    AppException,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from app.core.security.field_permissions import can_read_field, can_write_field
from app.modules.auth.models import User
from app.modules.auth.repository import PermissionRepository, RoleRepository
from app.modules.flow.actor import load_flow_actor
from app.modules.flow.line_events import LineEventRepository, LineEventType
from app.modules.flow.matrix import FlowActor
from app.modules.negotiation.models import Negotiation
from app.modules.negotiation.schemas import CooperationConditionsRequest
from app.modules.product.goods_models import GoodsStyleItem
from app.modules.product.models import Sku
from app.modules.promotion.freight_models import ReturnFreightPayment
from app.modules.promotion.models import Promotion, PromotionItem, PromotionPlatformPost
from app.modules.promotion.repository import PromotionItemRepository


def is_manager(actor: FlowActor) -> bool:
    return actor.is_star or actor.perms.has_explicit("negotiation.review", "approve")


def eligible(row: Negotiation | Promotion) -> bool:
    if isinstance(row, Negotiation):
        return row.status in ("主管待审", "待老板审核", "待补收货地址")
    return bool(
        row.is_active
        and row.completed_at is None
        and row.ship_status in ("待发货", "待打单")
        and row.shipped_at is None
        and row.publish_status == "未发布"
        and row.recall_status == "未召回"
        and row.settlement_status == "未核查"
        and row.actual_publish_date is None
        and not row.publish_url
    )


def can_adjust(row: Negotiation | Promotion, actor: FlowActor) -> bool:
    return bool(
        eligible(row)
        and actor.perms.has("negotiation", "write")
        and (
            is_manager(actor)
            or (
                row.pr_id == actor.user_id
                and (not isinstance(row, Negotiation) or row.status == "待补收货地址")
            )
        )
        and can_read_field("promotion", "quote_amount", actor.field_ctx)
        and can_write_field("promotion", "quote_amount", actor.field_ctx)
    )


async def full_sample_cost(session: AsyncSession, promotion: Promotion) -> Decimal | None:
    """按履约明细逐款计成本；promotion_item 按款式及部件分别记录一件。"""
    rows = (
        await session.execute(
            select(PromotionItem.style_id, PromotionItem.sku_id, PromotionItem.component_key).where(
                PromotionItem.tenant_id == promotion.tenant_id,
                PromotionItem.promotion_id == promotion.id,
            )
        )
    ).all()
    costs: dict[tuple[UUID, str], Decimal | None] = {}
    if promotion.goods_main_id:
        members = (
            await session.execute(
                select(
                    GoodsStyleItem.style_id,
                    GoodsStyleItem.component_key,
                    GoodsStyleItem.single_goods_cost,
                ).where(
                    GoodsStyleItem.tenant_id == promotion.tenant_id,
                    GoodsStyleItem.goods_main_id == promotion.goods_main_id,
                    GoodsStyleItem.is_active.is_(True),
                )
            )
        ).all()
        for style, component, value in members:
            costs[(style, component)] = value
    if not rows:
        if costs:
            return (
                sum((value for value in costs.values() if value is not None), Decimal(0))
                if all(v is not None for v in costs.values())
                else None
            )
        sku = await session.get(Sku, promotion.sku_id) if promotion.sku_id else None
        return sku.cost_price if sku else None
    total = Decimal(0)
    items = PromotionItemRepository(session)
    for style_id, sku_id, component_key in rows:
        value = costs.get((style_id, component_key))
        if value is None:
            if component_key:
                sku = await session.get(Sku, sku_id)
                value = sku.cost_price if sku else None
            else:
                value = await items.sample_cost([(style_id, sku_id)])
        if value is None:
            return None
        total += value
    return total


class CooperationConditionsService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def change(
        self, kind: str, identity: UUID, request: CooperationConditionsRequest, user: User
    ) -> None:
        # 先锁谈款再锁推广，与生成推广顺序一致；仓库锁同一推广记录。
        nstmt = select(Negotiation).where(Negotiation.tenant_id == user.tenant_id)
        nstmt = (
            nstmt.where(Negotiation.id == identity)
            if kind == "negotiation"
            else nstmt.where(Negotiation.promotion_id == identity)
        )
        n = await self.session.scalar(
            nstmt.with_for_update().execution_options(populate_existing=True)
        )
        pid = n.promotion_id if n else (identity if kind == "promotion" else None)
        p = (
            await self.session.scalar(
                select(Promotion)
                .where(Promotion.tenant_id == user.tenant_id, Promotion.id == pid)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if pid
            else None
        )
        target = p or n
        if target is None:
            raise ResourceNotFoundError()
        actor = await load_flow_actor(
            user.id, RoleRepository(self.session), PermissionRepository(self.session)
        )
        manager = is_manager(actor)
        if target.pr_id != user.id and not (manager and actor.perms.has("negotiation_all", "read")):
            raise ResourceNotFoundError()
        if not eligible(target):
            raise AppException(
                "仅主管审核、已批待补资料和实际未发货的合作可调整",
                code="CONDITIONS_LOCKED",
                status_code=409,
            )
        if not can_adjust(target, actor):
            raise PermissionDeniedError("只有本人 PR 或主管可以调整合作方案，且须有服务费读写权限")
        if p and await self.session.scalar(
            select(PromotionPlatformPost.id).where(
                PromotionPlatformPost.tenant_id == user.tenant_id,
                PromotionPlatformPost.promotion_id == p.id,
                PromotionPlatformPost.publish_url.is_not(None),
            )
        ):
            raise AppException(
                "已有发布记录，不可调整合作方案", code="CONDITIONS_LOCKED", status_code=409
            )
        if p and await self.session.scalar(
            select(ReturnFreightPayment.id).where(
                ReturnFreightPayment.tenant_id == user.tenant_id,
                ReturnFreightPayment.promotion_id == p.id,
            )
        ):
            raise AppException(
                "已有寄回运费审批，请先处理原运费单", code="CONDITIONS_LOCKED", status_code=409
            )
        amount_before = (
            {
                field: getattr(p, field)
                for field in ("quote_amount", "cost_snapshot", "return_shipping_fee")
            }
            if p
            else {}
        )
        old = {
            "cooperation_mode": target.cooperation_mode,
            "quote_amount": str(target.quote_amount),
        }
        approved = target.approved_conditions or old
        mode, quote = request.cooperation_mode.value, request.quote_amount
        if mode == "置换":
            quote = Decimal(0)
        new = {"cooperation_mode": mode, "quote_amount": str(quote)}
        if request.confirm_pending:
            if not manager or not target.pending_conditions:
                raise PermissionDeniedError("没有可由当前用户确认的方案")
            if (
                target.pending_conditions["cooperation_mode"] != mode
                or Decimal(target.pending_conditions["quote_amount"]) != quote
            ):
                raise AppException(
                    "待确认方案已变化，请刷新后确认", code="CONDITIONS_CONFLICT", status_code=409
                )
        pending = not manager and quote > Decimal(str(approved.get("quote_amount") or "0"))
        now = datetime.now(UTC)
        proposal = {
            **new,
            "reason": request.reason,
            "requested_by": str(user.id),
            "requested_at": now.isoformat(),
        }
        for row in (n, p):
            if row is None:
                continue
            if row.approved_conditions is None and (
                isinstance(row, Promotion) or row.status in ("待补收货地址", "已定稿")
            ):
                row.approved_conditions = approved
            row.pending_conditions = proposal if pending else None
            row.conditions_changed_at = now
            if not pending:
                row.cooperation_mode = mode
                row.quote_amount = quote
                if row.account_snapshot:
                    row.account_snapshot = {
                        **row.account_snapshot,
                        "price_source": "exchange" if mode == "置换" else "manual",
                    }
        payload: dict[str, Any] = {
            "diff": {k: {"before": old[k], "after": new[k]} for k in new},
            "conditions_pending": pending,
        }
        if p and not pending:
            cost = Decimal(0) if mode == "寄拍" else await full_sample_cost(self.session, p)
            payload["diff"]["cost_snapshot"] = {
                "before": str(p.cost_snapshot) if p.cost_snapshot is not None else None,
                "after": str(cost) if cost is not None else None,
            }
            p.cost_snapshot = cost
            if mode != "寄拍":
                payload["diff"]["return_shipping_fee"] = {
                    "before": str(p.return_shipping_fee)
                    if p.return_shipping_fee is not None
                    else None,
                    "after": "0",
                }
                p.return_shipping_fee = Decimal(0)
                p.return_shipping_payer = None
                p.return_waybill = None
        if p and not pending:
            from app.modules.promotion.models import PromotionAmountLog

            for field, before_value in amount_before.items():
                after_value = getattr(p, field)
                if before_value != after_value:
                    self.session.add(
                        PromotionAmountLog(
                            tenant_id=user.tenant_id,
                            promotion_id=p.id,
                            field_name=field,
                            before_value=before_value,
                            after_value=after_value,
                            change_source="手动编辑",
                            changed_by=user.id,
                        )
                    )
        event = await LineEventRepository(self.session).append(
            tenant_id=user.tenant_id,
            line_id=target.line_id,
            negotiation_id=n.id if n and not p else None,
            promotion_id=p.id if p else None,
            actor_id=user.id,
            event_type=LineEventType.COOPERATION_CONDITIONS_CHANGED,
            note=("申请主管确认：" if pending else "调整合作方案：") + request.reason,
            payload=payload,
        )
        await AuditService(self.session).log(
            "cooperation.conditions.request" if pending else "cooperation.conditions.change",
            resource=kind,
            resource_id=identity,
            before={"cooperation_mode": old["cooperation_mode"]},
            after={
                "cooperation_mode": mode,
                "quote_amount_changed": old["quote_amount"] != str(quote),
                "pending": pending,
                "reason": request.reason,
            },
            user_id=user.id,
        )
        from app.modules.flow.engagement import LineEngagementService

        await LineEngagementService(self.session).notify_comment(
            event,
            user,
            content="合作方案待主管确认" if pending else "合作方案已调整，请查看最新条件",
        )
        await self.session.commit()
