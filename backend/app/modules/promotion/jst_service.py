"""聚水潭文件往返，复用推广发货权限和状态机。"""

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import inspect, select
from sqlalchemy.dialects.postgresql import insert

from app.core.exceptions import AppException
from app.core.security.field_permissions import can_read_field
from app.modules.auth.models import User
from app.modules.flow.matrix import require
from app.modules.product.models import Sku
from app.modules.promotion.enums import ShipCourier, ShipStatus
from app.modules.promotion.flow_doc import build_warehouse_doc
from app.modules.promotion.jst_files import JstExportItem, JstExportOrder, build_jst_workbook
from app.modules.promotion.jst_models import JstShipmentExport, JstWarehouseSettings
from app.modules.promotion.jst_schemas import (
    JstExportRequest,
    JstImportOptions,
    JstImportRow,
    JstSettings,
    ShipmentBatchRequest,
    ShipmentBatchResponse,
    ShipmentBatchResult,
)
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import PromotionShipPushRequest, PromotionWarehouseWaybillRequest
from app.modules.promotion.service import PromotionService
from app.modules.promotion.service_parts.base import _utcnow


def fail(message: str, code: str = "JST_SHIPMENT_INVALID") -> AppException:
    return AppException(message, code=code, status_code=422)


def _courier(value: str | None, fallback: ShipCourier | None) -> ShipCourier:
    if not value:
        if fallback:
            return fallback
        raise fail("文件缺少快递公司，请选择本批统一快递或在文件中补齐")
    normalized = value.strip().removesuffix("快递").removesuffix("速运").removesuffix("物流")
    aliases = {"EMS": "邮政", "中国邮政": "邮政", "邮政EMS": "邮政"}
    normalized = aliases.get(normalized, normalized)
    try:
        return ShipCourier(normalized)
    except ValueError as exc:
        raise fail("快递公司未识别，请使用系统支持的公司名称") from exc


