"""聚水潭仓库导出设置和当前发货清单映射。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "085_jst_warehouse"
down_revision = "084_bundle_components"
branch_labels = None
depends_on = None


def _base_columns():
    return [
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenant.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def upgrade():
    op.create_table(
        "jst_warehouse_settings",
        *_base_columns(),
        sa.Column("values", JSONB(), nullable=False),
        sa.UniqueConstraint("tenant_id", name="uq_jst_warehouse_settings_tenant"),
    )
    op.create_table(
        "jst_shipment_export",
        *_base_columns(),
        sa.Column(
            "promotion_id",
            UUID(as_uuid=True),
            sa.ForeignKey("promotion.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("online_order_id", sa.String(50), nullable=False),
        sa.Column("shop_name", sa.String(100), nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("order_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "promotion_id", name="uq_jst_shipment_export_promotion"),
        sa.UniqueConstraint("tenant_id", "online_order_id", name="uq_jst_shipment_export_online"),
    )
    for table in ("jst_warehouse_settings", "jst_shipment_export"):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                OR current_setting('app.bypass_rls', true) = 'on')
            WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                OR current_setting('app.bypass_rls', true) = 'on')""")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO clothing_app")


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM jst_shipment_export) OR EXISTS(SELECT 1 FROM jst_warehouse_settings)"
        )
    ):
        raise RuntimeError(
            "聚水潭导出记录或设置已产生，不能自动回退删除；请保留数据并单独制定回退方案"
        )
    op.drop_table("jst_shipment_export")
    op.drop_table("jst_warehouse_settings")
