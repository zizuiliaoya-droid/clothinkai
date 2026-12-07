"""图片实时派生：旧谈款后补图、列表/详情、套装成员及租户隔离（PG CI）。"""

from uuid import uuid4

import pytest

from app.core.attachment import attachment_service
from app.core.tenancy import tenant_id_ctx
from app.modules.negotiation.enums import NegotiationStatus
from app.modules.negotiation.repository import NegotiationRepository
from app.modules.negotiation.schemas import NegotiationListFilters
from app.modules.negotiation.service import NegotiationService
from app.modules.product.goods_service import GoodsService
from app.modules.promotion.repository import PromotionItemRepository
from tests.integration.test_goods_images import _goods
from tests.integration.test_return_freight_payment_rls import _as_app

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
EXT = "https://img.example.invalid/coat.jpg"


@pytest.fixture(autouse=True)
def tenant_context(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


async def test_later_external_image_appears_in_existing_list_and_detail_all_stages(
    session,
    tenant_a,
    flow_users,
    product_factory,
    blogger_factory,
    negotiation_factory,
    promotion_factory,
):
    style = await product_factory.style()
    sku = await product_factory.sku(style)
    blogger = await blogger_factory.blogger()
    goods = await _goods(session, tenant_a, f"IMG{uuid4().hex[:8]}", [style])
    service = NegotiationService(session)
    rows = []
    for status in NegotiationStatus:
        kw = {}
        if status == NegotiationStatus.APPROVED:
            promotion = await promotion_factory.promotion(
                style=style,
                blogger=blogger,
                pr=flow_users.pr,
                internal_code=f"IMG{uuid4().hex[:12]}",
            )
            kw["promotion_id"] = promotion.id
        row = await negotiation_factory.negotiation(
            style=style,
            blogger=blogger,
            pr=flow_users.pr,
            goods_main_id=goods.id,
            status=status.value,
            items=[(style, sku)],
            **kw,
        )
        rows.append(row)
    before = {
        row.id: (await service.get(row.id, flow_users.pr)).model_dump(mode="json") for row in rows
    }
    assert all(item["items"][0]["style_main_image_url"] is None for item in before.values())

    # 同一张老单，不重新创建；商品资料后补一张只有 URL 的主图。
    style.external_image_url = EXT
    await session.flush()
    assert style.main_image_key is None
    assert (await GoodsService(session).get(goods.id)).images[0].url == EXT
    page = await service.list_negotiations(
        user=flow_users.pr,
        filters=NegotiationListFilters(style_id=style.id),
        page_size=50,
    )
    assert {r.id for r in page.items} == set(before)
    for row in page.items:
        assert row.items[0].style_main_image_url == EXT
        detail = (await service.get(row.id, flow_users.pr)).model_dump(mode="json")
        expected_items = before[row.id]["items"]
        expected_items[0]["style_main_image_url"] = EXT
        assert detail["items"] == expected_items
        for field in (
            "style_id",
            "goods_main_id",
            "quote_amount",
            "account_snapshot",
            "status",
            "promotion_id",
        ):
            assert detail[field] == before[row.id][field]


async def test_suit_reads_each_saved_member_image_in_order(
    session,
    tenant_a,
    flow_users,
    product_factory,
    blogger_factory,
    negotiation_factory,
    monkeypatch,
):
    class FakeSigner:
        def generate_presigned_url(self, _op, **kw):
            return f"https://fake-r2.invalid/{kw['Params']['Key']}"

    monkeypatch.setattr(attachment_service, "_client", FakeSigner())
    external = await product_factory.style()
    external.external_image_url = EXT
    upload = await product_factory.style(main_image_key="uploaded/skirt.jpg")
    bare = await product_factory.style()
    styles = [external, upload, bare]
    skus = [await product_factory.sku(style) for style in styles]
    goods = await _goods(session, tenant_a, f"SUIT{uuid4().hex[:8]}", styles)
    row = await negotiation_factory.negotiation(
        style=external,
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        goods_main_id=goods.id,
        items=list(zip(styles, skus, strict=True)),
    )
    service = NegotiationService(session)
    expected = [
        (external.id, EXT),
        (upload.id, "https://fake-r2.invalid/uploaded/skirt.jpg"),
        (bare.id, None),
    ]
    detail = await service.get(row.id, flow_users.pr)
    members = await service.goods_members(style_id=external.id, goods_main_id=goods.id)
    assert [(i.style_id, i.style_main_image_url) for i in detail.items] == expected
    assert [(i.style_id, i.style_main_image_url) for i in members.members] == expected


@pytest.mark.rls
async def test_image_queries_do_not_reveal_other_tenant(
    session,
    tenant_a,
    tenant_b,
    product_factory,
    blogger_factory,
    negotiation_factory,
    factory,
):
    own = await product_factory.style()
    own.external_image_url = EXT
    own_pr = await factory.user(tenant_a)
    own_row = await negotiation_factory.negotiation(
        style=own,
        blogger=await blogger_factory.blogger(),
        pr=own_pr,
        items=[(own, None)],
    )
    token = tenant_id_ctx.set(tenant_b.id)
    try:
        other = await product_factory.style(tenant=tenant_b)
        other.external_image_url = "https://img.example.invalid/other-tenant.jpg"
        other_pr = await factory.user(tenant_b)
        other_row = await negotiation_factory.negotiation(
            style=other,
            blogger=await blogger_factory.blogger(tenant=tenant_b),
            pr=other_pr,
            tenant=tenant_b,
            items=[(other, None)],
        )
        await session.flush()
    finally:
        tenant_id_ctx.reset(token)
    await _as_app(session, tenant_a.id)
    items = await NegotiationRepository(session).list_items([own_row.id, other_row.id])
    assert set(items) == {own_row.id}
    assert items[own_row.id][0].style_external_image_url == EXT
    names = await PromotionItemRepository(session).style_names([own.id, other.id])
    assert set(names) == {own.id}
    assert names[own.id][3] == EXT
