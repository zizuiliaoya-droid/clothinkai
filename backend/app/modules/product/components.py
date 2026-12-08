"""A garment is a style plus an explicit component, never a guess from SKU colour."""

from typing import TypeAlias
from uuid import UUID

ItemRow: TypeAlias = tuple[UUID, UUID | None] | tuple[UUID, UUID | None, str]  # noqa: UP040 -- supported by the pinned mypy release
SelectedItemRow: TypeAlias = tuple[UUID, UUID] | tuple[UUID, UUID, str]  # noqa: UP040 -- supported by the pinned mypy release


def component_of(row: ItemRow) -> str:
    return row[2] if len(row) == 3 else ""


def selection_row(style_id: UUID, sku_id: UUID | None, component_key: str = "") -> ItemRow:
    return (style_id, sku_id, component_key) if component_key else (style_id, sku_id)
