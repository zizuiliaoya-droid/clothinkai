# ruff: noqa: S608 -- expressions are internal SQL fragments; values remain bound parameters.
"""商品成员有效成本：NULL 自动引用 SKU，非 NULL 保留显式覆盖。"""


def effective_member_cost_sql(member: str = "gi", selected_sku: str | None = None) -> str:
    """只接收内部 SQL 表达式；选定规格缺成本时不能回落其他规格。"""
    reference = f"""(SELECT MAX(cost_sku.cost_price) FROM sku cost_sku
        WHERE cost_sku.tenant_id={member}.tenant_id AND cost_sku.style_id={member}.style_id
          AND cost_sku.is_active AND NOT cost_sku.is_deleted
          AND ({member}.allowed_sku_ids = '[]'::jsonb OR {member}.allowed_sku_ids ? cost_sku.id::text))"""
    if selected_sku is not None:
        reference = f"""CASE WHEN ({selected_sku}) IS NULL THEN {reference}
            ELSE (SELECT cost_sku.cost_price FROM sku cost_sku
              WHERE cost_sku.id=({selected_sku}) AND cost_sku.tenant_id={member}.tenant_id
                AND cost_sku.style_id={member}.style_id
                AND cost_sku.is_active AND NOT cost_sku.is_deleted) END"""
    return f"COALESCE({member}.single_goods_cost, {reference})"
