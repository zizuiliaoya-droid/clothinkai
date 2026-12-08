"""Validate explicitly configured garment slots without guessing from colour labels."""

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from app.core.exceptions import ValidationError
from app.modules.product.components import ItemRow, selection_row
from app.modules.product.goods_models import GoodsStyleItem
from app.modules.product.models import Sku
from app.modules.promotion.exceptions import InvalidSkuReferenceError


class Selection(Protocol):
    style_id: UUID
    sku_id: UUID | None
    component_key: str


def validate_components(
    components: Sequence[GoodsStyleItem],
    items: Sequence[Selection],
    skus: Mapping[UUID, Sku],
    *,
    require_sku: bool,
    extra_styles: Sequence[UUID] = (),
    allow_extra: bool = False,
) -> list[ItemRow]:
    required: dict[tuple[UUID, str], GoodsStyleItem | None] = {
        (c.style_id, c.component_key): c for c in components
    }
    required.update(
        {(s, ""): None for s in extra_styles if s not in {c.style_id for c in components}}
    )
    given = [(i.style_id, i.component_key) for i in items]
    if len(set(given)) != len(given):
        raise ValidationError("每件衣服只能选择一行颜色尺码")
    if set(required) - set(given) or (set(given) - set(required) and not allow_extra):
        raise ValidationError("颜色尺码要与套装部件一一对应，不能遗漏或增加部件")
    result: list[ItemRow] = []
    for item in items:
        key = (item.style_id, item.component_key)
        if key not in required and item.component_key:
            raise ValidationError("追加款式不能伪造套装部件")
        component = required.get(key)
        if item.sku_id is None:
            if require_sku:
                raise ValidationError("每件衣服都要选颜色尺码")
        else:
            sku = skus.get(item.sku_id)
            if sku is None or sku.is_deleted or not sku.is_active or sku.style_id != item.style_id:
                raise InvalidSkuReferenceError("规格不存在、已删除、已停用或不属于本款")
            if (
                component is not None
                and component.allowed_sku_ids
                and str(item.sku_id) not in component.allowed_sku_ids
            ):
                raise InvalidSkuReferenceError(f"所选规格不属于部件“{component.component_key}”")
        result.append(selection_row(item.style_id, item.sku_id, item.component_key))
    return result
