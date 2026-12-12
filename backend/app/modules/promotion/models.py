"""U04 ORM 模型：Promotion + PromotionSequence。

按 functional-design/domain-entities.md §3-§5 定义。

继承 ``TenantScopedModel``：
- 自动 ``id`` (UUID PK) + ``tenant_id`` (UUID FK + ORM 钩子)
- 自动 ``created_at`` / ``updated_at``
- 启用 RLS（migration 通过 ``rls.enable_rls_sql`` 配置）

业务键唯一约束：
- ``promotion``：``(tenant_id, internal_code) WHERE is_active=true``
- ``promotion_sequence``：``(tenant_id, date_key)``（无 is_active；表本身不软删）

GIN trgm 索引（U04 强制建，对应 NFR §5 模糊搜索路径）：
- ``idx_promotion_internal_code_trgm``
- ``idx_promotion_style_code_snapshot_trgm``
- ``idx_promotion_short_name_trgm``

注：U04 不设 ``is_deleted`` 字段；删除走 ``publish_status="已删除"`` 状态机路径。
``is_active`` 用于软停用（与状态机正交）。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantScopedModel

# FK 目标表 style / sku / user：Celery 路径不一定经过 product / auth 模块，
# 不显式 import 的话 flush PromotionItem 时 NoReferencedTableError（台账）
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.product import models as _product_models  # noqa: F401
from app.modules.product import platform_product_models as _platform_models  # noqa: F401

# ---------------------------------------------------------------------------
# Promotion（推广合作）
# ---------------------------------------------------------------------------


class Promotion(TenantScopedModel):
    """推广合作（业务核心表）。

    28 业务字段（不含继承的 id / tenant_id / created_at / updated_at）。
    """

    __tablename__ = "promotion"
    history_import: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True),  # type: ignore[no-untyped-call]
        nullable=True,
    )
    repeat_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_conditions: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    pending_conditions: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    conditions_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    account_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # total_promo_cost 是数据库生成列。SQLAlchemy 默认把这类列当「稍后再取」，
    # 首次访问时补发一条 SELECT —— 在 async session 里那条隐式 IO 会抛 MissingGreenlet。
    # eager_defaults 让 INSERT/UPDATE 直接带 RETURNING 把值取回来，避免延迟加载。
    # RUF012 建议标 ClassVar，但 DeclarativeBase 把 __mapper_args__ 声明成实例变量，
    # 加了 ClassVar mypy 会报 override 冲突。SQLAlchemy 的约定写法就是不带注解。
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    # --- 关联字段 ---
    style_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("style.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sku_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("sku.id", ondelete="RESTRICT"),
        nullable=True,
    )
    # 这次推广是为哪个商品做的。款式既单卖又进套装时，只有 PR 知道推的是哪个，
    # 所以落库而不是在报表里按货号字典序猜（那样新建商品会让历史归属突然跳走）。
    # 可空：历史数据与「款式还没归到商品」的异常情况下，报表回落到兜底规则。
    sales_platform_product_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("platform_product.id", ondelete="RESTRICT"), nullable=True
    )
    """本份合作唯一销售核算目标；与发货用的合作商品分开保存。"""
    goods_main_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("goods_main.id", ondelete="RESTRICT"),
        nullable=True,
    )
    blogger_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("blogger.id", ondelete="RESTRICT"),
        nullable=False,
    )
    pr_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    payment_qr_attachment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("attachment.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # --- 业务键 ---
    internal_code: Mapped[str] = mapped_column(String(64), nullable=False)

    # --- 快照字段（创建时一次性写入，不再重算）---
    style_code_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    style_short_name_snapshot: Mapped[str] = mapped_column(String(128), nullable=False)
    quote_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    cost_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    # --- 合作模式与成本（PRD V1.4 模块二）---
    cooperation_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    """寄拍 / 送拍 / 置换。决定样品成本与博主服务费怎么取、审核通过后走哪个出口。

    可空仅为了容纳历史导入数据（5154 条「未发布」的老记录没有这个信息）。
    新建必填；一旦有值就锁死，service 层拦截修改 —— 单据定稿后改模式等于改了成本口径。
    """

    return_shipping_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    """寄回运费。召回流程里由 PR 录入；寄拍模式下它是唯一计入成本的那一项。"""

    return_waybill: Mapped[str | None] = mapped_column(String(128), nullable=True)
    """博主寄回衣服单号。

    寄拍模式的硬门槛：审核通过后没有这个单号就不允许流转到待财务付款
    （PRD 模块二「不上传单号财务看不到单据，禁止结款」）。送拍与置换不校验。
    """

    total_promo_cost: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        Computed(
            "quote_amount + COALESCE(cost_snapshot, 0) + COALESCE(return_shipping_fee, 0)",
            persisted=True,
        ),
        nullable=False,
    )
    """站外推广成本 = 博主服务费 + 样品成本 + 寄回运费。

    数据库生成列，不由应用层赋值。PRD 要求「任意成本字段变更实时重算」，而写入路径有
    HTTP、Excel 导入、迁移三条，手动重算迟早漏一条，交给数据库才漏不掉。
    """

    # --- 业务字段 ---
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    content_category: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cooperation_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_publish_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_publish_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    publish_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    recall_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # --- 发布满 7 天的数据（PRD V1.4 改动 4：PR 录入点赞/收藏/评论 + 截图）---
    collect_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """收藏数 / 评论数。

    转成 typed 列而不是继续塞 ``source_extra``：这三个指标是复盘的依据，要给人看、
    要进校验，JSONB 里存什么类型都行挡不住脏数据。``like_count`` 本来就是 typed，
    三个放一起才一致。

    注意**没有动** ``source_extra['点赞数']`` —— typed ``like_count`` 与它并存不同步
    是一个独立的待确认项（哪个为准还没定），这里不顺手改掉。
    """

    brand_comment_attachment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("attachment.id", ondelete="RESTRICT"),
        nullable=True,
    )
    """品牌词评论截图。PRD 改动 5：PR 提交发布审核（``publish``）时必传。

    不在 DB 层加 CHECK：生产有 5154 条未发布的历史单，加约束会把它们全卡住。
    门槛放在 ``publish()`` 里 —— 和寄拍的寄回单号同一个形状。
    """

    metrics_attachment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("attachment.id", ondelete="RESTRICT"),
        nullable=True,
    )
    """7 天数据截图。PRD 原文「发布满 7 天，PR 录入点赞/收藏/评论 + 截图」。

    必传，但不在 DB 层约束 —— 有大量历史单据永远走不到这一步，加 CHECK 会把它们
    一起卡住。门槛放在 ``record_metrics`` 里。
    """

    metrics_recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    """指标录入时间。之前系统靠 ``like_count IS NOT NULL`` 当「信息完整」的替代判断，
    那个在 like_count 合法为 0 时会误判；有了这个字段才说得清「录过没有」。"""

    # --- 复盘（PRD V1.4 改动 4）---
    retro_status: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=text("'未开始'")
    )
    """未开始 / 待复盘 / 已完成。主管写完即完成，与结款并行。

    不复用 ``settlement_status``：那边 ``已付款`` 是终态，而且全系统有一批查询按
    ``settlement_status = '已付款'`` 过滤，塞进去会让它们漏掉进入复盘的单子。
    """

    retro_confirmed_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    retro_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """完结唯一标记；系统条件更新写入，管理员编辑也不重开。"""

    note_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 人工源列扩展（对齐 final.xlsx：颜色及规格/打单地址/发货单号/订单号/合作形式/负责PR/博主风格 等）。
    # 寄回单号 / 点赞数 / 收藏数 / 评论数 已从「录入信息」删掉（7a-5，各有 typed 列），
    # JSONB 里的旧值原样留档、不迁移；PATCH 按键合并（domain.merge_source_extra）。
    source_extra: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # --- U16 拍单 ---
    in_store_order: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))

    # --- 三个状态字段 ---
    publish_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'未发布'")
    )
    recall_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'未召回'")
    )
    settlement_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'未核查'")
    )

    # --- 审核相关 ---
    reviewed_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_action: Mapped[str | None] = mapped_column(String(16), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_reason_category: Mapped[str | None] = mapped_column(String(16), nullable=True)
    """驳回原因分类：延迟发文 / 流量差补发 / 衣服未寄回（PRD 改动 5，驳回时必填）。

    与 review_reason 一起只在驳回时写，重提、再审通过都不清：表示最近一次驳回（7a-4）。
    """
    resubmit_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    """驳回后 PR 重新提交时写的说明（7a-4，重提必填）。

    首版只留最近一轮，每次重提覆盖；完整历史随 7d-1 的时间线做。
    重提与再审通过都不清 review_reason / review_reason_category，上一轮驳回原因一直可见。
    """
    resubmitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """最近一次重新提交的时间（7a-4，与 resubmit_note 同轮覆盖）。"""

    # --- 收件 / 发货（流程线 M1，060）---
    receiver_name: Mapped[str | None] = mapped_column(String(32), nullable=True)
    receiver_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    """收件电话，格式只在 service 校验（存量 3 个含手机号的地址原样进 receiver_address，这里留空）。"""
    receiver_address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ship_status: Mapped[str | None] = mapped_column(String(8), nullable=True)
    """待发货 / 待打单 / 已发货；NULL = 历史单，没进系统的发货流程（导入、直接新建默认不进）。"""
    ship_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ship_pushed_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    ship_courier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    """快递公司。取值由 schema 枚举（``ShipCourier``）校验，库里不加 CHECK，增减不用 DDL。"""
    ship_waybill: Mapped[str | None] = mapped_column(String(128), nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # --- 结款 / 召回闭环（流程线 M4，065）---
    settlement_chat_attachment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("attachment.id", ondelete="RESTRICT"),
        nullable=True,
    )
    """结款聊天截图（已付款 → 已结款）。存量已付款单迁移时直接记已结款，不补截图。"""
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """记为已结款的时间（PR 上传结款聊天截图时，或应付 = 0 审核通过时）；存量不回填。"""
    recall_waybill_attachment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("attachment.id", ondelete="RESTRICT"),
        nullable=True,
    )
    """召回寄回单号截图（PR-8 召回闭环才用）。"""
    return_shipping_payer: Mapped[str | None] = mapped_column(String(8), nullable=True)
    """运费承担方：博主垫付 / 到付。召回成功时录，博主垫付且运费 > 0 才走寄回运费付款单（PR-8）。"""

    # --- 主线号（流程线 M2） ---
    line_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    """谈款定稿建的单继承谈款的号（service 显式传）；直接新建、导入的单由库发号（eager_defaults 回读）。
    ``uq_promotion_line`` 同时保证「一条主线只有一张推广单」（防重复建单的第二道闸）。"""

    # --- 通用 ---
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))

    __table_args__ = (
        Index(
            "uq_promotion_history_source",
            "tenant_id",
            text("(history_import ->> 'source_id')"),
            unique=True,
            postgresql_where=text("history_import IS NOT NULL"),
        ),
        Index("idx_promotion_sales_link", "tenant_id", "sales_platform_product_id"),
        # 业务键唯一（部分索引：仅 active 行参与唯一性）
        Index(
            "uq_promotion_internal_code",
            "tenant_id",
            "internal_code",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        # 列表过滤
        Index(
            "idx_promotion_tenant_active",
            "tenant_id",
            "is_active",
            "publish_status",
        ),
        Index("idx_promotion_pr", "tenant_id", "pr_id"),
        Index(
            "idx_promotion_payment_qr_attachment_id",
            "payment_qr_attachment_id",
            postgresql_where=text("payment_qr_attachment_id IS NOT NULL"),
        ),
        # 重复检测 + 按博主 / 款式查
        Index(
            "idx_promotion_blogger",
            "tenant_id",
            "blogger_id",
            "publish_status",
        ),
        Index(
            "idx_promotion_style",
            "tenant_id",
            "style_id",
            "publish_status",
        ),
        # 投产报表按商品聚合推广费
        Index(
            "idx_promotion_goods",
            "tenant_id",
            "goods_main_id",
            "publish_status",
        ),
        # 排序 + urge 计算
        Index(
            "idx_promotion_cooperation_date",
            "tenant_id",
            "cooperation_date",
        ),
        Index(
            "idx_promotion_scheduled_date",
            "tenant_id",
            "scheduled_publish_date",
        ),
        Index(
            "idx_promotion_publish_dates",
            "tenant_id",
            "publish_status",
            "scheduled_publish_date",
        ),
        # 财务 / 召回查询
        Index(
            "idx_promotion_settlement_status",
            "tenant_id",
            "settlement_status",
        ),
        Index(
            "idx_promotion_recall_status",
            "tenant_id",
            "recall_status",
        ),
        # CHECK 约束
        CheckConstraint(
            "like_count IS NULL OR like_count >= 0",
            name="ck_promotion_like_count_nonneg",
        ),
        CheckConstraint(
            "collect_count IS NULL OR collect_count >= 0",
            name="ck_promotion_collect_count_nonneg",
        ),
        CheckConstraint(
            "comment_count IS NULL OR comment_count >= 0",
            name="ck_promotion_comment_count_nonneg",
        ),
        CheckConstraint(
            "retro_status IN ('未开始', '待复盘', '已完成')",
            name="ck_promotion_retro_status",
        ),
        Index("idx_promotion_retro_status", "tenant_id", "retro_status"),
        Index(
            "idx_promotion_completed",
            "tenant_id",
            completed_at.desc(),
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
        CheckConstraint(
            "quote_amount >= 0",
            name="ck_promotion_quote_amount_nonneg",
        ),
        CheckConstraint(
            "cost_snapshot IS NULL OR cost_snapshot >= 0",
            name="ck_promotion_cost_snapshot_nonneg",
        ),
        CheckConstraint(
            "cooperation_mode IS NULL OR cooperation_mode IN ('寄拍', '送拍', '置换')",
            name="ck_promotion_cooperation_mode",
        ),
        CheckConstraint(
            "return_shipping_fee IS NULL OR return_shipping_fee >= 0",
            name="ck_promotion_return_shipping_fee_nonneg",
        ),
        CheckConstraint(
            "review_reason_category IS NULL OR review_reason_category IN "
            "('延迟发文', '流量差补发', '衣服未寄回')",
            name="ck_promotion_review_reason_category",
        ),
        Index(
            "idx_promotion_return_waybill",
            "tenant_id",
            "return_waybill",
            postgresql_where=text("return_waybill IS NOT NULL"),
        ),
        Index(
            "idx_promotion_cooperation_mode",
            "tenant_id",
            "cooperation_mode",
            postgresql_where=text("cooperation_mode IS NOT NULL"),
        ),
        CheckConstraint(
            "ship_status IS NULL OR ship_status IN ('待发货', '待打单', '已发货')",
            name="ck_promotion_ship_status",
        ),
        CheckConstraint(
            "return_shipping_payer IS NULL OR return_shipping_payer IN ('博主垫付', '到付')",
            name="ck_promotion_return_shipping_payer",
        ),
        # 推广列表「发货」筛选与仓库页；历史单（NULL）不进索引
        Index(
            "idx_promotion_ship_status",
            "tenant_id",
            "ship_status",
            text("cooperation_date DESC"),
            text("created_at DESC"),
            postgresql_where=text("ship_status IS NOT NULL"),
        ),
        Index("uq_promotion_line", "tenant_id", "line_id", unique=True),
        # GIN trgm 索引在 alembic migration 中通过 op.execute 创建：
        # idx_promotion_internal_code_trgm
        # idx_promotion_style_code_snapshot_trgm
        # idx_promotion_short_name_trgm
    )


# ---------------------------------------------------------------------------
# PromotionSequence（internal_code 序列号表）
# ---------------------------------------------------------------------------


class PromotionPlatformPost(TenantScopedModel):
    """其他平台只记录，不进入主平台报表、结款或完结条件。"""

    __tablename__ = "promotion_platform_post"
    promotion_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("promotion.id", ondelete="RESTRICT"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    account: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nickname: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    publish_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    actual_publish_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    created_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (
        Index(
            "uq_platform_post",
            "tenant_id",
            "promotion_id",
            "platform",
            unique=True,
            postgresql_where=text("account_id IS NULL"),
        ),
        Index(
            "uq_platform_post_account",
            "tenant_id",
            "promotion_id",
            "account_id",
            unique=True,
            postgresql_where=text("account_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["blogger.tenant_id", "blogger.id"],
            name="fk_post_account_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("like_count >= 0", name="ck_platform_post_like_nonnegative"),
    )


class PromotionSequence(TenantScopedModel):
    """internal_code 序列号表（按 (tenant_id, date_key) 累计）。

    生成策略（FB2 修正）：
        INSERT ... ON CONFLICT (tenant_id, date_key) DO UPDATE
        SET last_seq = last_seq + 1 RETURNING last_seq

    单条 SQL 原子，无 race window。
    """

    __tablename__ = "promotion_sequence"

    date_key: Mapped[date] = mapped_column(Date, nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        Index(
            "uq_promotion_sequence",
            "tenant_id",
            "date_key",
            unique=True,
        ),
        CheckConstraint(
            "last_seq >= 0",
            name="ck_promotion_sequence_nonneg",
        ),
        CheckConstraint(
            "last_seq <= 9999",
            name="ck_promotion_sequence_max",
        ),
    )


class PromotionAmountLog(TenantScopedModel):
    """金额变更时间线（PRD 第 10 节第 14 条：成本修改可追溯）。

    **为什么不写 audit_log**：audit_log 的读取面（``GET /auth/audit-logs``）是单一粗粒度
    闸门 ``auth.audit:read``，而金额受字段级权限保护
    （``field.promotion.quote_amount:read`` 只给 admin/pr/pr_manager/finance）。
    把金额写进 audit 等于绕过字段级门控，所以 audit 那边至今只记 ``*_changed: true``。

    **为什么不给这张表新建 scope**：``has()`` 的前缀通配只看第一段，运营持
    ``promotion.*:read``，任何 ``promotion.xxx:read`` 都会被命中 —— 运营就能读到金额历史，
    而他们看不到金额本身。读取走 ``can_read_field("promotion", "quote_amount", ctx)``，
    与推广响应过滤金额用同一个闸门。

    一次 PATCH 只记**净变更**：合作模式补值会初始化成本、更新后又有一道按模式压 0 的
    兜底，中间态记下来只会让人困惑。``change_source`` 回答「这个 0 是我改的还是系统压的」。
    """

    __tablename__ = "promotion_amount_log"

    promotion_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("promotion.id", ondelete="RESTRICT"),
        nullable=False,
    )
    field_name: Mapped[str] = mapped_column(String(32), nullable=False)
    """quote_amount / cost_snapshot / return_shipping_fee。

    ``total_promo_cost`` 不记：它是这三项的生成列，回放三项就能推出来，
    单独记一行反而会出现与分项不一致的可能。
    """

    before_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    after_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    change_source: Mapped[str] = mapped_column(String(16), nullable=False)
    """手动编辑 / 模式初始化 / 模式兜底。

    ``_enforce_mode_costs`` 会静默把置换的服务费压成 0、寄拍的样品成本压成 0。
    没有这个标记，PR 看到金额变了会以为是自己改的。
    """

    changed_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        Index(
            "idx_amount_log_promotion",
            "tenant_id",
            "promotion_id",
            text("created_at DESC"),
        ),
        CheckConstraint(
            "field_name IN ('quote_amount', 'cost_snapshot', 'return_shipping_fee')",
            name="ck_amount_log_field_name",
        ),
        CheckConstraint(
            "change_source IN ('手动编辑', '模式初始化', '模式兜底')",
            name="ck_amount_log_change_source",
        ),
        # 没变就不该留一行。IS DISTINCT FROM 顺带处理 NULL（cost_snapshot 可空）
        CheckConstraint(
            "before_value IS DISTINCT FROM after_value",
            name="ck_amount_log_actually_changed",
        ),
        CheckConstraint(
            "before_value IS NULL OR before_value >= 0", name="ck_amount_log_before_nonneg"
        ),
        CheckConstraint(
            "after_value IS NULL OR after_value >= 0", name="ck_amount_log_after_nonneg"
        ),
    )


class BloggerRetrospective(TenantScopedModel):
    """复盘文字，沉淀到博主档案（PRD V1.4 改动 4）。

    **为什么是独立子表而不是 promotion 上的一个 Text 字段**：PRD 原文「复盘文字永久
    写入博主档案（跨单据伴随这个博主）」「不随单据关闭而丢失」。存在 promotion 字段上
    的话，PR 被主管打回后重写会覆盖上一版，推广单软删后 hover 卡也查不到 —— 两条都
    不满足「永久」。

    一个推广单可以有多条：被打回重写时追加一条，旧的留着。「当前生效」的那条 =
    这个推广单下最新的一条。

    博主档案（hover 卡）只展示 ``confirmed_at IS NOT NULL`` 的 —— 没过主管的复盘
    是草稿，不该进档案误导下次选博主的人。
    """

    __tablename__ = "blogger_retrospective"

    blogger_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("blogger.id", ondelete="RESTRICT"),
        nullable=False,
    )
    promotion_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("promotion.id", ondelete="RESTRICT"),
        nullable=False,
    )
    """哪一单的复盘。``RESTRICT`` 而不是 ``SET NULL``：复盘脱离了单据就没有上下文，
    而推广单本来也只走软删（``publish_status='已删除'``），不会真删行。"""

    content: Mapped[str] = mapped_column(Text, nullable=False)
    publish_links_snapshot: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    """自由文本。PRD：数据表现、博主配合度、是否二搭、下次合作建议等，不拆结构化字段。"""

    created_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    confirmed_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # hover 卡：按博主倒序取全部历史复盘
        Index(
            "idx_blogger_retro_blogger",
            "tenant_id",
            "blogger_id",
            text("created_at DESC"),
        ),
        # 单据详情：取这一单的复盘（含被打回的旧版本）
        Index("idx_blogger_retro_promotion", "tenant_id", "promotion_id"),
        CheckConstraint("length(btrim(content)) > 0", name="ck_blogger_retro_content_nonempty"),
        # 确认人与确认时间必须同时有或同时没有
        CheckConstraint(
            "(confirmed_by IS NULL) = (confirmed_at IS NULL)",
            name="ck_blogger_retro_confirm_fields",
        ),
    )


# ---------------------------------------------------------------------------
# PromotionItem（推广单商品明细，流程线 M1）
# ---------------------------------------------------------------------------


class PromotionItem(TenantScopedModel):
    """推广单带的颜色尺码（7c-11），推送仓库直接用。

    单品 1 行；套装按 ``goods_style_item`` 的成员各 1 行。「sku 属于该行的 style」「style 是该商品的成员」
    在 service 校验。颜色 / 尺码不做快照，读 ``sku.color`` / ``sku.size``：SKU 改名属于主数据更正，
    仓库按最新值发货；SKU 只软删，FK RESTRICT 保证明细不丢。
    ``sku_id`` 不可空：推送前换商品时整组删掉、不建空行，推送时在弹窗里按新商品的成员补选。
    """

    __tablename__ = "promotion_item"

    promotion_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("promotion.id", ondelete="RESTRICT"),
        nullable=False,
    )
    component_key: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")

    style_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("style.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sku_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("sku.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))

    __table_args__ = (
        Index(
            "uq_promotion_item_style",
            "tenant_id",
            "promotion_id",
            "style_id",
            "component_key",
            unique=True,
        ),
        # SKU 删除前的引用校验用
        Index("idx_promotion_item_sku", "tenant_id", "sku_id"),
    )


__all__ = [
    "BloggerRetrospective",
    "Promotion",
    "PromotionAmountLog",
    "PromotionItem",
    "PromotionPlatformPost",
    "PromotionSequence",
]
