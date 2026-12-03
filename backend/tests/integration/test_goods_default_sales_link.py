"""默认销售归集只作用于新选择，不改变共享平台记录或历史合作。"""

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.product.goods_service import GoodsNotFoundError, GoodsService
from app.modules.product.platform_product_models import PlatformProduct
from app.modules.product.platform_product_schemas import PlatformProductCreate
from app.modules.product.platform_product_service import PlatformProductService
from app.modules.product.sales_links import resolve_sales_link
from tests.integration.test_settlement_routing import _call
from tests.integration.test_shared_sales_links import setup_links

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


async def test_default_resolves_ambiguous_goods_without_rewriting_history(
    session, tenant_a, product_factory, factory, admin_role, promotion_factory, blogger_factory
):
    style, _, single, suit, user, shared = await setup_links(
        session, tenant_a, product_factory, factory, admin_role
    )
    other = await PlatformProductService(session).create(
        PlatformProductCreate(
            platform="千牛",
            platform_id="DEFAULT-LIVE",
            style_id=style.id,
            goods_main_id=suit.id,
            channel="直播",
        ),
        user.id,
    )
    history = await promotion_factory.promotion(
        style=style,
        blogger=await blogger_factory.blogger(),
        goods_main_id=suit.id,
        sales_platform_product_id=shared.id,
    )
    with pytest.raises(ValidationError, match="商品管理配置默认"):
        await resolve_sales_link(session, goods_main_id=suit.id)
    service = GoodsService(session)
    await service.set_default_sales_link(suit.id, other.id, tenant_id=tenant_a.id, user_id=user.id)
    assert await resolve_sales_link(session, goods_main_id=suit.id) == other.id
    assert (
        await resolve_sales_link(
            session, goods_main_id=suit.id, selected_id=shared.id, explicit=True
        )
        == shared.id
    )
    assert await resolve_sales_link(session, goods_main_id=suit.id, explicit=True) is None
    await session.refresh(history)
    assert history.sales_platform_product_id == shared.id
    assert await resolve_sales_link(session, goods_main_id=single.id) == shared.id
    stored_shared = await session.get(PlatformProduct, shared.id)
    assert stored_shared.goods_main_id == single.id  # 配置不改 canonical 销售归属。
    await service.set_default_sales_link(suit.id, shared.id, tenant_id=tenant_a.id, user_id=user.id)
    assert await resolve_sales_link(session, goods_main_id=suit.id) == shared.id
    await service.set_default_sales_link(suit.id, None, tenant_id=tenant_a.id, user_id=user.id)
    with pytest.raises(ValidationError, match="默认"):
        await resolve_sales_link(session, goods_main_id=suit.id)


async def test_default_endpoint_permissions_and_explicit_tenant_boundary(
    session, tenant_a, tenant_b, flow_users, product_factory, factory, admin_role
):
    _, _, single, suit, admin, shared = await setup_links(
        session, tenant_a, product_factory, factory, admin_role
    )
    path = f"/api/goods/{suit.id}/default-sales-link"
    denied = await _call(
        session, flow_users.pr, "PUT", path, {"platform_product_id": str(shared.id)}
    )
    assert denied.status_code == 403
    saved = await _call(session, admin, "PUT", path, {"platform_product_id": str(shared.id)})
    assert saved.status_code == 204, saved.text
    links = await _call(session, flow_users.pr, "GET", f"/api/goods/{suit.id}/sales-links")
    assert links.status_code == 200 and links.json()[0]["is_default"] is True
    # 同一销售ID可同时作为单品和套装的默认；不复制平台ID记录。
    saved_single = await _call(
        session,
        admin,
        "PUT",
        f"/api/goods/{single.id}/default-sales-link",
        {"platform_product_id": str(shared.id)},
    )
    assert saved_single.status_code == 204
    assert len((await session.scalars(select(PlatformProduct))).all()) == 1
    with pytest.raises(GoodsNotFoundError):
        await GoodsService(session).set_default_sales_link(
            suit.id, shared.id, tenant_id=tenant_b.id, user_id=admin.id
        )


async def test_invalid_inactive_or_unrelated_link_cannot_be_default(
    session, tenant_a, tenant_b, product_factory, factory, admin_role
):
    style, _, single, suit, user, shared = await setup_links(
        session, tenant_a, product_factory, factory, admin_role
    )
    other = await PlatformProductService(session).create(
        PlatformProductCreate(
            platform="千牛", platform_id="UNRELATED", style_id=style.id, goods_main_id=suit.id
        ),
        user.id,
    )
    service = GoodsService(session)
    with pytest.raises(ValidationError, match="已关联且启用"):
        await service.set_default_sales_link(
            single.id, other.id, tenant_id=tenant_a.id, user_id=user.id
        )
    stored = await session.get(PlatformProduct, shared.id)
    stored.is_active = False
    await session.flush()
    with pytest.raises(ValidationError, match="已关联且启用"):
        await service.set_default_sales_link(
            suit.id, shared.id, tenant_id=tenant_a.id, user_id=user.id
        )
    foreign_style = await product_factory.style(tenant=tenant_b)
    foreign = PlatformProduct(
        tenant_id=tenant_b.id,
        platform="千牛",
        platform_id="FOREIGN",
        channel="普通",
        style_id=foreign_style.id,
    )
    token = tenant_id_ctx.set(tenant_b.id)
    try:
        session.add(foreign)
        await session.flush()
    finally:
        tenant_id_ctx.reset(token)
    with pytest.raises(ValidationError, match="已关联且启用"):
        await service.set_default_sales_link(
            suit.id, foreign.id, tenant_id=tenant_a.id, user_id=user.id
        )
