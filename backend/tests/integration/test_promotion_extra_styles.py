"""待发货补充本单款式：原审批成员保留，实际发货明细与成本一致，不改公共商品或报价。"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.product.goods_models import GoodsStyleItem
from app.modules.promotion.models import PromotionAmountLog
from app.modules.promotion.schemas import (
    GoodsItemIn,
    PromotionListFilters,
    PromotionShipPushRequest,
)
from app.modules.promotion.service import PromotionService
from tests.integration import test_promotion_shipping as _shipping

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
suit = _shipping.suit


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


def _items(suit):
    return [
        GoodsItemIn(style_id=style.id, sku_id=sku.id)
        for style, sku in (
            (suit.top, suit.top_sku),
            (suit.pants, suit.pants_sku),
            (suit.other, suit.other_sku),
        )
    ]


@pytest.mark.parametrize("mode, expected_cost", [("送拍", "60"), ("置换", "60"), ("寄拍", "0")])
async def test_append_preserves_approved_deal_and_ships_all_styles(
    session, tenant_a, flow_users, blogger_factory, promotion_factory, suit, mode, expected_cost
):
    extra_goods = await _shipping._goods(session, tenant_a, suit.other, is_suit=False)
    for goods_id, style_id, cost in (
        (suit.goods.id, suit.top.id, "100"),
        (suit.goods.id, suit.pants.id, "200"),
        (extra_goods.id, suit.other.id, "30"),
    ):
        row = (
            await session.scalars(
                select(GoodsStyleItem).where(
                    GoodsStyleItem.goods_main_id == goods_id, GoodsStyleItem.style_id == style_id
                )
            )
        ).one()
        row.single_goods_cost = Decimal(cost)
    suit.other_sku.cost_price = Decimal("99")
    p = await promotion_factory.promotion(
        style=suit.top,
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        goods_main_id=suit.goods.id,
        ship_status="待发货",
        cooperation_mode=mode,
        quote_amount=Decimal("0" if mode == "置换" else "300"),
        cost_snapshot=Decimal("0" if mode == "寄拍" else "30"),
        receiver_name="测试收件人",
        receiver_phone="13812345678",
        receiver_address="测试地址",
    )
    quote, platform, goods_id = p.quote_amount, p.platform, p.goods_main_id
    service = PromotionService(session)
    response = await service.replace_items(p.id, _items(suit), flow_users.pr)
    await session.refresh(p)
    assert (p.quote_amount, p.platform, p.goods_main_id) == (quote, platform, goods_id)
    assert p.cost_snapshot == Decimal(expected_cost)
    # 原成本快照30不会按后来主数据100+200重估；只追加新款30。
    suit.other_sku.cost_price = Decimal("199")
    await service.replace_items(p.id, _items(suit), flow_users.pr)
    await session.refresh(p)
    assert p.cost_snapshot == Decimal(expected_cost)
    assert {x.style_id for x in response.items} == {suit.top.id, suit.pants.id, suit.other.id}
    assert {x.style_id for x in response.goods_members} == {
        suit.top.id,
        suit.pants.id,
        suit.other.id,
    }
    assert set(
        await service._items_repo.members_of(goods_main_id=goods_id, style_id=suit.top.id)
    ) == {suit.top.id, suit.pants.id}
    page = await service.list_promotions(
        filters=PromotionListFilters(), page=1, page_size=20, user=flow_users.pr
    )
    assert {
        x.style_id for x in next(row for row in page.items if row.id == p.id).goods_members
    } == {suit.top.id, suit.pants.id, suit.other.id}
    assert (await service._promotion_doc(p)).items_complete
    await service.ship_push(
        p.id, PromotionShipPushRequest(items=_items(suit)), flow_users.pr_manager
    )
    warehouse = await service.list_warehouse_shipments(
        bucket="待打单", keyword=None, page=1, page_size=20, user=flow_users.warehouse
    )
    assert len(next(row for row in warehouse.items if row.id == p.id).items) == 3
    logs = (
        await session.scalars(
            select(PromotionAmountLog).where(PromotionAmountLog.promotion_id == p.id)
        )
    ).all()
    assert [log.field_name for log in logs] == ([] if mode == "寄拍" else ["cost_snapshot"])


async def test_append_cannot_drop_original_or_previously_added_members_or_leave_sku_blank(
    session, flow_users, blogger_factory, promotion_factory, suit
):
    p = await promotion_factory.promotion(
        style=suit.top,
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        goods_main_id=suit.goods.id,
        ship_status="待发货",
        cooperation_mode="送拍",
    )
    service = PromotionService(session)
    with pytest.raises(ValidationError):
        await service.replace_items(p.id, [_items(suit)[0], _items(suit)[2]], flow_users.pr)
    with pytest.raises(ValidationError):
        await service.replace_items(
            p.id, [*_items(suit)[:2], GoodsItemIn(style_id=suit.other.id)], flow_users.pr
        )
    await service.replace_items(p.id, _items(suit), flow_users.pr)
    with pytest.raises(ValidationError):
        await service.replace_items(p.id, _items(suit)[:2], flow_users.pr)
    with pytest.raises(ValidationError):
        await service.ship_push(
            p.id, PromotionShipPushRequest(items=_items(suit)[:2]), flow_users.pr_manager
        )
    assert p.ship_status == "待发货"


async def test_even_admin_cannot_append_after_push(
    session, flow_users, blogger_factory, promotion_factory, suit
):
    p = await promotion_factory.promotion(
        style=suit.top,
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        goods_main_id=suit.goods.id,
        ship_status="待打单",
        ship_pushed_at=datetime.now(UTC),
        cooperation_mode="送拍",
        items=[(suit.top, suit.top_sku), (suit.pants, suit.pants_sku)],
    )
    with pytest.raises(ValidationError):
        await PromotionService(session).replace_items(p.id, _items(suit), flow_users.admin)
