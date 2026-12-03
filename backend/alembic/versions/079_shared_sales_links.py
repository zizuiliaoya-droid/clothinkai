"""Keep cooperation goods separate while sharing a canonical sales link."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.security.rls import enable_rls_sql

revision = "079_shared_sales_links"
down_revision = "078_negotiation_selection"
branch_labels = None
depends_on = None


def backfill_single_goods(connection) -> None:
    """旧款也保留独立单品入口；不变更任何历史合作或链接归属。"""
    connection.execute(
        sa.text("""
        WITH missing AS (
            SELECT s.*, gen_random_uuid() AS new_goods_id FROM style s
            WHERE NOT s.is_deleted AND NOT EXISTS (
                SELECT 1 FROM goods_main g JOIN goods_style_item i
                  ON i.goods_main_id=g.id AND i.tenant_id=g.tenant_id
                WHERE g.tenant_id=s.tenant_id AND NOT g.is_deleted AND NOT g.is_suit
                  AND i.style_id=s.id AND i.is_active
            )
        ), inserted AS (
            INSERT INTO goods_main(id,tenant_id,goods_code,goods_title,short_name,is_suit,is_active,created_at,updated_at)
            SELECT new_goods_id,tenant_id,'SINGLE-'||replace(new_goods_id::text,'-',''),
                   style_name,short_name,false,is_active,now(),now() FROM missing
            RETURNING id,tenant_id
        )
        INSERT INTO goods_style_item(id,tenant_id,goods_main_id,style_id,single_goods_cost,sort_order,is_active,created_at,updated_at)
        SELECT gen_random_uuid(),m.tenant_id,i.id,m.id,
               (SELECT MAX(sk.cost_price) FROM sku sk WHERE sk.tenant_id=m.tenant_id
                AND sk.style_id=m.id AND NOT sk.is_deleted AND sk.is_active),0,true,now(),now()
        FROM missing m JOIN inserted i ON i.id=m.new_goods_id AND i.tenant_id=m.tenant_id
    """)
    )


def upgrade() -> None:
    op.create_table(
        "platform_product_goods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenant.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "platform_product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("platform_product.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "goods_main_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("goods_main.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_platform_product_goods_tenant_id", "platform_product_goods", ["tenant_id"])
    op.create_index(
        "uq_platform_product_goods",
        "platform_product_goods",
        ["tenant_id", "platform_product_id", "goods_main_id"],
        unique=True,
    )
    op.create_index(
        "idx_platform_product_goods_goods", "platform_product_goods", ["tenant_id", "goods_main_id"]
    )
    op.execute(enable_rls_sql("platform_product_goods"))
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON platform_product_goods TO clothing_app")
    for table in ("negotiation", "promotion"):
        op.add_column(
            table,
            sa.Column(
                "sales_platform_product_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("platform_product.id", ondelete="RESTRICT"),
            ),
        )
        op.create_index(
            f"idx_{table}_sales_link", table, ["tenant_id", "sales_platform_product_id"]
        )
    backfill_single_goods(op.get_bind())
    # 历史合作继续沿原商品归集，不从今天的链接/套装关系猜测历史选择。
    op.execute("DELETE FROM report_summary_coverage")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM platform_product_goods)")):
        raise RuntimeError("已有共享链接关联，不能丢弃核算关系；请保留079并修复应用")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM promotion WHERE sales_platform_product_id IS NOT NULL UNION ALL SELECT 1 FROM negotiation WHERE sales_platform_product_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("已有合作使用销售链接核算，不能直接回退")
    for table in ("promotion", "negotiation"):
        op.drop_index(f"idx_{table}_sales_link", table_name=table)
        op.drop_column(table, "sales_platform_product_id")
    op.drop_table("platform_product_goods")
    op.execute("DELETE FROM report_summary_coverage")
