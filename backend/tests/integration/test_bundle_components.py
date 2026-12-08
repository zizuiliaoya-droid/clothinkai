"""Same upstream style, two explicit garments: selection, costs, persistence and RLS."""

from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.negotiation.repository import NegotiationRepository
from app.modules.negotiation.schemas import NegotiationCreate
from app.modules.negotiation.service import NegotiationService, _finalize_items
from app.modules.product.goods_models import GoodsMain
from app.modules.product.goods_schemas import GoodsMainCreate, GoodsMainUpdate, GoodsStyleItemIn
from app.modules.product.goods_service import GoodsService
from app.modules.promotion.enums import CooperationMode
from app.modules.promotion.exceptions import InvalidSkuReferenceError
from app.modules.promotion.models import PromotionItem
from app.modules.promotion.repository import PromotionRepository
from app.modules.promotion.schemas import GoodsItemIn, PromotionCreate
from app.modules.promotion.service import PromotionService

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def tenant_context(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


@pytest.fixture
async def bundle(session, tenant_a, flow_users, product_factory):
    style = await product_factory.style(style_name="粉色两件套")
    top = await product_factory.sku(style, color="粉色上衣", size="M", cost_price=Decimal("80"))
    skirt = await product_factory.sku(style, color="粉色半裙", size="L", cost_price=Decimal("35"))
    service = GoodsService(session)
    single = await service.create(
        GoodsMainCreate(goods_title="原单件", items=[GoodsStyleItemIn(style_id=style.id)]),
        tenant_id=tenant_a.id,
        user_id=flow_users.admin.id,
    )
    parts = [
        GoodsStyleItemIn(style_id=style.id, component_key="上衣", allowed_sku_ids=[top.id]),
        GoodsStyleItemIn(style_id=style.id, component_key="半裙", allowed_sku_ids=[skirt.id]),
    ]
    goods = await service.create(
        GoodsMainCreate(goods_title="上下装套装", items=parts),
        tenant_id=tenant_a.id,
        user_id=flow_users.admin.id,
    )
    return style, top, skirt, goods, single


async def test_explicit_components_preserve_single_and_reference_cost(bundle, session):
    style, top, skirt, goods, single = bundle
    assert goods.is_suit and not single.is_suit
    assert [i.style_id for i in goods.items] == [style.id, style.id]
    assert [i.component_key for i in goods.items] == ["上衣", "半裙"]
    assert [i.effective_cost for i in goods.items] == [Decimal("80"), Decimal("35")]
    assert goods.total_cost == Decimal("115")
    assert (await session.get(GoodsMain, single.id)).is_suit is False
    cost = await PromotionRepository(session).sum_goods_sample_cost(
        goods.id, [(style.id, top.id, "上衣"), (style.id, skirt.id, "半裙")]
    )
    assert cost == Decimal("115")  # No MAX(style) twice and no deduplication by style.


async def test_component_ranges_reject_overlap_and_foreign_sku(
    bundle, session, tenant_a, tenant_b, flow_users, product_factory
):
    style, top, skirt, _, _ = bundle
    service = GoodsService(session)
    with pytest.raises(ValidationError, match="不能重叠"):
        await service.create(
            GoodsMainCreate(
                goods_title="错误套装",
                items=[
                    GoodsStyleItemIn(
                        style_id=style.id, component_key="上衣", allowed_sku_ids=[top.id]
                    ),
                    GoodsStyleItemIn(
                        style_id=style.id, component_key="半裙", allowed_sku_ids=[top.id]
                    ),
                ],
            ),
            tenant_id=tenant_a.id,
            user_id=flow_users.admin.id,
        )
    other = await product_factory.style(tenant=tenant_b)
    foreign = await product_factory.sku(other, tenant=tenant_b)
    with pytest.raises(ValidationError):
        await service.create(
            GoodsMainCreate(
                goods_title="错误跨租户",
                items=[
                    GoodsStyleItemIn(
                        style_id=style.id, component_key="上衣", allowed_sku_ids=[foreign.id]
                    )
                ],
            ),
            tenant_id=tenant_a.id,
            user_id=flow_users.admin.id,
        )


async def test_negotiation_and_promotion_keep_two_skus_one_fee(
    bundle, session, tenant_a, flow_users, blogger_factory
):
    style, top, skirt, goods, _ = bundle
    blogger = await blogger_factory.blogger()
    ns = NegotiationService(session)
    negotiation = await ns.create(
        NegotiationCreate(
            blogger_id=blogger.id,
            style_id=style.id,
            goods_main_id=goods.id,
            cooperation_mode="送拍",
            quote_amount=Decimal("200"),
        ),
        flow_users.pr_manager,
    )
    assert len(negotiation.items) == 2 and all(i.sku_id is None for i in negotiation.items)
    choice = [
        GoodsItemIn(style_id=style.id, sku_id=top.id, component_key="上衣"),
        GoodsItemIn(style_id=style.id, sku_id=skirt.id, component_key="半裙"),
    ]
    rows = await ns._item_rows(goods_main_id=goods.id, style_id=style.id, items=choice)
    await NegotiationRepository(session).replace_items(
        tenant_id=tenant_a.id, negotiation_id=negotiation.id, rows=rows
    )
    views = (await NegotiationRepository(session).list_items([negotiation.id]))[negotiation.id]
    finalized = _finalize_items(views, [style.id, style.id])
    assert finalized and [i.component_key for i in finalized] == ["上衣", "半裙"]
    promotion = await PromotionService(session).create_promotion(
        PromotionCreate(
            style_id=style.id,
            goods_main_id=goods.id,
            blogger_id=blogger.id,
            cooperation_mode=CooperationMode.GIFT,
            platform="抖音",
            quote_amount=Decimal("200"),
            items=finalized,
        ),
        flow_users.admin,
    )
    assert promotion.quote_amount == Decimal("200") and promotion.cost_snapshot == Decimal("115")
    assert [(i.component_key, i.color, i.size) for i in promotion.items] == [
        ("上衣", "粉色上衣", "M"),
        ("半裙", "粉色半裙", "L"),
    ]
    assert (
        len(
            (
                await session.scalars(
                    select(PromotionItem).where(PromotionItem.promotion_id == promotion.id)
                )
            ).all()
        )
        == 2
    )
    assert [i.component_key for i in promotion.goods_members] == ["上衣", "半裙"]
    with pytest.raises(ValidationError, match="不能更换成员"):
        await GoodsService(session).update(
            goods.id,
            GoodsMainUpdate(items=[GoodsStyleItemIn(style_id=style.id)]),
            user_id=flow_users.admin.id,
        )


async def test_missing_and_wrong_component_are_rejected(bundle, session, tenant_a, flow_users):
    style, top, skirt, goods, _ = bundle
    service = PromotionService(session)
    one = GoodsItemIn(style_id=style.id, sku_id=top.id, component_key="上衣")
    with pytest.raises(ValidationError, match="一一对应"):
        await service._validate_goods_items(goods_main_id=goods.id, style_id=style.id, items=[one])
    with pytest.raises(InvalidSkuReferenceError, match="不属于部件"):
        await service._validate_goods_items(
            goods_main_id=goods.id,
            style_id=style.id,
            items=[one, GoodsItemIn(style_id=style.id, sku_id=top.id, component_key="半裙")],
        )


@pytest.mark.rls
async def test_component_rows_are_hidden_from_other_tenant_with_real_rls(
    bundle, session, tenant_a, tenant_b
):
    _, _, _, goods, _ = bundle
    # Runs in the PG18 job bootstrapped with the real migration-owner grants.
    # Roll back the savepoint to restore SET LOCAL even if a database assertion fails.
    role_scope = await session.begin_nested()
    try:
        await session.execute(text("SET LOCAL ROLE clothing_app"))
        await session.execute(text("SELECT set_config('app.bypass_rls', 'off', true)"))
        assert (await session.execute(text("SELECT current_user"))).scalar_one() == "clothing_app"
        assert tuple(
            (
                await session.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")
                )
            ).one()
        ) == (False, False)
        query = text("SELECT count(*) FROM goods_style_item WHERE goods_main_id=CAST(:gid AS uuid)")
        for tenant_id, expected_count in ((tenant_a.id, 2), (tenant_b.id, 0)):
            await session.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)}
            )
            assert (await session.execute(query, {"gid": goods.id})).scalar_one() == expected_count
    finally:
        await role_scope.rollback()


