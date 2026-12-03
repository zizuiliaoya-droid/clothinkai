"""Shared sales IDs must not alter cooperation identity or multiply sales/costs."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.collect.models import AdDaily, QianniuDaily
from app.modules.negotiation.schemas import (
    NegotiationCreate,
    NegotiationFinalReviewRequest,
    NegotiationReceiverConfirm,
    NegotiationReviewRequest,
    NegotiationSelectionUpdate,
)
from app.modules.negotiation.service import NegotiationService
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.platform_product_models import PlatformProduct, PlatformProductGoods
from app.modules.product.platform_product_schemas import (
    PlatformProductCreate,
    PlatformProductUpdate,
)
from app.modules.product.platform_product_service import PlatformProductService
from app.modules.product.sales_links import resolve_sales_link, sales_links_for_goods
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import GoodsItemIn
from app.modules.promotion.urge_calculator import get_today
from app.modules.report.advanced_repository import (
    DrillFilters,
    DrillRepository,
    ProductionRepository,
)
from app.modules.report.pr_scope import PR_SCOPE_ALL
from app.modules.report.production_service import ProductionService
from app.modules.report.summary_refresh_service import SummaryRefreshService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
D = date(2026, 12, 2)


async def goods(session, tenant, styles, title):
    result = GoodsMain(
        tenant_id=tenant.id,
        goods_code=uuid4().hex,
        goods_title=title,
        short_name=title,
        is_suit=len(styles) > 1,
    )
    session.add(result)
    await session.flush()
    for i, style in enumerate(styles):
        session.add(
            GoodsStyleItem(
                tenant_id=tenant.id,
                goods_main_id=result.id,
                style_id=style.id,
                single_goods_cost=Decimal(30 + i * 70),
            )
        )
    await session.flush()
    return result


async def setup_links(session, tenant_a, product_factory, factory, admin_role):
    a, b = await product_factory.style(), await product_factory.style()
    single = await goods(session, tenant_a, [a], "单品A")
    suit = await goods(session, tenant_a, [a, b], "套装AB")
    user = await factory.user(tenant_a, roles=[admin_role])
    svc = PlatformProductService(session)
    link = await svc.create(
        PlatformProductCreate(
            platform="千牛", platform_id="SHARED-P", style_id=a.id, goods_main_id=single.id
        ),
        user.id,
    )
    payload = PlatformProductCreate(
        platform="千牛", platform_id="SHARED-P", style_id=a.id, goods_main_id=suit.id
    )
    shared = await svc.associate(payload, user.id)
    assert shared.id == link.id and shared.goods_main_id == single.id
    await svc.associate(payload, user.id)
    assert await session.scalar(select(func.count()).select_from(PlatformProductGoods)) == 1
    assert await session.scalar(select(func.count()).select_from(PlatformProduct)) == 1
    return a, b, single, suit, user, link


async def test_shared_link_sales_once_costs_and_summary_match(
    session,
    tenant_a,
    product_factory,
    factory,
    admin_role,
    promotion_factory,
    blogger_factory,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        a, _, single, suit, _, link = await setup_links(
            session, tenant_a, product_factory, factory, admin_role
        )
        blogger = await blogger_factory.blogger()
        for unit, fee, sample in [(single, 700, 30), (suit, 900, 130)]:
            promo = await promotion_factory.promotion(
                style=a,
                blogger=blogger,
                internal_code=uuid4().hex[:12],
                goods_main_id=unit.id,
                cooperation_date=D,
                publish_status="已发布",
                cooperation_mode="送拍",
                quote_amount=Decimal(fee),
                cost_snapshot=Decimal(sample),
            )
            promo.sales_platform_product_id = await resolve_sales_link(
                session, goods_main_id=unit.id
            )
        session.add(
            QianniuDaily(
                tenant_id=tenant_a.id,
                platform_product_id=link.id,
                platform_id_snapshot="SHARED-P",
                date=D,
                pay_amount=Decimal(10000),
                pay_orders=10,
                visitors=20,
            )
        )
        ad_link = PlatformProduct(
            tenant_id=tenant_a.id,
            platform="万相台",
            platform_id="DIFFERENT-AD-ID",
            style_id=a.id,
            goods_main_id=single.id,
            channel="普通",
        )
        session.add(ad_link)
        await session.flush()
        session.add(
            AdDaily(
                tenant_id=tenant_a.id,
                platform_product_id=ad_link.id,
                platform_id_snapshot=ad_link.platform_id,
                date=D,
                cost=Decimal(200),
                gmv=Decimal(8000),
                impressions=100,
                clicks=10,
            )
        )
        await session.commit()
        svc = ProductionService(session)
        live = await svc.get_report(tenant_a.id, (D, D), use_summary=False, show_margin=True)
        assert len(live.items) == 1
        row = live.items[0]
        assert row.goods_id == single.id and row.shared_sales
        assert row.pay_amount == 10000 and row.ad_spend == 200
        assert row.promo_cost == 1760 and row.total_spend == 1960
        assert row.goods_cost_total is None and row.gross_profit is None
        assert sorted(
            (p.name, p.cooperations, p.sample_cost, p.total_cost) for p in row.cooperation_breakdown
        ) == [("单品A", 1, Decimal(30), Decimal(730)), ("套装AB", 1, Decimal(130), Decimal(1030))]
        daily = await ProductionRepository(session).daily_trend_by_goods(
            tenant_id=tenant_a.id, goods_id=single.id, date_from=D, date_to=D
        )
        assert (
            len(daily) == 1 and daily[0]["promo_cost"] == 1760 and daily[0]["pay_amount"] == 10000
        )
        await SummaryRefreshService(session).refresh(tenant_id=tenant_a.id, date_from=D, date_to=D)
        await session.commit()
        summary = await svc.get_report(tenant_a.id, (D, D), use_summary=True, show_margin=True)
        assert summary.model_dump() == live.model_dump()
        # Adding a shared link never changes the actual cooperation goods.
        filters = DrillFilters(
            tenant_id=tenant_a.id,
            date_from=D,
            date_to=D,
            pr_scope=PR_SCOPE_ALL,
            goods_id=single.id,
            seasons=None,
            publish_status="已发布",
        )
        assert await DrillRepository(session).count(filters) == 1
        assert await DrillRepository(session).count(replace(filters, sales_scope=True)) == 2
    finally:
        tenant_id_ctx.reset(token)


async def test_sales_target_explicit_when_ambiguous_and_preserves_sources(
    session,
    tenant_a,
    product_factory,
    factory,
    admin_role,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        a, _, single, suit, user, link = await setup_links(
            session, tenant_a, product_factory, factory, admin_role
        )
        assert await resolve_sales_link(session, goods_main_id=suit.id) == link.id
        svc = PlatformProductService(session)
        other = await svc.create(
            PlatformProductCreate(
                platform="千牛",
                platform_id="OTHER",
                style_id=a.id,
                goods_main_id=suit.id,
                channel="直播",
            ),
            user.id,
        )
        with pytest.raises(ValidationError, match="多个销售核算目标"):
            await resolve_sales_link(session, goods_main_id=suit.id)
        assert (
            await resolve_sales_link(session, goods_main_id=suit.id, selected_id=other.id)
            == other.id
        )
        assert await resolve_sales_link(session, goods_main_id=suit.id, explicit=True) is None
        with pytest.raises(ValidationError, match="未关联"):
            await resolve_sales_link(session, goods_main_id=single.id, selected_id=other.id)
        with pytest.raises(ValidationError, match="渠道"):
            await svc.associate(
                PlatformProductCreate(
                    platform="千牛",
                    platform_id="SHARED-P",
                    style_id=a.id,
                    goods_main_id=suit.id,
                    channel="直播",
                ),
                user.id,
            )
        links = await sales_links_for_goods(session, suit.id)
        assert {p.id for p in links} == {link.id, other.id}
    finally:
        tenant_id_ctx.reset(token)


async def test_used_sales_link_cannot_move_cooperation_costs(
    session,
    tenant_a,
    product_factory,
    factory,
    admin_role,
    promotion_factory,
    blogger_factory,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        a, _, _, suit, user, link = await setup_links(
            session, tenant_a, product_factory, factory, admin_role
        )
        promo = await promotion_factory.promotion(
            style=a, blogger=await blogger_factory.blogger(), goods_main_id=suit.id
        )
        promo.sales_platform_product_id = link.id
        await session.commit()
        with pytest.raises(ValidationError, match="不能改变"):
            await PlatformProductService(session).update(
                link.id, PlatformProductUpdate(channel="直播"), user.id
            )
        await session.rollback()
    finally:
        tenant_id_ctx.reset(token)


async def test_legacy_empty_cooperation_never_follows_later_bundle(
    session,
    tenant_a,
    product_factory,
    promotion_factory,
    blogger_factory,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        a, b = await product_factory.style(), await product_factory.style()
        promo = await promotion_factory.promotion(
            style=a,
            blogger=await blogger_factory.blogger(),
            cooperation_date=D,
            publish_status="已发布",
            quote_amount=Decimal(700),
            cost_snapshot=Decimal(30),
        )
        promo.created_at = datetime.now(UTC) - timedelta(days=1)
        await session.flush()
        await goods(session, tenant_a, [a, b], "后来套装")
        filters = DrillFilters(
            tenant_id=tenant_a.id,
            date_from=D,
            date_to=D,
            pr_scope=PR_SCOPE_ALL,
            goods_id=None,
            seasons=None,
            publish_status=None,
        )
        rows = await DrillRepository(session).page(filters, limit=10, offset=0)
        assert len(rows) == 1 and rows[0]["total_promo_cost"] == 730
        assert not await ProductionRepository(session).aggregate_by_goods(
            tenant_id=tenant_a.id, date_from=D, date_to=D, exclude_brushing=False
        )
        # Later creating a standalone goods object also must not move this historic record.
        await goods(session, tenant_a, [a], "后来单品")
        assert not await ProductionRepository(session).aggregate_by_goods(
            tenant_id=tenant_a.id, date_from=D, date_to=D, exclude_brushing=False
        )
    finally:
        tenant_id_ctx.reset(token)


@pytest.mark.parametrize("pending", [False, True])
async def test_negotiation_to_promotion_keeps_bundle_and_sales_target(
    session,
    tenant_a,
    product_factory,
    factory,
    admin_role,
    blogger_factory,
    flow_users,
    pending,
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        a, b, single, suit, _, link = await setup_links(
            session, tenant_a, product_factory, factory, admin_role
        )
        svc = NegotiationService(session)
        selection = {} if pending else {"style_id": a.id, "goods_main_id": suit.id}
        draft = await svc.create(
            NegotiationCreate(
                blogger_id=(await blogger_factory.blogger()).id,
                cooperation_mode="送拍",
                selection_pending=pending,
                quote_amount=Decimal(900),
                scheduled_publish_date=get_today() + timedelta(days=10),
                **selection,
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
        if pending:
            await svc.select_goods(
                draft.id,
                NegotiationSelectionUpdate(style_id=a.id, goods_main_id=suit.id),
                flow_users.pr,
            )
        selected = await svc.get(draft.id, flow_users.pr)
        assert selected.goods_main_id == suit.id and selected.sales_platform_product_id == link.id
        assert {row.style_id for row in selected.items} == {a.id, b.id}
        sku_a, sku_b = await product_factory.sku(a), await product_factory.sku(b)
        # 停用只阻止新单选择，不改变已审批合作的销售目标。
        (await session.get(PlatformProduct, link.id)).is_active = False
        await session.flush()
        with pytest.raises(ValidationError):
            await resolve_sales_link(
                session, goods_main_id=suit.id, selected_id=link.id, explicit=True
            )
        final = await svc.confirm_receiver(
            draft.id,
            NegotiationReceiverConfirm(
                receiver_name="测试",
                receiver_phone="13800138000",
                receiver_address="杭州测试地址",
                selection=NegotiationSelectionUpdate(
                    style_id=a.id,
                    goods_main_id=suit.id,
                    items=[
                        GoodsItemIn(style_id=a.id, sku_id=sku_a.id),
                        GoodsItemIn(style_id=b.id, sku_id=sku_b.id),
                    ],
                ),
            ),
            flow_users.pr,
        )
        promotion = await session.get(Promotion, final.promotion_id)
        assert promotion.goods_main_id == suit.id != single.id
        assert promotion.sales_platform_product_id == link.id
        assert promotion.quote_amount == 900 and promotion.cost_snapshot == 130
    finally:
        tenant_id_ctx.reset(token)