class JstWarehouseService:
    def __init__(self, promotion: PromotionService):
        self.promotion = promotion
        self.session = promotion._session

    async def _rollback(self, user: User) -> None:
        await self.session.rollback()
        # 每单失败会使 ORM 实体过期；后续订单不能沿用前单的成员查询缓存。
        self.promotion = PromotionService(self.session)
        if inspect(user).persistent:
            await self.session.refresh(user)

    async def settings(self, user: User) -> JstSettings | None:
        row = await self.session.scalar(
            select(JstWarehouseSettings).where(JstWarehouseSettings.tenant_id == user.tenant_id)
        )
        return JstSettings.model_validate(row.values) if row else None

    async def _manifest(self, promotion: Promotion, user: User) -> tuple[list[dict[str, Any]], str]:
        """在推广行锁内读取完整成员；不按款式去重，同款上下装各保留一行。"""
        actor = await self.promotion._flow_actor(user)
        if any(
            not can_read_field("promotion", field, actor.field_ctx)
            for field in ("receiver_name", "receiver_phone", "receiver_address")
        ):
            raise fail("没有读取完整收货信息的权限")
        if promotion.pending_conditions:
            raise fail("合作方案待主管确认，暂不能导出或回填发货")
        if not all(
            getattr(promotion, f) for f in ("receiver_name", "receiver_phone", "receiver_address")
        ):
            raise fail("请先补齐收货人、电话和地址")
        doc = await self.promotion._promotion_doc(promotion)
        if not doc.items_complete:
            raise fail("请先补齐每件衣服的颜色尺码")
        views = (await self.promotion._items_repo.list_by_promotions([promotion.id])).get(
            promotion.id, []
        )
        sku_ids = [v.sku_id for v in views] or ([promotion.sku_id] if promotion.sku_id else [])
        skus = {
            s.id: s
            for s in (
                await self.session.scalars(
                    select(Sku).where(
                        Sku.id.in_(sku_ids),
                        Sku.tenant_id == user.tenant_id,
                        Sku.is_deleted.is_(False),
                        Sku.is_active.is_(True),
                    )
                )
            ).all()
        }
        if not sku_ids or any(s not in skus for s in sku_ids):
            raise fail("发货明细的商品编码不存在或已停用，请重新选码")
        items = []
        for index, sku_id in enumerate(sku_ids):
            sku = skus[sku_id]
            view = views[index] if views else None
            items.append(
                {
                    "sku_id": str(sku.id),
                    "sku_code": sku.sku_code,
                    "name": (view.style_short_name or view.style_name)
                    if view
                    else promotion.style_short_name_snapshot,
                    "component": getattr(view, "component_key", ""),
                    "spec": f"{sku.color} / {sku.size}",
                    "quantity": 1,
                    "base_price": sku.base_price,
                }
            )
        fact = {
            "receiver": [
                promotion.receiver_name,
                promotion.receiver_phone,
                promotion.receiver_address,
            ],
            "items": sorted(
                (i["sku_id"], i["sku_code"], i["component"], i["quantity"]) for i in items
            ),
            "cooperation_mode": promotion.cooperation_mode,
            "conditions_changed_at": str(promotion.conditions_changed_at),
            "ship_pushed_at": str(promotion.ship_pushed_at),
        }
        digest = hashlib.sha256(
            json.dumps(fact, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        return items, digest

    async def export(self, options: JstExportRequest, user: User) -> bytes:
        if options.paid_at and options.paid_at > _utcnow():
            raise fail("付款时间不能晚于现在")
        ids = list(dict.fromkeys(options.promotion_ids))
        orders = []
        for promotion_id in sorted(ids, key=str):
            promotion = await self.promotion._writable_promotion(promotion_id, user)
            if promotion.ship_status != ShipStatus.PRINTING.value:
                raise fail(f"{promotion.internal_code} 不是待打单状态")
            items, digest = await self._manifest(promotion, user)
            order_hash = hashlib.sha256(
                json.dumps(
                    {
                        "manifest": digest,
                        "settings": JstSettings.model_validate(options.model_dump()).model_dump(),
                        "paid_at": str(options.paid_at),
                        "prices": [str(i["base_price"]) for i in items]
                        if options.price_mode == "sku_base_price"
                        else [],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            mapping = await self.session.scalar(
                select(JstShipmentExport).where(
                    JstShipmentExport.tenant_id == user.tenant_id,
                    JstShipmentExport.promotion_id == promotion_id,
                )
            )
            if mapping and (mapping.order_hash != order_hash):
                if not options.replace_changed:
                    raise fail(
                        f"{promotion.internal_code} 已导出后资料或店铺发生变化。请先在聚水潭取消旧单，再勾选重建订单",
                        "JST_EXPORT_CHANGED",
                    )
                # 新编号只有操作员明确取消旧单后才生成。旧回传无法匹配新版本。
                mapping.online_order_id = "CK" + promotion.id.hex + order_hash[:8]
                mapping.manifest_hash = digest
                mapping.order_hash = order_hash
                mapping.shop_name = options.shop_name
            if not mapping:
                mapping = JstShipmentExport(
                    tenant_id=user.tenant_id,
                    promotion_id=promotion_id,
                    online_order_id="CK" + promotion.id.hex + order_hash[:8],
                    shop_name=options.shop_name,
                    manifest_hash=digest,
                    order_hash=order_hash,
                )
                self.session.add(mapping)
            exported_items = []
            for item in items:
                price = Decimal("0") if options.price_mode == "sample_zero" else item["base_price"]
                if price is None:
                    raise fail(
                        f"{promotion.internal_code} 有商品未填写基本售价，请补齐或明确选择零元寄样"
                    )
                exported_items.append(
                    JstExportItem(
                        sku_code=item["sku_code"],
                        name=item["name"] or item["sku_code"],
                        spec=item["spec"],
                        price=price,
                    )
                )
            orders.append(
                JstExportOrder(
                    online_order_id=mapping.online_order_id,
                    internal_code=promotion.internal_code,
                    ordered_at=promotion.created_at,
                    receiver_name=cast(str, promotion.receiver_name),
                    receiver_phone=cast(str, promotion.receiver_phone),
                    receiver_address=cast(str, promotion.receiver_address),
                    items=tuple(exported_items),
                )
            )
        content = build_jst_workbook(orders, options)
        if options.save_settings:
            settings = JstSettings.model_validate(options.model_dump()).model_dump()
            await self.session.execute(
                insert(JstWarehouseSettings)
                .values(tenant_id=user.tenant_id, values=settings)
                .on_conflict_do_update(
                    constraint="uq_jst_warehouse_settings_tenant",
                    set_={"values": settings, "updated_at": _utcnow()},
                )
            )
        await self.promotion._audit.log(
            action="warehouse.jst.export",
            resource="warehouse_shipment",
            after={
                "orders": len(orders),
                "shop_name": options.shop_name,
                "price_mode": options.price_mode,
                "payment_state": options.payment_state,
            },
            user_id=user.id,
        )
        await self.session.commit()
        return content

    async def push_batch(self, request: ShipmentBatchRequest, user: User) -> ShipmentBatchResponse:
        results = []
        for promotion_id in dict.fromkeys(request.promotion_ids):
            code = None
            try:
                promotion = await self.promotion._writable_promotion(promotion_id, user)
                code = promotion.internal_code
                if promotion.ship_status in (ShipStatus.PRINTING.value, ShipStatus.SHIPPED.value):
                    results.append(
                        ShipmentBatchResult(
                            id=str(promotion_id),
                            internal_code=code,
                            status="skipped",
                            message="已推送或已发货，无需重复处理",
                        )
                    )
                    await self.session.commit()
                    continue
                actor = await self.promotion._flow_actor(user)
                require(actor, await self.promotion._promotion_doc(promotion), "ship_push")
                if request.preview:
                    await self.session.commit()
                else:
                    await self.promotion.ship_push(promotion_id, PromotionShipPushRequest(), user)
                results.append(
                    ShipmentBatchResult(
                        id=str(promotion_id),
                        internal_code=code,
                        status="ready" if request.preview else "success",
                        message="资料齐全，可推送" if request.preview else "已推送仓库",
                    )
                )
            except AppException as exc:
                await self._rollback(user)
                results.append(
                    ShipmentBatchResult(
                        id=str(promotion_id),
                        internal_code=code,
                        status="failed",
                        message=exc.message,
                    )
                )
        return ShipmentBatchResponse(items=results)

    async def import_results(
        self, rows: list[JstImportRow], options: JstImportOptions, user: User
    ) -> ShipmentBatchResponse:
        groups: dict[tuple[str, str], list[JstImportRow]] = defaultdict(list)
        for row in rows:
            groups[(row.shop_name, row.online_order_id)].append(row)
        results = []
        for (shop, online_id), group in groups.items():
            code = None
            try:
                error = next((r.error for r in group if r.error), None)
                if error:
                    raise fail(f"第 {group[0].excel_row} 行所在订单：{error}")
                mapping = await self.session.scalar(
                    select(JstShipmentExport).where(
                        JstShipmentExport.tenant_id == user.tenant_id,
                        JstShipmentExport.online_order_id == online_id,
                        JstShipmentExport.shop_name == shop,
                    )
                )
                if not mapping:
                    raise fail("未找到本租户、此店铺已导出的订单，请核对线上订单号；不按姓名匹配")
                promotion = await self.promotion._writable_promotion(mapping.promotion_id, user)
                code = promotion.internal_code
                # 导出也锁推广行。等待该锁期间可能已经重建映射，必须以锁后的版本为准。
                await self.session.refresh(mapping)
                if mapping.online_order_id != online_id or mapping.shop_name != shop:
                    raise fail("该导出版本已被重新生成，请使用最新订单的发货结果")
                actor = await self.promotion._flow_actor(user)
                doc = build_warehouse_doc(
                    stage=await self.promotion._compute_stage(promotion),
                    pr_id=promotion.pr_id,
                    ship_status=promotion.ship_status,
                )
                require(actor, doc, "ship_fill")
                items, digest = await self._manifest(promotion, user)
                if digest != mapping.manifest_hash:
                    raise fail("发货资料自导出后已变化，请重新核对并导出；本次未回填")
                expected = Counter(i["sku_code"] for i in items)
                actual: Counter[str] = Counter()
                for row in group:
                    actual[row.sku_code] += row.quantity
                if expected != actual:
                    raise fail(
                        "回传商品编码或数量与应发明细不一致，可能漏件、重复行或拆包；请核对完整订单"
                    )
                waybills = {r.waybill for r in group}
                couriers = {_courier(r.courier, options.courier) for r in group}
                dates = {r.shipped_at for r in group}
                if len(waybills) != 1 or len(couriers) != 1 or len(dates) != 1:
                    raise fail("同单有多个运单、快递公司或发货日期，暂不自动处理拆包，请逐单核对")
                waybill, courier, shipped_at = (
                    next(iter(waybills)),
                    next(iter(couriers)),
                    next(iter(dates)),
                )
                if len(waybill) > 128:
                    raise fail("快递单号过长")
                if promotion.ship_waybill and (
                    promotion.ship_waybill != waybill or promotion.ship_courier != courier.value
                ):
                    raise fail("与已登记的快递信息冲突，请在单笔改单号入口核对")
                if options.confirm_shipped and shipped_at is None:
                    raise fail("未提供实际发货日期，不能确认已发货；可取消确认选项先登记单号")
                if shipped_at and shipped_at > _utcnow():
                    raise fail("发货日期不能晚于现在")
                if promotion.ship_status == ShipStatus.SHIPPED.value:
                    if options.confirm_shipped and promotion.shipped_at != shipped_at:
                        raise fail("与已登记发货时间不同，请在单笔入口核对")
                    results.append(
                        ShipmentBatchResult(
                            id=online_id,
                            internal_code=code,
                            status="skipped",
                            message="物流信息已存在，已跳过",
                        )
                    )
                    await self.session.commit()
                    continue
                if options.confirm_shipped:
                    await self.promotion.update_warehouse_waybill(
                        promotion.id,
                        PromotionWarehouseWaybillRequest(
                            courier=courier,
                            waybill=waybill,
                            shipped_at=shipped_at,
                            expected_conditions_changed_at=promotion.conditions_changed_at,
                        ),
                        user,
                    )
                    message = "已回填并确认实际发货"
                else:
                    if (
                        promotion.ship_waybill == waybill
                        and promotion.ship_courier == courier.value
                    ):
                        results.append(
                            ShipmentBatchResult(
                                id=online_id,
                                internal_code=code,
                                status="skipped",
                                message="单号已登记，尚未确认实际发货",
                            )
                        )
                        await self.session.commit()
                        continue
                    before = {
                        "ship_waybill": promotion.ship_waybill,
                        "ship_courier": promotion.ship_courier,
                    }
                    promotion.ship_waybill = waybill
                    promotion.ship_courier = courier.value
                    await self.promotion._audit.log(
                        action="warehouse.jst.register_waybill",
                        resource="promotion",
                        resource_id=promotion.id,
                        before=before,
                        after={
                            "ship_waybill": waybill,
                            "ship_courier": courier.value,
                            "ship_status": promotion.ship_status,
                        },
                        user_id=user.id,
                    )
                    await self.session.commit()
                    message = "单号已登记，保留待打单状态；实际发货后再确认"
                results.append(
                    ShipmentBatchResult(
                        id=online_id, internal_code=code, status="success", message=message
                    )
                )
            except AppException as exc:
                await self._rollback(user)
                results.append(
                    ShipmentBatchResult(
                        id=online_id or f"第{group[0].excel_row}行",
                        internal_code=code,
                        status="failed",
                        message=exc.message,
                    )
                )
        return ShipmentBatchResponse(items=results)