async def test_disabled_component_sku_rejected(bundle, session):
    style, top, skirt, goods, _ = bundle
    top.is_active = False
    await session.flush()
    with pytest.raises(InvalidSkuReferenceError, match="已停用"):
        await PromotionService(session)._validate_goods_items(
            goods_main_id=goods.id,
            style_id=style.id,
            items=[
                GoodsItemIn(style_id=style.id, sku_id=top.id, component_key="上衣"),
                GoodsItemIn(style_id=style.id, sku_id=skirt.id, component_key="半裙"),
            ],
        )


async def test_migration_refuses_dropping_a_single_named_component(
    session, product_factory, tenant_a, flow_users
):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    style = await product_factory.style()
    sku = await product_factory.sku(style)
    await GoodsService(session).create(
        GoodsMainCreate(
            goods_title="单件有规格范围",
            items=[
                GoodsStyleItemIn(style_id=style.id, component_key="上衣", allowed_sku_ids=[sku.id])
            ],
        ),
        tenant_id=tenant_a.id,
        user_id=flow_users.admin.id,
    )
    spec = importlib.util.spec_from_file_location(
        "migration084",
        Path(__file__).resolve().parents[2] / "alembic/versions/084_bundle_components.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def downgrade(sync_session):
        with Operations.context(MigrationContext.configure(sync_session.connection())):
            module.downgrade()

    with pytest.raises(RuntimeError, match="部件数据已产生"):
        await session.run_sync(downgrade)
