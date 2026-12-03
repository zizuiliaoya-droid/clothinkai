"""Allow explicitly pending product selection after cooperation approval."""

import sqlalchemy as sa

from alembic import op

revision = "078_negotiation_selection"
down_revision = "077_negotiation_rejection_cancel"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "negotiation",
        sa.Column("selection_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.drop_constraint("ck_negotiation_submitted_complete", "negotiation", type_="check")
    op.create_check_constraint(
        "ck_negotiation_submitted_complete",
        "negotiation",
        "status='草稿' OR ((style_id IS NOT NULL OR selection_pending) AND quote_amount IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_negotiation_pending_selection",
        "negotiation",
        "NOT selection_pending OR (style_id IS NULL AND goods_main_id IS NULL)",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM negotiation WHERE status <> '草稿' AND style_id IS NULL)"
        )
    ):
        raise RuntimeError("存在已提交但未选款的合作，请先补选款后再回退")
    op.drop_constraint("ck_negotiation_pending_selection", "negotiation", type_="check")
    op.drop_constraint("ck_negotiation_submitted_complete", "negotiation", type_="check")
    op.create_check_constraint(
        "ck_negotiation_submitted_complete",
        "negotiation",
        "status='草稿' OR (style_id IS NOT NULL AND quote_amount IS NOT NULL)",
    )
    op.drop_column("negotiation", "selection_pending")
