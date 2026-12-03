"""合作组合决定发货与样品成本，销售链接共享不能改变历史合作。"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.negotiation.schemas import NegotiationCreate
from app.modules.negotiation.service import NegotiationService
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.goods_repository import GoodsListFilters, GoodsRepository
from app.modules.product.goods_schemas import GoodsMainCreate, GoodsMainUpdate, GoodsStyleItemIn
from app.modules.product.goods_service import GoodsService
from app.modules.product.platform_product_models import PlatformProduct, PlatformProductGoods
from app.modules.product.schemas import StyleCreate
from app.modules.product.service import StyleService
from app.modules.promotion.enums import CooperationMode, ShipStatus
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import (
    GoodsItemIn,
    PromotionCreate,
    PromotionShipPushRequest,
    PromotionUpdate,
)
from app.modules.promotion.service import PromotionService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_imported_single_short_name_labels_and_finds_suit_members(
    session, tenant_a, flow_users, product_factory, blogger_factory
):
    """真实导入只写 goods.short_name：套装选项与谈款成员仍能显示/搜索简称。"""
    a = await product_factory.style(
        style_code="IMPORT-A", style_name="很长的商品导出标题", short_name=None
    )
    b = await product_factory.style(style_code="IMPORT-B", style_name="背心全称", short_name="背心")
    service = GoodsService(session)
    # 多个单品时优先启用者，再取最早建立的具名商品；不采用套装自己的简称。
    for name, active, year in [
        ("停用旧称", False, 2019),
        ("小花", True, 2020),
        ("后建别名", True, 2021),
    ]:
        single = await service.create(
            GoodsMainCreate(
                goods_title="单品", short_name=name, items=[GoodsStyleItemIn(style_id=a.id)]
            ),
            tenant_id=tenant_a.id,
            user_id=flow_users.admin.id,
        )
        model = await session.get(GoodsMain, single.id)
        model.is_active = active
        model.created_at = datetime(year, 1, 1, tzinfo=UTC)
    suite = await service.create(
        GoodsMainCreate(
            goods_title="两件套",
            short_name="套装自己的名字",
            items=[GoodsStyleItemIn(style_id=a.id), GoodsStyleItemIn(style_id=b.id)],
        ),
        tenant_id=tenant_a.id,
        user_id=flow_users.admin.id,
    )
    assert [item.style_short_name for item in suite.items] == ["小花", "背心"]
    rows, _ = await service.list_goods(
        tenant_id=tenant_a.id, filters=GoodsListFilters(keyword="小花", is_suit=True)
    )
    assert [row.id for row in rows] == [suite.id]
    assert [item.style_short_name for item in rows[0].items] == ["小花", "背心"]
    negotiation = await NegotiationService(session).create(
        NegotiationCreate(
            blogger_id=(await blogger_factory.blogger()).id,
            style_id=a.id,
            goods_main_id=suite.id,
            cooperation_mode="寄拍",
        ),
        flow_users.pr_manager,
    )
    assert [item.display_short_name for item in negotiation.items] == ["小花", "背心"]
    assert negotiation.cooperation_label == "（IMPORT-A 小花 & IMPORT-B 背心）"
    await session.refresh(a)
    assert a.short_name is None  # 读取投影不向 Style 写回，发货成员也不改变。
    assert [item.style_id for item in negotiation.items] == [a.id, b.id]


async def test_manual_style_immediately_has_cooperation_goods(session, tenant_a, flow_users):
    style = await StyleService(session).create_style(
        StyleCreate(style_code="MANUAL-" + uuid4().hex[:8], style_name="手工新款"), flow_users.admin
    )
    rows, total = await GoodsService(session).list_goods(
        tenant_id=tenant_a.id, filters=GoodsListFilters(keyword=style.style_code)
    )
    assert total == 1 and not rows[0].is_suit
    assert [i.style_id for i in rows[0].items] == [style.id]


async def test_backfill_missing_singles_keeps_old_bundle_and_history(
    session, tenant_a, flow_users, product_factory
):
    import importlib.util
    from pathlib import Path

    a, b = await product_factory.style(), await product_factory.style()
    old = await _goods(session, tenant_a, flow_users.admin, (a, "30"), (b, "100"))
    module_spec = importlib.util.spec_from_file_location(
        "migration079", Path(__file__).parents[2] / "alembic/versions/079_shared_sales_links.py"
    )
    migration = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(migration)
    connection = await session.connection()
    await connection.run_sync(migration.backfill_single_goods)
    await connection.run_sync(migration.backfill_single_goods)
    rows = (
        await session.execute(
            select(GoodsMain, GoodsStyleItem)
            .join(GoodsStyleItem, GoodsStyleItem.goods_main_id == GoodsMain.id)
            .where(GoodsStyleItem.style_id.in_([a.id, b.id]))
        )
    ).all()
    assert len(rows) == 4
    assert sum(not g.is_suit for g, _ in rows) == 2
    assert sum(g.id == old.id for g, _ in rows) == 2


@pytest.mark.parametrize("mode,expected", [("送拍", None), ("寄拍", Decimal("0"))])
async def test_partial_bundle_cost_is_not_treated_as_complete(
    session, tenant_a, flow_users, product_factory, blogger_factory, mode, expected
):
    a, b = await product_factory.style(), await product_factory.style()
    sku = await product_factory.sku(style=a, cost_price=Decimal("30"))
    suite = await GoodsService(session).create(
        GoodsMainCreate(
            goods_title="待补成本套装",
            items=[
                GoodsStyleItemIn(style_id=a.id, single_goods_cost=Decimal("30")),
                GoodsStyleItemIn(style_id=b.id),
            ],
        ),
        tenant_id=tenant_a.id,
        user_id=flow_users.admin.id,
    )
    payload = _payload(a, sku, await blogger_factory.blogger(), goods_main_id=suite.id)
    payload.cooperation_mode = CooperationMode(mode)
    response = await PromotionService(session).create_promotion(payload, flow_users.pr_manager)
    assert (await session.get(Promotion, response.id)).cost_snapshot == expected


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


async def _goods(session, tenant_a, user, *styles):
    return await GoodsService(session).create(
        GoodsMainCreate(
            goods_title="测试合作商品",
            items=[
                GoodsStyleItemIn(style_id=style.id, single_goods_cost=Decimal(cost), sort_order=i)
                for i, (style, cost) in enumerate(styles)
            ],
        ),
        tenant_id=tenant_a.id,
        user_id=user.id,
    )


def _payload(style, sku, blogger, **kwargs):
    return PromotionCreate(
        style_id=style.id,
        sku_id=sku.id,
        blogger_id=blogger.id,
        platform="小红书",
        cooperation_mode="送拍",
        quote_amount=Decimal("200"),
        receiver_name="测试收件人",
        receiver_phone="13812345678",
        receiver_address="杭州测试地址",
        need_shipping=True,
        **kwargs,
    )


@pytest.mark.parametrize("reference", ["negotiation", "promotion", "direct_link", "shared_link"])
async def test_referenced_goods_members_are_fixed_but_cost_and_name_can_change(
    session, tenant_a, flow_users, product_factory, blogger_factory, promotion_factory, reference
):
    a = await product_factory.style()
    b = await product_factory.style()
    goods = await _goods(session, tenant_a, flow_users.admin, (a, "30"))
    blogger = await blogger_factory.blogger()
    if reference == "negotiation":
        await NegotiationService(session).create(
            NegotiationCreate(
                blogger_id=blogger.id,
                style_id=a.id,
                goods_main_id=goods.id,
                cooperation_mode="送拍",
            ),
            flow_users.pr_manager,
        )
    elif reference == "promotion":
        await promotion_factory.promotion(
            style=a, blogger=blogger, pr=flow_users.pr, goods_main_id=goods.id
        )
    else:
        owner = goods
        if reference == "shared_link":
            owner = await _goods(session, tenant_a, flow_users.admin, (b, "40"))
        link = PlatformProduct(
            tenant_id=tenant_a.id,
            platform="千牛",
            platform_id=uuid4().hex,
            goods_main_id=owner.id,
            style_id=a.id,
        )
        session.add(link)
        await session.flush()
        if reference == "shared_link":
            session.add(
                PlatformProductGoods(
                    tenant_id=tenant_a.id, platform_product_id=link.id, goods_main_id=goods.id
                )
            )
            await session.flush()

    service = GoodsService(session)
    with pytest.raises(ValidationError, match="不能更换成员"):
        await service.update(
            goods.id,
            GoodsMainUpdate(
                items=[GoodsStyleItemIn(style_id=a.id), GoodsStyleItemIn(style_id=b.id)]
            ),
            user_id=flow_users.admin.id,
        )
    updated = await service.update(
        goods.id,
        GoodsMainUpdate(
            goods_title="改名称不改合作组合",
            items=[GoodsStyleItemIn(style_id=a.id, single_goods_cost=Decimal("80"), sort_order=7)],
        ),
        user_id=flow_users.admin.id,
    )
    assert updated.is_suit is False
    assert [item.style_id for item in updated.items] == [a.id]
    assert updated.total_cost == Decimal("80")


async def test_single_and_suit_have_separate_costs_and_exact_warehouse_members(
    session, tenant_a, flow_users, product_factory, blogger_factory
):
    a = await product_factory.style(short_name="小花罩衫")
    b = await product_factory.style(short_name="搭配背心")
    sku_a = await product_factory.sku(a, cost_price=Decimal("30"))
    sku_b = await product_factory.sku(b, cost_price=Decimal("40"))
    blogger = await blogger_factory.blogger()
    single = await _goods(session, tenant_a, flow_users.admin, (a, "30"))
    service = PromotionService(session)
    first = await service.create_promotion(
        _payload(
            a,
            sku_a,
            blogger,
            goods_main_id=single.id,
            items=[GoodsItemIn(style_id=a.id, sku_id=sku_a.id)],
        ),
        flow_users.pr_manager,
        ship_status=ShipStatus.PENDING,
    )
    # 后建套装或改商品成本不回写已经审批生成的单品成本。
    suit = await _goods(session, tenant_a, flow_users.admin, (a, "30"), (b, "40"))
    second = await service.create_promotion(
        _payload(
            a,
            sku_a,
            blogger,
            goods_main_id=suit.id,
        ),
        flow_users.pr_manager,
        ship_status=ShipStatus.PENDING,
    )
    with pytest.raises(ValidationError):
        await service.ship_push(
            second.id,
            PromotionShipPushRequest(items=[GoodsItemIn(style_id=a.id, sku_id=sku_a.id)]),
            flow_users.pr_manager,
        )
    with pytest.raises(ValidationError):
        await service.ship_push(
            second.id,
            PromotionShipPushRequest(
                items=[GoodsItemIn(style_id=a.id, sku_id=sku_a.id), GoodsItemIn(style_id=b.id)]
            ),
            flow_users.pr_manager,
        )
    await GoodsService(session).update(
        single.id,
        GoodsMainUpdate(items=[GoodsStyleItemIn(style_id=a.id, single_goods_cost=Decimal("99"))]),
        user_id=flow_users.admin.id,
    )
    assert (await session.get(Promotion, first.id)).cost_snapshot == Decimal("30")
    assert (await session.get(Promotion, second.id)).cost_snapshot == Decimal("70")
    assert first.id != second.id
    assert first.quote_amount == second.quote_amount == Decimal("200")
    await service.ship_push(first.id, PromotionShipPushRequest(), flow_users.pr_manager)
    await service.ship_push(
        second.id,
        PromotionShipPushRequest(
            items=[
                GoodsItemIn(style_id=a.id, sku_id=sku_a.id),
                GoodsItemIn(style_id=b.id, sku_id=sku_b.id),
            ]
        ),
        flow_users.pr_manager,
    )
    page = await service.list_warehouse_shipments(
        bucket="待打单", keyword=None, page=1, page_size=20, user=flow_users.warehouse
    )
    rows = {row.id: row for row in page.items}
    assert [item.display_short_name for item in rows[first.id].items] == ["小花罩衫"]
    assert {item.display_short_name for item in rows[second.id].items} == {"小花罩衫", "搭配背心"}
    # 下拉需要成员简称，查询按简称也能同时找到单品和套装。
    found, _ = await GoodsService(session).list_goods(
        tenant_id=tenant_a.id, filters=GoodsListFilters(keyword="小花罩衫")
    )
    assert {row.id for row in found} == {single.id, suit.id}
    assert all(
        next(item for item in row.items if item.style_id == a.id).style_short_name == "小花罩衫"
        for row in found
    )


async def test_explicit_no_goods_and_legacy_fallback_never_infer_a_suit(
    session, tenant_a, flow_users, product_factory, blogger_factory
):
    a = await product_factory.style()
    b = await product_factory.style()
    sku = await product_factory.sku(a, cost_price=Decimal("30"))
    blogger = await blogger_factory.blogger()
    await _goods(session, tenant_a, flow_users.admin, (a, "80"), (b, "90"))
    service = PromotionService(session)
    legacy = await service.create_promotion(_payload(a, sku, blogger), flow_users.pr_manager)
    assert legacy.goods_main_id is None and legacy.cost_snapshot == Decimal("30")
    single = await _goods(session, tenant_a, flow_users.admin, (a, "40"))
    explicit = await service.create_promotion(
        _payload(a, sku, blogger, goods_main_id=None), flow_users.pr_manager
    )
    inferred = await service.create_promotion(_payload(a, sku, blogger), flow_users.pr_manager)
    assert explicit.goods_main_id is None and explicit.cost_snapshot == Decimal("30")
    assert inferred.goods_main_id == single.id and inferred.cost_snapshot == Decimal("40")
    assert {item.style_id for item in explicit.goods_members} == {a.id}


async def test_promotion_sales_snapshot_preserves_explicit_none_and_unrelated_edits(
    session, tenant_a, flow_users, product_factory, blogger_factory
):
    a = await product_factory.style()
    b = await product_factory.style()
    sku = await product_factory.sku(a)
    blogger = await blogger_factory.blogger()
    single = await _goods(session, tenant_a, flow_users.admin, (a, "30"))
    suit = await _goods(session, tenant_a, flow_users.admin, (a, "30"), (b, "40"))
    link = PlatformProduct(
        tenant_id=tenant_a.id,
        platform="千牛",
        platform_id=uuid4().hex,
        goods_main_id=single.id,
        style_id=a.id,
    )
    session.add(link)
    await session.flush()
    session.add(
        PlatformProductGoods(
            tenant_id=tenant_a.id, platform_product_id=link.id, goods_main_id=suit.id
        )
    )
    await session.flush()
    service = PromotionService(session)
    inferred = await service.create_promotion(
        _payload(
            a,
            sku,
            blogger,
            goods_main_id=suit.id,
        ),
        flow_users.pr_manager,
    )
    empty = await service.create_promotion(
        _payload(
            a,
            sku,
            blogger,
            goods_main_id=suit.id,
            sales_platform_product_id=None,
        ),
        flow_users.pr_manager,
    )
    assert (await session.get(Promotion, inferred.id)).sales_platform_product_id == link.id
    assert (await session.get(Promotion, empty.id)).sales_platform_product_id is None
    await service.update_promotion(
        empty.id, PromotionUpdate(remark="仅补备注"), flow_users.pr_manager
    )
    assert (await session.get(Promotion, empty.id)).sales_platform_product_id is None
    await service.update_promotion(
        empty.id, PromotionUpdate(sales_platform_product_id=link.id), flow_users.pr_manager
    )
    assert (await session.get(Promotion, empty.id)).sales_platform_product_id == link.id
    await service.update_promotion(
        empty.id, PromotionUpdate(goods_main_id=None), flow_users.pr_manager
    )
    assert (await session.get(Promotion, empty.id)).sales_platform_product_id is None
    assert await GoodsRepository(session).reference_counts(suit.id) == {
        "platform_links": 1,
        "promotions": 1,
        "negotiations": 0,
    }
    assert (
        len(
            (
                await session.scalars(select(PlatformProduct).where(PlatformProduct.id == link.id))
            ).all()
        )
        == 1
    )
