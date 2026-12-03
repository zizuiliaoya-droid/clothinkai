"""先审批独立合作费用，后补真实商品；不新建虚拟款式或共享结款。"""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm.attributes import set_committed_value

from app.core.exceptions import IllegalStateTransitionError, ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.flow.exceptions import FlowGateMissingError
from app.modules.negotiation.exceptions import (
    InvalidNegotiationStyleError,
    NegotiationNotFoundError,
)
from app.modules.negotiation.models import Negotiation, NegotiationItem
from app.modules.negotiation.schemas import (
    NegotiationCreate,
    NegotiationFinalReviewRequest,
    NegotiationReceiverConfirm,
    NegotiationReceiverUpdate,
    NegotiationReviewRequest,
    NegotiationSelectionUpdate,
    NegotiationUpdate,
)
from app.modules.negotiation.service import NegotiationService
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import GoodsItemIn
from app.modules.promotion.urge_calculator import get_today
from tests.integration.test_negotiation_bulk import call
from tests.integration.test_negotiation_two_level import _goods

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_bulk_delivery_selection_rolls_back_failed_row_and_preserves_each_price(
    session, tenant_a, flow_users, blogger_factory, product_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        svc = NegotiationService(session)
        blogger = await blogger_factory.blogger()
        ids, choices = [], []
        for amount in (Decimal("200"), Decimal("350")):
            draft = await svc.create(
                NegotiationCreate(
                    blogger_id=blogger.id,
                    cooperation_mode="寄拍",
                    selection_pending=True,
                    quote_amount=amount,
                    scheduled_publish_date=get_today() + timedelta(days=10),
                ),
                flow_users.pr,
            )
            stored = await session.get(Negotiation, draft.id)
            stored.status = "待补收货地址"
            stored.reviewed_by, stored.final_reviewed_by = (
                flow_users.pr_manager.id,
                flow_users.admin.id,
            )
            style = await product_factory.style()
            sku = await product_factory.sku(style)
            choices.append(
                {
                    "style_id": str(style.id),
                    "items": [{"style_id": str(style.id), "sku_id": str(sku.id)}],
                }
            )
            ids.append(draft.id)
        await session.commit()
        uid, tid = flow_users.pr.id, tenant_a.id
        rows = [
            {
                "negotiation_id": str(nid),
                "payload": {
                    "receiver_name": "测试",
                    "receiver_phone": "13800138000",
                    "receiver_address": "杭州" if i == 0 else "",
                    "selection": choices[i],
                },
            }
            for i, nid in enumerate(ids)
        ]
        denied = (
            await call(session, flow_users.pr2.id, tid, "confirm-receiver", {"items": rows})
        ).json()
        assert denied["success"] == 0
        result = (await call(session, uid, tid, "confirm-receiver", {"items": rows})).json()
        assert [r["status"] for r in result["results"]] == ["success", "failed"]
        assert result["results"][1]["code"] == "FLOW_GATE_MISSING"
        second = await session.get(Negotiation, ids[1], populate_existing=True)
        assert second.selection_pending and second.style_id is None and second.promotion_id is None
        assert (
            await session.scalar(
                select(func.count())
                .select_from(NegotiationItem)
                .where(NegotiationItem.negotiation_id == ids[1])
            )
            == 0
        )
        rows[1]["payload"]["receiver_address"] = "杭州"
        retry = (await call(session, uid, tid, "confirm-receiver", {"items": rows})).json()
        assert [r["status"] for r in retry["results"]] == ["skipped", "success"]
        stored = [(await session.get(Negotiation, nid, populate_existing=True)) for nid in ids]
        promotions = [(await session.get(Promotion, n.promotion_id)) for n in stored]
        assert [p.quote_amount for p in promotions] == [Decimal("200"), Decimal("350")]
        assert len({p.id for p in promotions}) == 2
        assert [str(p.sku_id) for p in promotions] == [c["items"][0]["sku_id"] for c in choices]
    finally:
        tenant_id_ctx.reset(token)


async def test_two_independent_pending_selections_keep_their_approved_fees(
    session, tenant_a, flow_users, blogger_factory, product_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        svc = NegotiationService(session)
        blogger = await blogger_factory.blogger()
        finalized = []
        for amount in (Decimal("200"), Decimal("350")):
            draft = await svc.create(
                NegotiationCreate(
                    blogger_id=blogger.id,
                    cooperation_mode="寄拍",
                    selection_pending=True,
                    scheduled_publish_date=get_today() + timedelta(days=10),
                    quote_amount=amount,
                ),
                flow_users.pr,
            )
            submitted = await svc.submit(draft.id, flow_users.pr)
            assert submitted.selection_pending and submitted.style_id is None
            await svc.review(
                draft.id, NegotiationReviewRequest(action="approve"), flow_users.pr_manager
            )
            approved = await svc.final_review(
                draft.id, NegotiationFinalReviewRequest(action="approve"), flow_users.admin
            )
            receiver = NegotiationReceiverConfirm(
                receiver_name="测试收件人",
                receiver_phone="13800138000",
                receiver_address="杭州测试地址",
            )
            with pytest.raises(FlowGateMissingError):
                await svc.confirm_receiver(draft.id, receiver, flow_users.pr)
            style = await product_factory.style()
            selected = await svc.select_goods(
                draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr
            )
            assert not selected.selection_pending
            assert selected.quote_amount == amount
            assert selected.final_reviewed_at == approved.final_reviewed_at
            assert selected.reviewed_by == approved.reviewed_by
            assert selected.items and all(item.sku_id is None for item in selected.items)
            with pytest.raises(ValidationError):
                await svc.select_goods(
                    draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr
                )
            with pytest.raises(FlowGateMissingError) as missing:
                await svc.confirm_receiver(draft.id, receiver, flow_users.pr)
            assert "goods_items" in {item["key"] for item in missing.value.details["missing"]}
            sku = await product_factory.sku(style)
            receiver.selection = NegotiationSelectionUpdate(
                style_id=style.id, items=[GoodsItemIn(style_id=style.id, sku_id=sku.id)]
            )
            final = await svc.confirm_receiver(draft.id, receiver, flow_users.pr)
            promotion = await session.get(Promotion, final.promotion_id)
            assert promotion.quote_amount == amount and promotion.style_id == style.id
            assert promotion.sku_id == sku.id
            assert final.final_reviewed_at == approved.final_reviewed_at
            finalized.append(final)
        assert finalized[0].promotion_id != finalized[1].promotion_id
        assert finalized[0].line_id != finalized[1].line_id
    finally:
        tenant_id_ctx.reset(token)


async def test_pending_selection_is_explicit_and_cannot_bypass_review_or_ownership(
    session, tenant_a, flow_users, blogger_factory, product_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        svc = NegotiationService(session)
        blogger = await blogger_factory.blogger()
        style = await product_factory.style()
        values = {
            "blogger_id": blogger.id,
            "cooperation_mode": "寄拍",
            "quote_amount": Decimal("200"),
            "scheduled_publish_date": get_today() + timedelta(days=10),
        }
        draft = await svc.create(NegotiationCreate(**values), flow_users.pr)
        with pytest.raises(FlowGateMissingError):
            await svc.submit(draft.id, flow_users.pr)
        with pytest.raises(InvalidNegotiationStyleError):
            await svc.update(
                draft.id,
                NegotiationUpdate(selection_pending=True, style_id=style.id),
                flow_users.pr,
            )
        with pytest.raises(IllegalStateTransitionError):
            await svc.select_goods(
                draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr
            )
        await svc.update(draft.id, NegotiationUpdate(selection_pending=True), flow_users.pr)
        await svc.submit(draft.id, flow_users.pr)
        await svc.review(
            draft.id, NegotiationReviewRequest(action="approve"), flow_users.pr_manager
        )
        await svc.final_review(
            draft.id, NegotiationFinalReviewRequest(action="approve"), flow_users.admin
        )
        with pytest.raises(NegotiationNotFoundError):
            await svc.select_goods(
                draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr2
            )
        selected = await svc.select_goods(
            draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr_manager
        )
        assert selected.quote_amount == Decimal("200") and not selected.selection_pending
        # 模拟本会话缓存仍为待选款，但数据库已由先到的请求完成：锁读取须刷新缓存。
        cached = await session.get(Negotiation, draft.id)
        set_committed_value(cached, "selection_pending", True)
        set_committed_value(cached, "style_id", None)
        with pytest.raises(ValidationError, match="本单已选款"):
            await svc.select_goods(
                draft.id, NegotiationSelectionUpdate(style_id=style.id), flow_users.pr
            )
    finally:
        tenant_id_ctx.reset(token)


async def test_pending_selection_can_choose_one_prebound_suit_without_extra_cooperations(
    session, tenant_a, flow_users, blogger_factory, product_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        svc = NegotiationService(session)
        blogger = await blogger_factory.blogger()
        top, bottom = await product_factory.style(), await product_factory.style()
        goods = await _goods(session, tenant_a, top, bottom, is_suit=True)
        draft = await svc.create(
            NegotiationCreate(
                blogger_id=blogger.id,
                cooperation_mode="寄拍",
                selection_pending=True,
                quote_amount=Decimal("400"),
                scheduled_publish_date=get_today() + timedelta(days=10),
            ),
            flow_users.pr,
        )
        await svc.submit(draft.id, flow_users.pr)
        await svc.review(
            draft.id, NegotiationReviewRequest(action="approve"), flow_users.pr_manager
        )
        await svc.final_review(
            draft.id, NegotiationFinalReviewRequest(action="approve"), flow_users.admin
        )
        selected = await svc.select_goods(
            draft.id,
            NegotiationSelectionUpdate(style_id=top.id, goods_main_id=goods.id),
            flow_users.pr,
        )
        assert selected.goods_is_suit and {i.style_id for i in selected.items} == {
            top.id,
            bottom.id,
        }
        top_sku = await product_factory.sku(top)
        bottom_sku = await product_factory.sku(bottom)
        partial = await svc.save_receiver(
            draft.id,
            NegotiationReceiverUpdate(
                selection=NegotiationSelectionUpdate(
                    style_id=top.id,
                    goods_main_id=goods.id,
                    items=[
                        GoodsItemIn(style_id=top.id, sku_id=top_sku.id),
                        GoodsItemIn(style_id=bottom.id),
                    ],
                )
            ),
            flow_users.pr,
        )
        assert partial.status == "待补收货地址" and partial.promotion_id is None
        with pytest.raises(FlowGateMissingError):
            await svc.confirm_receiver(
                draft.id,
                NegotiationReceiverConfirm(
                    receiver_name="测试", receiver_phone="13800138000", receiver_address="杭州"
                ),
                flow_users.pr,
            )
        final = await svc.confirm_receiver(
            draft.id,
            NegotiationReceiverConfirm(
                receiver_name="测试",
                receiver_phone="13800138000",
                receiver_address="杭州",
                selection=NegotiationSelectionUpdate(
                    style_id=top.id,
                    goods_main_id=goods.id,
                    items=[
                        GoodsItemIn(style_id=top.id, sku_id=top_sku.id),
                        GoodsItemIn(style_id=bottom.id, sku_id=bottom_sku.id),
                    ],
                ),
            ),
            flow_users.pr,
        )
        promotion = await session.get(Promotion, final.promotion_id)
        assert promotion.goods_main_id == goods.id and promotion.quote_amount == Decimal("400")
        assert {i.sku_id for i in final.items} == {top_sku.id, bottom_sku.id}
    finally:
        tenant_id_ctx.reset(token)
