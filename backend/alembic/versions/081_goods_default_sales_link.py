"""Configure the default sales target for future cooperation only."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "081_goods_default_sales_link"
down_revision = "080_blogger_profile_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "goods_main",
        sa.Column(
            "default_sales_platform_product_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
    )
    op.create_foreign_key(
        "fk_goods_default_sales_link",
        "goods_main",
        "platform_product",
        ["default_sales_platform_product_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_goods_default_sales_link", "goods_main", type_="foreignkey")
    op.drop_column("goods_main", "default_sales_platform_product_id")
