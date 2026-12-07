from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from app.modules.product.goods_api import _cooperation_option
from app.modules.product.goods_schemas import GoodsMainResponse, GoodsStyleItemResponse


def test_cooperation_picker_masks_effective_cost_too():
    now = datetime.now(UTC)
    item = GoodsStyleItemResponse(
        id=uuid4(),
        style_id=uuid4(),
        single_goods_cost=Decimal("50"),
        effective_cost=Decimal("50"),
        cost_source="manual",
    )
    row = GoodsMainResponse(
        id=uuid4(),
        goods_code="SYNTHETIC",
        goods_title="测试",
        is_suit=False,
        is_active=True,
        created_at=now,
        updated_at=now,
        items=[item],
        total_cost=Decimal("50"),
    )
    projected = _cooperation_option(row)
    assert projected.total_cost is None
    assert projected.items[0].single_goods_cost is None
    assert projected.items[0].effective_cost is None
    assert row.items[0].effective_cost == Decimal("50")
