"""Optional creator homepage and confirmed retrospective publication links."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "080_blogger_profile_links"
down_revision = "079_shared_sales_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("blogger", sa.Column("douyin_creator_url", sa.String(1024), nullable=True))
    # NULL means a legacy retrospective; [] means no link at confirmation time.
    op.add_column(
        "blogger_retrospective",
        sa.Column("publish_links_snapshot", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("blogger_retrospective", "publish_links_snapshot")
    op.drop_column("blogger", "douyin_creator_url")
