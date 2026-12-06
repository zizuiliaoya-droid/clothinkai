"""Preserve JST SKU text and row correction evidence."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "082_jst_import"
down_revision = "081_goods_default_sales_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("other_attribute_1", "other_attribute_2", "other_attribute_3", "supplier_name"):
        op.add_column("sku", sa.Column(name, sa.Text(), nullable=True))
    op.add_column("style", sa.Column("previous_image_key", sa.String(512), nullable=True))
    op.add_column("style", sa.Column("previous_image_url", sa.String(1024), nullable=True))
    op.add_column(
        "import_job",
        sa.Column(
            "corrections", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )


def downgrade() -> None:
    op.drop_column("import_job", "corrections")
    op.drop_column("style", "previous_image_url")
    op.drop_column("style", "previous_image_key")
    for name in ("other_attribute_1", "other_attribute_2", "other_attribute_3", "supplier_name"):
        op.drop_column("sku", name)
