# ruff: noqa: F811, C408
"""Real DB coverage for repeat identity, cancellation and execution conditions."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.exceptions import AppException
from app.modules.flow.line_events import LineEventRepository
from app.modules.negotiation.conditions import CooperationConditionsService
from app.modules.negotiation.cooperation_guard import check_cooperation
from app.modules.negotiation.schemas import CooperationConditionsRequest, NegotiationCreate
from app.modules.negotiation.service import NegotiationService
from tests.integration.test_negotiation_two_level import _goods, tenant_ctx, world  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.usefixtures("tenant_ctx")]


def change(mode="送拍", amount="200", **kw):
    return CooperationConditionsRequest(
        cooperation_mode=mode, quote_amount=amount, reason="已与博主确认", **kw
    )


async def test_cancel_rejected_keeps_history_and_real_actor(session, flow_users, world):
    n = await world.make(flow_users.pr, "审核驳回", review_opinion="原驳回理由")
    result = await NegotiationService(session).cancel_rejected(n.id, "博主放弃", flow_users.pr)
    assert result.status == "已取消"
    assert result.review_opinion == "原驳回理由"
    events = await LineEventRepository(session).list_by_line(
        tenant_id=n.tenant_id, line_id=n.line_id
    )
    assert events[-1].event_type == "negotiation.cancelled"
    assert events[-1].actor_id == flow_users.pr.id
    assert "博主放弃" in events[-1].note
    with pytest.raises(AppException):
        await NegotiationService(session).submit(n.id, flow_users.pr)


async def test_pending_proposal_does_not_change_execution_or_cap(session, flow_users, world):
    n = await world.make(
        flow_users.pr, "待补收货地址", cooperation_mode="寄拍", quote_amount=Decimal("300")
    )
    n.approved_conditions = {"cooperation_mode": "寄拍", "quote_amount": "300"}
    await session.flush()
    svc = CooperationConditionsService(session)
    await svc.change("negotiation", n.id, change(amount="100"), flow_users.pr)
    assert n.quote_amount == 100 and n.approved_conditions["quote_amount"] == "300"
    await svc.change("negotiation", n.id, change(amount="300"), flow_users.pr)
    assert n.quote_amount == 300 and n.pending_conditions is None
    await svc.change("negotiation", n.id, change("寄拍", "500"), flow_users.pr)
    assert n.cooperation_mode == "送拍" and n.quote_amount == 300
    assert Decimal(n.pending_conditions["quote_amount"]) == 500
    with pytest.raises(AppException):
        await svc.change(
            "negotiation", n.id, change("寄拍", "500", confirm_pending=True), flow_users.pr2
        )
    await svc.change(
        "negotiation", n.id, change("寄拍", "500", confirm_pending=True), flow_users.pr_manager
    )
    assert n.quote_amount == 500 and n.cooperation_mode == "寄拍" and n.pending_conditions is None
    assert n.approved_conditions == {"cooperation_mode": "寄拍", "quote_amount": "300"}
    hidden = await NegotiationService(session).get(n.id, flow_users.operations)
    assert (
        hidden.quote_amount is None
        and hidden.approved_conditions is None
        and hidden.pending_conditions is None
    )


async def test_promotion_conditions_cost_and_shipped_boundary(
    session, flow_users, world, promotion_factory
):
    p = await promotion_factory.promotion(
        style=world.style,
        blogger=world.blogger,
        pr=flow_users.pr,
        sku_id=world.sku.id,
        cooperation_mode="寄拍",
        ship_status="待打单",
        quote_amount=Decimal("300"),
        cost_snapshot=Decimal(0),
    )
    p.approved_conditions = {"cooperation_mode": "寄拍", "quote_amount": "300"}
    world.sku.cost_price = Decimal("80")
    await session.flush()
    svc = CooperationConditionsService(session)
    await svc.change("promotion", p.id, change("送拍", "200"), flow_users.pr)
    assert p.cost_snapshot == 80 and p.quote_amount == 200
    await svc.change("promotion", p.id, change("置换", "200"), flow_users.pr)
    assert p.quote_amount == 0 and p.cost_snapshot == 80 and p.return_shipping_fee == 0
    await svc.change("promotion", p.id, change("寄拍", "300"), flow_users.pr)
    assert p.cost_snapshot == 0 and p.quote_amount == 300
    p.ship_status = "已发货"
    p.shipped_at = datetime.now(UTC)
    await session.flush()
    with pytest.raises(AppException, match="实际未发货"):
        await svc.change("promotion", p.id, change(), flow_users.pr)


async def test_duplicate_active_cancelled_history_and_single_suit(
    session, flow_users, world, tenant_a, product_factory, promotion_factory
):
    n = await world.make(flow_users.pr, "草稿")
    args = dict(
        tenant_id=tenant_a.id,
        pr_id=flow_users.pr.id,
        blogger_id=world.blogger.id,
        style_id=world.style.id,
        goods_main_id=None,
    )
    with pytest.raises(AppException) as exc:
        await check_cooperation(session, **args)
    assert exc.value.code == "COOPERATION_DUPLICATE"
    assert "quote_amount" not in exc.value.details
    single = await _goods(session, tenant_a, world.style, is_suit=False)
    with pytest.raises(AppException):
        await check_cooperation(session, **{**args, "goods_main_id": single.id})
    other_style = await product_factory.style()
    suit = await _goods(session, tenant_a, world.style, other_style, is_suit=True)
    await check_cooperation(session, **{**args, "goods_main_id": suit.id})
    await check_cooperation(session, **{**args, "pr_id": flow_users.pr2.id})
    n.status = "已取消"
    await session.flush()
    await check_cooperation(session, **args)
    await promotion_factory.promotion(
        style=world.style, blogger=world.blogger, pr=flow_users.pr, completed_at=datetime.now(UTC)
    )
    with pytest.raises(AppException) as exc:
        await check_cooperation(session, **args)
    assert exc.value.code == "COOPERATION_REPEAT_REQUIRED"
    await check_cooperation(session, **args, repeat_reason="第二轮内容")


async def test_service_create_cannot_bypass_guard(session, flow_users, world):
    await world.make(flow_users.pr, "审核驳回")
    with pytest.raises(AppException) as exc:
        await NegotiationService(session).create(
            NegotiationCreate(
                blogger_id=world.blogger.id,
                style_id=world.style.id,
                cooperation_mode="寄拍",
                quote_amount="100",
            ),
            flow_users.pr,
        )
    assert exc.value.code == "COOPERATION_DUPLICATE"


@pytest.mark.parametrize("state", ["主管待审", "待老板审核", "待补收货地址", "已定稿"])
async def test_cancel_only_rejected(session, flow_users, world, state):
    n = await world.make(flow_users.pr, state)
    with pytest.raises(AppException):
        await NegotiationService(session).cancel_rejected(n.id, None, flow_users.pr)


async def test_grouped_accounts_same_person_unlinked_accounts_independent(
    session, flow_users, world, blogger_factory
):
    from app.modules.blogger.account_schemas import AccountGroupInput
    from app.modules.blogger.account_service import AccountGroupService

    second = await blogger_factory.blogger(platform="抖音")
    await world.make(flow_users.pr, "主管待审")
    args = dict(
        tenant_id=flow_users.tenant.id,
        pr_id=flow_users.pr.id,
        blogger_id=second.id,
        style_id=world.style.id,
        goods_main_id=None,
    )
    await check_cooperation(session, **args)
    await AccountGroupService(session).save_group(
        AccountGroupInput(name="已关联同人", account_ids=[world.blogger.id, second.id]),
        flow_users.pr_manager,
    )
    with pytest.raises(AppException) as exc:
        await check_cooperation(session, **args)
    assert exc.value.code == "COOPERATION_DUPLICATE"


async def test_full_suit_extra_cost_and_linked_terms(
    session, flow_users, world, tenant_a, product_factory, promotion_factory
):
    from sqlalchemy import select

    from app.modules.product.goods_models import GoodsStyleItem
    from app.modules.promotion.models import Promotion, PromotionItem

    other = await product_factory.style()
    extra = await product_factory.style()
    other_sku = await product_factory.sku(other, cost_price=Decimal("99"))
    extra_sku = await product_factory.sku(extra, cost_price=Decimal("50"))
    goods = await _goods(session, tenant_a, world.style, other, is_suit=True)
    members = (
        await session.scalars(
            select(GoodsStyleItem).where(GoodsStyleItem.goods_main_id == goods.id)
        )
    ).all()
    for item in members:
        item.single_goods_cost = Decimal("30") if item.style_id == world.style.id else Decimal("40")
    n = await world.make(
        flow_users.pr, "已定稿", cooperation_mode="寄拍", quote_amount=Decimal("300")
    )
    p = await session.get(Promotion, n.promotion_id)
    p.goods_main_id = goods.id
    p.ship_status = "待打单"
    p.cooperation_mode = "寄拍"
    p.approved_conditions = n.approved_conditions = {
        "cooperation_mode": "寄拍",
        "quote_amount": "300",
    }
    for style, sku in [(world.style, world.sku), (other, other_sku), (extra, extra_sku)]:
        session.add(
            PromotionItem(
                tenant_id=tenant_a.id, promotion_id=p.id, style_id=style.id, sku_id=sku.id
            )
        )
    await session.flush()
    await CooperationConditionsService(session).change("negotiation", n.id, change(), flow_users.pr)
    assert p.cost_snapshot == Decimal("120")
    assert n.quote_amount == p.quote_amount == Decimal("200")
    assert n.cooperation_mode == p.cooperation_mode == "送拍"
    assert n.approved_conditions["quote_amount"] == "300"


async def test_pending_and_stale_warehouse_cannot_ship(
    session, flow_users, world, promotion_factory
):
    from app.modules.promotion.schemas import PromotionWarehouseWaybillRequest
    from app.modules.promotion.service import PromotionService

    p = await promotion_factory.promotion(
        style=world.style,
        blogger=world.blogger,
        pr=flow_users.pr,
        ship_status="待打单",
        cooperation_mode="寄拍",
        quote_amount=Decimal("300"),
    )
    svc = CooperationConditionsService(session)
    request = PromotionWarehouseWaybillRequest(courier="顺丰", waybill="SF123")
    await svc.change("promotion", p.id, change(amount="500"), flow_users.pr)
    with pytest.raises(AppException) as exc:
        await PromotionService(session).update_warehouse_waybill(
            p.id, request, flow_users.warehouse
        )
    assert exc.value.code == "CONDITIONS_PENDING"
    await svc.change(
        "promotion", p.id, change(amount="500", confirm_pending=True), flow_users.pr_manager
    )
    with pytest.raises(AppException) as exc:
        await PromotionService(session).update_warehouse_waybill(
            p.id, request, flow_users.warehouse
        )
    assert exc.value.code == "CONDITIONS_CONFLICT"
    result = await PromotionService(session).update_warehouse_waybill(
        p.id,
        request.model_copy(update={"expected_conditions_changed_at": p.conditions_changed_at}),
        flow_users.warehouse,
    )
    assert result.ship_status == "已发货"


@pytest.mark.parametrize(
    "override",
    [
        {"ship_status": None},
        {"publish_status": "已发布"},
        {"recall_status": "召回中"},
        {"settlement_status": "待付款"},
    ],
)
async def test_legacy_and_downstream_not_editable(
    session, flow_users, world, promotion_factory, override
):
    p = await promotion_factory.promotion(
        style=world.style,
        blogger=world.blogger,
        pr=flow_users.pr,
        **{"ship_status": "待发货", **override},
    )
    with pytest.raises(AppException) as exc:
        await CooperationConditionsService(session).change(
            "promotion", p.id, change(), flow_users.pr
        )
    assert exc.value.code == "CONDITIONS_LOCKED"


@pytest.mark.rls
async def test_real_rls_guards_existing_cooperation_and_terms(
    session, flow_users, world, tenant_b, negotiation_factory, product_factory, blogger_factory
):
    from sqlalchemy import select, text

    from app.modules.negotiation.models import Negotiation
    from tests.integration.test_return_freight_payment_rls import _as_app

    mine = await world.make(flow_users.pr, "待补收货地址")
    other = await negotiation_factory.negotiation(
        tenant=tenant_b,
        pr=flow_users.pr,
        style=await product_factory.style(tenant=tenant_b),
        blogger=await blogger_factory.blogger(tenant=tenant_b),
        status="待补收货地址",
    )
    tid, other_id = flow_users.tenant.id, other.id
    await _as_app(session, tid)
    assert await session.scalar(select(Negotiation.id).where(Negotiation.id == other_id)) is None
    with pytest.raises(AppException) as exc:
        await CooperationConditionsService(session).change(
            "negotiation", other_id, change(), flow_users.pr
        )
    assert exc.value.status_code == 404
    await CooperationConditionsService(session).change(
        "negotiation", mine.id, change(), flow_users.pr
    )
    await _as_app(session, tid)
    with pytest.raises(AppException) as exc:
        await check_cooperation(
            session,
            tenant_id=tid,
            pr_id=flow_users.pr.id,
            blogger_id=world.blogger.id,
            style_id=world.style.id,
            goods_main_id=None,
        )
    assert exc.value.code == "COOPERATION_DUPLICATE"
    await session.execute(text("RESET ROLE"))
    assert await session.scalar(
        text("SELECT quote_amount FROM negotiation WHERE id = :id"), {"id": other_id}
    ) == Decimal("500")


async def test_import_cannot_bypass_current_owner_guard(session, flow_users, world):
    from datetime import date

    from app.modules.importer.adapters.promotion import PromotionImportAdapter
    from app.modules.importer.exceptions import RowValidationError

    await world.make(flow_users.pr, "主管待审")
    with pytest.raises(RowValidationError, match="已有进行中"):
        await PromotionImportAdapter().upsert(
            {
                "style_code": world.style.style_code,
                "xiaohongshu_id": world.blogger.xiaohongshu_id,
                "quote_amount": Decimal("100"),
                "cooperation_date": date.today(),
            },
            session=session,
            tenant_id=flow_users.tenant.id,
            actor_id=flow_users.pr.id,
        )


async def test_reassign_checks_current_target_pr(session, flow_users, world):
    from app.modules.negotiation.schemas import NegotiationReassignRequest

    source = await world.make(flow_users.pr2, "主管待审")
    await world.make(flow_users.pr, "主管待审")
    with pytest.raises(AppException) as exc:
        await NegotiationService(session).reassign(
            source.id,
            NegotiationReassignRequest(pr_id=flow_users.pr.id, reason="交接"),
            flow_users.admin,
        )
    assert exc.value.code == "COOPERATION_DUPLICATE"
    assert source.pr_id == flow_users.pr2.id
