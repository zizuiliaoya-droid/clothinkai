"""历史合作导入来源、结算事实与租户内唯一键。"""

from sqlalchemy import Column, text
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "086_history_cooperation"
down_revision = "085_jst_warehouse"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("promotion", Column("history_import", JSONB(none_as_null=True), nullable=True))
    op.execute("""CREATE UNIQUE INDEX uq_promotion_history_source ON promotion
                  (tenant_id, (history_import ->> 'source_id')) WHERE history_import IS NOT NULL""")


def downgrade():
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT FROM promotion WHERE history_import IS NOT NULL)")):
        raise RuntimeError("已有历史合作接入记录，不可丢弃来源与实付信息")
    op.drop_index("uq_promotion_history_source", table_name="promotion")
    op.drop_column("promotion", "history_import")
