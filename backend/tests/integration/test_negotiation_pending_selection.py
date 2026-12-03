"""先审批独立合作费用，后补真实商品；不新建虚拟款式或共享结款。"""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm.attributes import set_committed_value

from app.core.exceptions import IllegalStateTransitionError, ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.flow.exceptions import FlowGateMissingError
from app.modules.negotiation.exceptions import (
    InvalidNegotiationStyleError,
    NegotiationNotFoundError,
)
from app.modules.negotiation.models import Negotiation
from app.modules.negotiation.schemas import (
    NegotiationCreate,
    NegotiationFinalReviewRequest,
    NegotiationReceiverConfirm,
    NegotiationReviewRequest,
    NegotiationSelectionUpdate,
    NegotiationUpdate,
)
from app.modules.negotiation.service import NegotiationService
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import PromotionShipPushRequest
from app.modules.promotion.service import PromotionService
from app.modules.promotion.urge_calculator import get_today
from tests.integration.test_negotiation_two_level import _goods

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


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
            final = await svc.confirm_receiver(draft.id, receiver, flow_users.pr)
            promotion = await session.get(Promotion, final.promotion_id)
            assert promotion.quote_amount == amount and promotion.style_id == style.id
            finalized.append(final)
        assert finalized[0].promotion_id != finalized[1].promotion_id
        assert finalized[0].line_id != finalized[1].line_id
        with pytest.raises(FlowGateMissingError) as missing:
            await PromotionService(session).ship_push(
                finalized[-1].promotion_id, PromotionShipPushRequest(), flow_users.admin
            )
        assert "goods_items" in {item["key"] for item in missing.value.details["missing"]}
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
        final = await svc.confirm_receiver(
            draft.id,
            NegotiationReceiverConfirm(
                receiver_name="测试", receiver_phone="13800138000", receiver_address="杭州"
            ),
            flow_users.pr,
        )
        promotion = await session.get(Promotion, final.promotion_id)
        assert promotion.goods_main_id == goods.id and promotion.quote_amount == Decimal("400")
    finally:
        tenant_id_ctx.reset(token)
