"""保存原审批快照、主动复投说明及待确认合作方案。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "083_cooperation_conditions"
down_revision = "081_goods_default_sales_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("negotiation", "promotion"):
        op.add_column(table, sa.Column("repeat_reason", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("approved_conditions", JSONB(), nullable=True))
        op.add_column(table, sa.Column("pending_conditions", JSONB(), nullable=True))
        op.add_column(
            table, sa.Column("conditions_changed_at", sa.DateTime(timezone=True), nullable=True)
        )
    op.execute("""UPDATE negotiation SET approved_conditions = jsonb_build_object(
        'cooperation_mode', cooperation_mode, 'quote_amount', quote_amount::text)
        WHERE status IN ('待补收货地址', '已定稿')""")
    op.execute("""UPDATE promotion p SET approved_conditions = coalesce(n.approved_conditions,
        jsonb_build_object('cooperation_mode', p.cooperation_mode, 'quote_amount', p.quote_amount::text))
        FROM negotiation n WHERE n.promotion_id = p.id AND n.tenant_id = p.tenant_id""")
    op.execute("""UPDATE promotion SET approved_conditions = jsonb_build_object(
        'cooperation_mode', cooperation_mode, 'quote_amount', quote_amount::text)
        WHERE approved_conditions IS NULL""")


def downgrade() -> None:
    for table in ("promotion", "negotiation"):
        for column in (
            "conditions_changed_at",
            "pending_conditions",
            "approved_conditions",
            "repeat_reason",
        ):
            op.drop_column(table, column)
