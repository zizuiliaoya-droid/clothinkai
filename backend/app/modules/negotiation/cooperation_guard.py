"""所有新建合作入口共用事务锁及业务身份判重。"""

from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.blogger.account_models import BloggerAccountMember
from app.modules.negotiation.models import Negotiation
from app.modules.product.goods_models import GoodsMain
from app.modules.promotion.models import Promotion


async def check_cooperation(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    pr_id: UUID,
    blogger_id: UUID,
    style_id: UUID | None,
    goods_main_id: UUID | None,
    exclude_negotiation_id: UUID | None = None,
    exclude_promotion_id: UUID | None = None,
    repeat_reason: str | None = None,
    viewer_id: UUID | None = None,
) -> None:
    if style_id is None:
        return
    # 按 PR 串行，也覆盖同一事务中切换账号或合作商品的情况。
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"cooperation:{tenant_id}:{pr_id}"},
    )
    group_id = await session.scalar(
        select(BloggerAccountMember.group_id).where(
            BloggerAccountMember.tenant_id == tenant_id,
            BloggerAccountMember.blogger_id == blogger_id,
            BloggerAccountMember.is_active.is_(True),
        )
    )
    accounts = [blogger_id]
    if group_id:
        accounts = list(
            (
                await session.scalars(
                    select(BloggerAccountMember.blogger_id).where(
                        BloggerAccountMember.tenant_id == tenant_id,
                        BloggerAccountMember.group_id == group_id,
                        BloggerAccountMember.is_active.is_(True),
                    )
                )
            ).all()
        )
    is_suit = (
        await session.scalar(
            select(GoodsMain.is_suit).where(
                GoodsMain.id == goods_main_id, GoodsMain.tenant_id == tenant_id
            )
        )
        if goods_main_id
        else False
    )
    singles = select(GoodsMain.id).where(
        GoodsMain.tenant_id == tenant_id, GoodsMain.is_suit.is_(False)
    )
    for model in (Negotiation, Promotion):
        conditions = [
            model.tenant_id == tenant_id,
            model.pr_id == pr_id,
            model.blogger_id.in_(accounts),
        ]
        if is_suit:
            conditions.append(model.goods_main_id == goods_main_id)
        else:
            conditions.extend(
                [
                    or_(model.goods_main_id.is_(None), model.goods_main_id.in_(singles)),
                    model.style_id == style_id,
                ]
            )
        if model is Negotiation:
            conditions.extend([Negotiation.status.notin_(["已取消", "已定稿"])])
            if exclude_negotiation_id:
                conditions.append(Negotiation.id != exclude_negotiation_id)
        else:
            conditions.extend(
                [
                    Promotion.is_active.is_(True),
                    Promotion.publish_status.notin_(["已取消", "已删除"]),
                ]
            )
            if exclude_promotion_id:
                conditions.append(Promotion.id != exclude_promotion_id)
        rows = (
            await session.scalars(
                select(model).where(*conditions).order_by(model.created_at.desc())
            )
        ).all()
        for row in rows:
            assert isinstance(row, Negotiation | Promotion)
            completed = isinstance(row, Promotion) and row.completed_at is not None
            if completed and repeat_reason and repeat_reason.strip():
                continue
            kind = "negotiation" if isinstance(row, Negotiation) else "promotion"
            visible = not (
                isinstance(row, Negotiation)
                and row.status == "草稿"
                and viewer_id is not None
                and viewer_id != row.pr_id
            )
            details = {
                "kind": kind,
                "status": row.status if isinstance(row, Negotiation) else row.publish_status,
            }
            if visible:
                details.update(
                    {
                        "id": str(row.id),
                        "created_at": row.created_at.isoformat(),
                        "line_id": str(row.line_id),
                    }
                )
            raise AppException(
                "曾有已完结的同款合作，请明确选择再次合作并填写说明"
                if completed
                else "已有进行中的同款合作，请打开原单继续处理；驳回单可重提或取消",
                code="COOPERATION_REPEAT_REQUIRED" if completed else "COOPERATION_DUPLICATE",
                status_code=409,
                details=details,
            )
