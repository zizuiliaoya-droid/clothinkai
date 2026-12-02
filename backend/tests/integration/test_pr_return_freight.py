"""PR登记普通寄拍运费，随服务费结款，保持召回运费独立且不重复付款。"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.tenancy import tenant_id_ctx
from app.modules.finance.models import Settlement, SettlementExtraItem
from app.modules.flow.exceptions import FlowGateMissingError
from app.modules.promotion.enums import ReviewAction
from app.modules.promotion.exceptions import StateTransitionConflictError
from app.modules.promotion.freight_rules import FreightStateConflictError
from app.modules.promotion.freight_service import ReturnFreightService
from app.modules.promotion.schemas import PromotionReturnWaybillRequest, PromotionReviewRequest
from app.modules.promotion.service import PromotionService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize(
    "quote,fee,payer,total",
    [
        ("100", "12.50", "博主垫付", "112.50"),
        ("0", "12.50", "博主垫付", "12.50"),
        ("100", "12.50", "到付", "100"),
        ("0", "0", "博主垫付", None),
    ],
)
async def test_pr_freight_reaches_finance(
    session,
    tenant_a,
    factory,
    pr_role,
    pr_manager_role,
    admin_role,
    product_factory,
    blogger_factory,
    promotion_factory,
    cross_unit_event_bus,
    quote,
    fee,
    payer,
    total,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        pr = await factory.user(tenant_a, roles=[pr_role])
        manager = await factory.user(tenant_a, roles=[pr_manager_role])
        admin = await factory.user(tenant_a, roles=[admin_role])
        promotion = await promotion_factory.promotion(
            style=await product_factory.style(),
            blogger=await blogger_factory.blogger(),
            pr=pr,
            cooperation_mode="寄拍",
            publish_status="已发布",
            settlement_status="待核查",
            quote_amount=Decimal(quote),
            payment_qr=True,
        )
        svc = PromotionService(session)
        with pytest.raises(FlowGateMissingError):
            await svc.review(
                promotion.id, PromotionReviewRequest(action=ReviewAction.APPROVE), manager
            )
        await svc.set_return_waybill(
            promotion.id,
            PromotionReturnWaybillRequest(
                return_waybill="SF123",
                return_shipping_fee=Decimal(fee),
                return_shipping_payer=payer,
            ),
            pr,
        )
        result = await svc.review(
            promotion.id, PromotionReviewRequest(action=ReviewAction.APPROVE), manager
        )
        settlement = await session.scalar(
            select(Settlement).where(Settlement.promotion_id == promotion.id)
        )
        if total is None:
            assert result.review_outcome == "settled_directly"
            assert settlement is None
            return
        assert settlement is not None
        assert settlement.amount == Decimal(quote)
        assert settlement.total_amount == Decimal(total)
        extras = list(
            (
                await session.scalars(
                    select(SettlementExtraItem).where(
                        SettlementExtraItem.settlement_id == settlement.id,
                    )
                )
            ).all()
        )
        assert len(extras) == (1 if payer == "博主垫付" and Decimal(fee) > 0 else 0)
        if extras:
            assert extras[0].amount == Decimal(fee)
            assert extras[0].item_type == "运费"
        with pytest.raises(StateTransitionConflictError):
            await svc.set_return_waybill(
                promotion.id,
                PromotionReturnWaybillRequest(
                    return_waybill="SF123",
                    return_shipping_fee=Decimal("88"),
                ),
                admin,
            )
        if extras:
            promotion.recall_status = "召回成功"
            await session.flush()
            with pytest.raises(FreightStateConflictError, match="已包含在结款单"):
                await ReturnFreightService(session).submit_locked(
                    promotion, amount=Decimal(fee), user=manager, automatic=False
                )
    finally:
        tenant_id_ctx.reset(token)
