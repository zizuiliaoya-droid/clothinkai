"""Explicit garment components for bundles sharing the same style code."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "084_bundle_components"
down_revision = "083_cooperation_conditions"
branch_labels = None
depends_on = None

_TABLES = (
    ("goods_style_item", "goods_main_id", "uq_goods_style_item"),
    ("negotiation_item", "negotiation_id", "uq_negotiation_item_style"),
    ("promotion_item", "promotion_id", "uq_promotion_item_style"),
)


def upgrade() -> None:
    for table, parent, index in _TABLES:
        op.add_column(
            table, sa.Column("component_key", sa.String(64), nullable=False, server_default="")
        )
        op.drop_index(index, table_name=table)
        op.create_index(
            index, table, ["tenant_id", parent, "style_id", "component_key"], unique=True
        )
    op.add_column(
        "goods_style_item",
        sa.Column(
            "allowed_sku_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )


def downgrade() -> None:
    # A downgrade must not discard even one named component or SKU range.
    if op.get_bind().scalar(
        sa.text("""SELECT
        EXISTS(SELECT 1 FROM goods_style_item WHERE component_key<>'' OR allowed_sku_ids<>'[]'::jsonb)
        OR EXISTS(SELECT 1 FROM negotiation_item WHERE component_key<>'')
        OR EXISTS(SELECT 1 FROM promotion_item WHERE component_key<>'')""")
    ):
        raise RuntimeError("套装部件数据已产生，不能降级删除；请保留字段并单独制定回退方案")
    # Older code cannot represent two garments of one style. Never silently discard one.
    for table, parent, _ in _TABLES:
        op.execute(f"""DO $$ BEGIN IF EXISTS (  -- static migration table names
            SELECT 1 FROM {table} GROUP BY tenant_id, {parent}, style_id HAVING count(*) > 1
        ) THEN RAISE EXCEPTION 'Cannot downgrade bundle components with same-style garments'; END IF; END $$""")  # noqa: S608 -- identifiers come only from _TABLES
    op.drop_column("goods_style_item", "allowed_sku_ids")
    for table, parent, index in reversed(_TABLES):
        op.drop_index(index, table_name=table)
        op.create_index(index, table, ["tenant_id", parent, "style_id"], unique=True)
        op.drop_column(table, "component_key")
