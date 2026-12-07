"""自动成本/明确广告归属/费用分项在真实数据库上的回归。"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.tenancy import tenant_id_ctx
from app.modules.collect.models import AdDaily
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.goods_repository import GoodsListFilters
from app.modules.product.goods_schemas import GoodsMainCreate, GoodsMainUpdate, GoodsStyleItemIn
from app.modules.product.goods_service import GoodsService
from app.modules.product.platform_product_models import PlatformProduct, PlatformProductGoods
from app.modules.promotion.repository import PromotionRepository
from app.modules.report.advanced_repository import ProductionRepository
from app.modules.report.production_service import ProductionService
from app.modules.report.summary_models import ProductRoiSummary
from app.modules.report.summary_refresh_service import SummaryRefreshService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
DAY = date(2026, 12, 6)


async def goods(session, tenant, style):
    g = GoodsMain(tenant_id=tenant.id, goods_code=uuid4().hex, goods_title="合成商品")
    session.add(g)
    await session.flush()
    session.add(GoodsStyleItem(tenant_id=tenant.id, goods_main_id=g.id, style_id=style.id))
    await session.flush()
    return g


async def test_cost_auto_override_selected_sku_and_old_snapshot(
    session, tenant_a, factory, admin_role, product_factory, promotion_factory, blogger_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        user = await factory.user(tenant_a, roles=[admin_role])
        style = await product_factory.style()
        low = await product_factory.sku(style, cost_price=Decimal("100"))
        high = await product_factory.sku(style, cost_price=Decimal("120"))
        svc = GoodsService(session)
        made = await svc.create(
            GoodsMainCreate(goods_title="自动", items=[GoodsStyleItemIn(style_id=style.id)]),
            tenant_id=tenant_a.id,
            user_id=user.id,
        )
        assert made.items[0].single_goods_cost is None
        assert made.items[0].effective_cost == made.total_cost == Decimal("120")
        repo = PromotionRepository(session)
        assert await repo.sum_goods_sample_cost(made.id, [(style.id, low.id)]) == Decimal("100")
        old = await promotion_factory.promotion(
            style=style,
            blogger=await blogger_factory.blogger(),
            pr=user,
            goods_main_id=made.id,
            cost_snapshot=Decimal("100"),
        )
        high.cost_price = Decimal("150")
        await session.flush()
        rows, _ = await svc.list_goods(tenant_id=tenant_a.id, filters=GoodsListFilters())
        assert next(r for r in rows if r.id == made.id).total_cost == Decimal("150")
        assert (await svc.get(made.id)).items[0].single_goods_cost is None
        assert (
            await ProductionRepository(session).goods_unit_costs(
                tenant_id=tenant_a.id, goods_ids=[made.id]
            )
        )[made.id] == Decimal("150")
        await session.refresh(old)
        assert old.cost_snapshot == Decimal("100")
        await svc.update(
            made.id,
            GoodsMainUpdate(
                items=[GoodsStyleItemIn(style_id=style.id, single_goods_cost=Decimal("80"))]
            ),
            user_id=user.id,
        )
        assert await repo.sum_goods_sample_cost(made.id, [(style.id, low.id)]) == Decimal("80")
        await svc.update(
            made.id, GoodsMainUpdate(items=[GoodsStyleItemIn(style_id=style.id)]), user_id=user.id
        )
        low.cost_price = None
        await session.flush()
        assert await repo.sum_goods_sample_cost(made.id, [(style.id, low.id)]) is None
        assert (await svc.get(made.id)).total_cost == Decimal("150")
        other = await product_factory.style()
        missing = await product_factory.sku(other, cost_price=None)
        suite = await svc.create(
            GoodsMainCreate(
                goods_title="套装",
                items=[GoodsStyleItemIn(style_id=style.id), GoodsStyleItemIn(style_id=other.id)],
            ),
            tenant_id=tenant_a.id,
            user_id=user.id,
        )
        assert (await svc.get(suite.id)).cost_missing_count == 1
        assert (
            await repo.sum_goods_sample_cost(
                suite.id, [(style.id, high.id), (other.id, missing.id)]
            )
            is None
        )
        missing.cost_price = Decimal("30")
        await session.flush()
        assert await repo.sum_goods_sample_cost(
            suite.id, [(style.id, high.id), (other.id, missing.id)]
        ) == Decimal("180")
    finally:
        tenant_id_ctx.reset(token)


@pytest.mark.parametrize(
    "case,expected",
    [
        ("fallback", "472.65"),
        ("wx_priority", "472.65"),
        ("wx_inactive", "0"),
        ("wx_unassigned", "0"),
        ("qn_inactive", "0"),
        ("wrong_fk", "0"),
        ("non_product", "0"),
        ("unknown_subject", "0"),
    ],
)
async def test_ad_unique_attribution(session, tenant_a, product_factory, case, expected):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        style = await product_factory.style()
        target = await goods(session, tenant_a, style)
        other = await goods(session, tenant_a, style)
        pid = uuid4().hex
        qn = PlatformProduct(
            tenant_id=tenant_a.id,
            platform="千牛",
            platform_id=pid,
            goods_main_id=target.id,
            style_id=style.id,
            channel="直播",
            is_active=case != "qn_inactive",
        )
        session.add(qn)
        await session.flush()
        # Shared cooperation member must not multiply this one sales fact.
        session.add(
            PlatformProductGoods(
                tenant_id=tenant_a.id, platform_product_id=qn.id, goods_main_id=other.id
            )
        )
        if case.startswith("wx_"):
            session.add(
                PlatformProduct(
                    tenant_id=tenant_a.id,
                    platform="万相台",
                    platform_id=pid,
                    goods_main_id=None if case == "wx_unassigned" else other.id,
                    style_id=style.id,
                    is_active=case != "wx_inactive",
                )
            )
        session.add(
            AdDaily(
                tenant_id=tenant_a.id,
                platform_product_id=qn.id if case == "wrong_fk" else None,
                platform_id_snapshot=pid,
                date=DAY,
                cost=Decimal("472.65"),
                extra={}
                if case == "unknown_subject"
                else {"主体类型": "计划" if case == "non_product" else "商品"},
            )
        )
        await session.flush()
        repo = ProductionRepository(session)
        rows = await repo.aggregate_by_goods(
            tenant_id=tenant_a.id, date_from=DAY, date_to=DAY, exclude_brushing=False
        )
        assert sum(r["ad_spend"] for r in rows) == Decimal(expected)
        trend = await repo.daily_trend_by_goods(
            tenant_id=tenant_a.id, goods_id=None, date_from=DAY, date_to=DAY, exclude_brushing=False
        )
        assert sum(r["ad_spend"] for r in trend) == Decimal(expected)
        gap_count, gap_spend = await repo.unassigned_ads(
            tenant_id=tenant_a.id, date_from=DAY, date_to=DAY
        )
        assert (gap_count, gap_spend) == (
            (0, Decimal("0")) if Decimal(expected) else (1, Decimal("472.65"))
        )
        if Decimal(expected):
            nonzero = [r for r in rows if r["ad_spend"]]
            assert len(nonzero) == 1
            assert nonzero[0]["goods_id"] == (other.id if case == "wx_priority" else target.id)
        if case == "fallback":
            await SummaryRefreshService(session).refresh(
                tenant_id=tenant_a.id, date_from=DAY, date_to=DAY
            )
            values = (
                (
                    await session.execute(
                        select(ProductRoiSummary.ad_spend).where(
                            ProductRoiSummary.tenant_id == tenant_a.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert sum(values) == Decimal("472.65")
            live = await ProductionService(session).get_goods_rows(
                tenant_a.id, (DAY, DAY), exclude_brushing=False, use_summary=False
            )
            summary = await ProductionService(session).get_goods_rows(
                tenant_a.id, (DAY, DAY), exclude_brushing=False, use_summary=True, source="summary"
            )
            assert [(r.goods_id, r.ad_spend) for r in live] == [
                (r.goods_id, r.ad_spend) for r in summary
            ]
    finally:
        tenant_id_ctx.reset(token)


async def test_parts_same_set_and_missing_sample(
    session, tenant_a, factory, admin_role, product_factory, blogger_factory, promotion_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        style = await product_factory.style()
        target = await goods(session, tenant_a, style)
        user = await factory.user(tenant_a, roles=[admin_role])
        blogger = await blogger_factory.blogger()
        for mode, cost, published, day in [
            ("送拍", Decimal("120"), True, DAY),
            ("送拍", None, True, DAY),
            ("寄拍", Decimal("0"), True, DAY),
            ("送拍", Decimal("20"), False, DAY),
            ("送拍", Decimal("20"), True, date(2026, 12, 5)),
        ]:
            p = await promotion_factory.promotion(
                style=style,
                blogger=blogger,
                pr=user,
                goods_main_id=target.id,
                cooperation_date=day,
                quote_amount=Decimal("50"),
                cost_snapshot=cost,
                publish_status="已发布" if published else "待发布",
            )
            p.cooperation_mode = mode
            p.return_shipping_fee = Decimal("5")
        await session.flush()
        await SummaryRefreshService(session).refresh(
            tenant_id=tenant_a.id, date_from=DAY, date_to=DAY
        )
        for source in ("live", "summary"):
            rows = await ProductionService(session).get_goods_rows(
                tenant_a.id, (DAY, DAY), exclude_brushing=False, use_summary=True, source=source
            )
            (r,) = rows
            assert r.promo_service_fee == Decimal("150")
            assert r.promo_sample_cost == Decimal("120")
            assert r.promo_return_shipping == Decimal("15")
            assert (
                r.promo_cost
                == r.promo_service_fee + r.promo_sample_cost + r.promo_return_shipping
                == Decimal("285")
            )
            assert r.promo_missing_cost_count == 1
    finally:
        tenant_id_ctx.reset(token)


async def test_ad_does_not_use_other_tenant_link(session, tenant_a, tenant_b, product_factory):
    token = tenant_id_ctx.set(tenant_b.id)
    try:
        style = await product_factory.style(tenant=tenant_b)
        target = await goods(session, tenant_b, style)
        pid = uuid4().hex
        session.add(
            PlatformProduct(
                tenant_id=tenant_b.id,
                platform="千牛",
                platform_id=pid,
                goods_main_id=target.id,
                style_id=style.id,
            )
        )
        await session.flush()
        tenant_id_ctx.set(tenant_a.id)
        session.add(
            AdDaily(
                tenant_id=tenant_a.id,
                platform_id_snapshot=pid,
                date=DAY,
                cost=Decimal("100"),
                extra={"主体类型": "商品"},
            )
        )
        await session.flush()
        # Tests migrate as postgres; grant only SELECT on this query's tables in this transaction.
        await session.execute(
            text(
                "GRANT SELECT ON goods_main, goods_style_item, style, sku, platform_product, platform_product_goods, qianniu_daily, ad_daily, promotion, order_adjustment TO clothing_app"
            )
        )
        await session.execute(text("SET LOCAL ROLE clothing_app"))
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_a.id)}
        )
        rows = await ProductionRepository(session).aggregate_by_goods(
            tenant_id=tenant_a.id, date_from=DAY, date_to=DAY, exclude_brushing=False
        )
        assert rows == []
    finally:
        tenant_id_ctx.reset(token)


@pytest.mark.parametrize("mode, expected", [("送拍", "130"), ("置换", "130"), ("寄拍", "0")])
async def test_new_promotion_snapshots_selected_member_skus(
    session, tenant_a, flow_users, product_factory, blogger_factory, mode, expected
):
    from app.modules.promotion.schemas import GoodsItemIn, PromotionCreate
    from app.modules.promotion.service import PromotionService

    token = tenant_id_ctx.set(tenant_a.id)
    try:
        first, second = await product_factory.style(), await product_factory.style()
        selected = await product_factory.sku(first, cost_price=Decimal("100"))
        await product_factory.sku(first, cost_price=Decimal("200"))
        other = await product_factory.sku(second, cost_price=Decimal("30"))
        await product_factory.sku(second, cost_price=Decimal("80"))
        suite = await GoodsService(session).create(
            GoodsMainCreate(
                goods_title="自动两件套",
                items=[GoodsStyleItemIn(style_id=first.id), GoodsStyleItemIn(style_id=second.id)],
            ),
            tenant_id=tenant_a.id,
            user_id=flow_users.admin.id,
        )
        assert suite.total_cost == Decimal("280")
        blogger = await blogger_factory.blogger()
        created = await PromotionService(session).create_promotion(
            PromotionCreate(
                style_id=first.id,
                goods_main_id=suite.id,
                blogger_id=blogger.id,
                platform="小红书",
                cooperation_mode=mode,
                quote_amount=Decimal("50"),
                need_shipping=True,
                receiver_name="测试",
                receiver_phone="13812345678",
                receiver_address="测试地址",
                items=[
                    GoodsItemIn(style_id=first.id, sku_id=selected.id),
                    GoodsItemIn(style_id=second.id, sku_id=other.id),
                ],
            ),
            flow_users.pr_manager,
        )
        assert created.cost_snapshot == Decimal(expected)
        if mode == "置换":
            assert created.quote_amount == Decimal("0")
    finally:
        tenant_id_ctx.reset(token)
