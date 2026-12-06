"""pytest 全局 fixtures。

设计要点：
- 使用真实 PostgreSQL（pytest-postgresql 启动一次性实例 / 或环境变量复用本地 PG）
- 每个测试一个事务 + 自动 rollback（避免污染）
- 默认连接 clothing_bypass 角色（绕过 RLS），独立的 RLS 测试通过 set_rls_user fixture 切到 clothing_app 角色
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# 预先导入所有模块的 ORM models，确保 Base.metadata 完整 —— 否则跨模块外键
# （如 settlement.promotion_id → promotion.id / attachment.id）在 mapper 配置时
# 报 NoReferencedTableError。app 启动靠 router 链式 import 全部 models，测试需显式补齐。
import app.core.attachment
import app.modules.auth.models
import app.modules.blogger.models
import app.modules.finance.models
import app.modules.finance.order_adjustment_models
import app.modules.product.models
import app.modules.promotion.models
import app.modules.report.summary_models

# 测试用的 DB URL 通过环境变量注入；CI 由 docker-compose / pytest-postgresql 提供
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL_BYPASS",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/clothing_erp_test",
)


@pytest.fixture(scope="session")
def event_loop_policy() -> Any:
    """让 pytest-asyncio 用单一事件循环策略。"""
    import asyncio as _asyncio

    return _asyncio.DefaultEventLoopPolicy()


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[Any]:
    """函数级引擎（每个测试独立 engine + event loop，避免 asyncpg 跨 loop 清理报错）。

    NullPool：不复用连接，测试结束即关闭，杜绝 "greenlet is being finalized" /
    "attached to a different loop" 等异步连接生命周期问题。
    """
    from sqlalchemy.pool import NullPool

    eng = create_async_engine(TEST_DATABASE_URL, echo=False, future=True, poolclass=NullPool)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine: Any) -> AsyncIterator[AsyncSession]:
    """每个测试一个事务，结束自动 rollback。

    用 ``join_transaction_mode="create_savepoint"``（SQLAlchemy 2.0）：被测代码
    调用 ``session.commit()`` 时只 release SAVEPOINT，外层真实事务保持打开，
    fixture 结束统一 rollback。否则 service 层 commit 会提交外层事务并让
    asyncpg 连接状态错乱（"another operation is in progress"）。
    """
    connection = await engine.connect()
    transaction = await connection.begin()
    Session = async_sessionmaker(
        bind=connection,
        expire_on_commit=False,
        class_=AsyncSession,
        join_transaction_mode="create_savepoint",
    )
    sess = Session()

    try:
        yield sess
    finally:
        await sess.close()
        if transaction.is_active:
            await transaction.rollback()
        await connection.close()


@pytest_asyncio.fixture(autouse=True)
async def _dispose_global_engines() -> AsyncIterator[None]:
    """每个测试结束后 dispose ``app.core.db`` 的全局引擎。

    上面的 ``engine`` fixture 用 NullPool 规避了跨事件循环复用连接的问题，但
    **只覆盖走 fixture 的测试**。通过 ASGITransport 直接打 ``app.main.app`` 的
    API 测试走的是模块级 ``engine_app`` / ``engine_bypass``，两者带真实连接池且
    跨测试常驻。pytest-asyncio 每个测试新建事件循环（``asyncio_default_fixture_loop_scope
    = "function"``），池中残留的 asyncpg 连接仍绑定在上一个已关闭的循环上，
    下个测试复用即报::

        RuntimeError: Task ... got Future ... attached to a different loop

    表现为单跑通过、全量套件里失败的诡异用例。故每个测试结束统一回收全局池。
    """
    yield
    from app.core.db import engine_app, engine_bypass

    for eng in (engine_app, engine_bypass):
        try:
            await eng.dispose()
        except Exception:  # teardown 阶段的清理失败不应掩盖用例本身的结果
            pass


# ---------------------------------------------------------------------------
# 业务 fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def tenant_a(session: AsyncSession) -> Any:
    """创建测试租户 A。"""
    from app.modules.auth.models import Tenant

    t = Tenant(id=uuid4(), code=f"test_a_{uuid4().hex[:6]}", name="Test Tenant A")
    session.add(t)
    await session.flush()
    return t


@pytest_asyncio.fixture
async def tenant_b(session: AsyncSession) -> Any:
    from app.modules.auth.models import Tenant

    t = Tenant(id=uuid4(), code=f"test_b_{uuid4().hex[:6]}", name="Test Tenant B")
    session.add(t)
    await session.flush()
    return t


@pytest_asyncio.fixture
async def admin_role(session: AsyncSession) -> Any:
    """从 seed 数据中加载 admin role；如不存在则创建。"""
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (await session.execute(select(Role).where(Role.code == "admin"))).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="admin", name="管理员", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def designer_role(session: AsyncSession) -> Any:
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (await session.execute(select(Role).where(Role.code == "designer"))).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="designer", name="设计师", is_system=True)
        session.add(role)
        await session.flush()
    return role


def _reject_unknown(name: str, kw: dict[str, Any], known: frozenset[str]) -> None:
    """工厂收到清单外的 kwarg 直接 TypeError。

    工厂的 kwarg 清单是手写的；以前多传的 kwarg 被静默忽略，新列漏补进工厂时，
    「两边都是 NULL」的断言会假通过（流程线设计 9.2）。给工厂加列时同步改它的
    ``_KNOWN_KWARGS``。
    """
    unknown = sorted(set(kw) - known)
    if unknown:
        raise TypeError(f"{name} 不认识: {', '.join(unknown)}")


def _make_user_record(tenant_id: UUID, **kwargs: Any) -> Any:
    from app.core.security.auth import hash_password
    from app.modules.auth.models import User

    return User(
        id=kwargs.get("id", uuid4()),
        tenant_id=tenant_id,
        username=kwargs.get("username", f"user_{uuid4().hex[:6]}"),
        password_hash=kwargs.get("password_hash", hash_password("Password123")),
        display_name=kwargs.get("display_name", None),
        email=kwargs.get("email", None),
        status=kwargs.get("status", "active"),
        password_must_change=kwargs.get("password_must_change", False),
    )


@pytest_asyncio.fixture
async def factory(session: AsyncSession) -> Any:
    """统一的测试数据工厂。"""

    class Factory:
        # 改 _make_user_record 认的 kwarg 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "user": frozenset(
                {
                    "id",
                    "username",
                    "password_hash",
                    "display_name",
                    "email",
                    "status",
                    "password_must_change",
                    "roles",
                }
            ),
        }

        async def user(self, tenant: Any, **kwargs: Any) -> Any:
            from app.modules.auth.models import UserRole

            _reject_unknown("factory.user", kwargs, self._KNOWN_KWARGS["user"])
            user = _make_user_record(tenant.id, **kwargs)
            session.add(user)
            await session.flush()
            roles = kwargs.get("roles", [])
            for role in roles:
                session.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
            await session.flush()
            return user

    return Factory()


# ---------------------------------------------------------------------------
# U02 product 模块 fixtures（追加）
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def follower_role(session: AsyncSession) -> Any:
    """跟单角色（U02 价格字段可见）。"""
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (
        await session.execute(select(Role).where(Role.code == "merchandiser"))
    ).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="merchandiser", name="跟单", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def finance_role(session: AsyncSession) -> Any:
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (await session.execute(select(Role).where(Role.code == "finance"))).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="finance", name="财务", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def pr_role(session: AsyncSession) -> Any:
    """PR 角色（U02 价格字段不可见）。"""
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (await session.execute(select(Role).where(Role.code == "pr"))).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="pr", name="PR", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def product_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U02 测试数据工厂：brand / style / sku / 角色绑定。"""
    from app.core.tenancy import tenant_id_ctx
    from app.modules.auth.models import UserRole
    from app.modules.product.models import Brand, Sku, Style

    class ProductFactory:
        # 各方法认的 kwarg；给方法加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "brand": frozenset({"brand_code", "brand_name", "is_active"}),
            "style": frozenset(
                {
                    "style_code",
                    "style_name",
                    "short_name",
                    "qianniu_product_id",
                    "brand_id",
                    "category",
                    "season",
                    "gender",
                    "tags",
                    "tag_color",
                    "main_image_key",
                    "remark",
                    "owner_id",
                    "design_status",
                    "is_active",
                    "is_deleted",
                }
            ),
            "sku": frozenset(
                {
                    "sku_code",
                    "color",
                    "size",
                    "cost_price",
                    "purchase_price",
                    "base_price",
                    "sourcing_type",
                    "is_active",
                    "is_deleted",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def assign_role(self, user: Any, role: Any) -> None:
            session.add(UserRole(tenant_id=user.tenant_id, user_id=user.id, role_id=role.id))
            await session.flush()

        async def brand(self, tenant: Any | None = None, **kw: Any) -> Brand:
            _reject_unknown("product_factory.brand", kw, self._KNOWN_KWARGS["brand"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                b = Brand(
                    tenant_id=t.id,
                    brand_code=kw.get("brand_code", f"BR{uuid4().hex[:6]}"),
                    brand_name=kw.get("brand_name", "测试品牌"),
                    is_active=kw.get("is_active", True),
                )
                session.add(b)
                await session.flush()
                return b
            finally:
                tenant_id_ctx.reset(tok)

        async def style(self, tenant: Any | None = None, **kw: Any) -> Style:
            _reject_unknown("product_factory.style", kw, self._KNOWN_KWARGS["style"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                s = Style(
                    tenant_id=t.id,
                    style_code=kw.get("style_code", f"ST{uuid4().hex[:6]}"),
                    style_name=kw.get("style_name", "测试款式"),
                    short_name=kw.get("short_name"),
                    qianniu_product_id=kw.get("qianniu_product_id"),
                    brand_id=kw.get("brand_id"),
                    category=kw.get("category", "连衣裙"),
                    season=kw.get("season"),
                    gender=kw.get("gender"),
                    tags=kw.get("tags", []),
                    tag_color=kw.get("tag_color", []),
                    main_image_key=kw.get("main_image_key"),
                    remark=kw.get("remark"),
                    owner_id=kw.get("owner_id"),
                    design_status=kw.get("design_status", "大货"),
                    is_active=kw.get("is_active", True),
                    is_deleted=kw.get("is_deleted", False),
                )
                session.add(s)
                await session.flush()
                return s
            finally:
                tenant_id_ctx.reset(tok)

        async def sku(
            self,
            style: Style,
            tenant: Any | None = None,
            **kw: Any,
        ) -> Sku:
            _reject_unknown("product_factory.sku", kw, self._KNOWN_KWARGS["sku"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                from decimal import Decimal

                sk = Sku(
                    tenant_id=t.id,
                    style_id=style.id,
                    sku_code=kw.get("sku_code", f"SK{uuid4().hex[:6]}"),
                    color=kw.get("color", "红"),
                    size=kw.get("size", "M"),
                    cost_price=kw.get("cost_price", Decimal("100.00")),
                    purchase_price=kw.get("purchase_price"),
                    base_price=kw.get("base_price", Decimal("200.00")),
                    sourcing_type=kw.get("sourcing_type", "自产"),
                    is_active=kw.get("is_active", True),
                    is_deleted=kw.get("is_deleted", False),
                )
                session.add(sk)
                await session.flush()
                return sk
            finally:
                tenant_id_ctx.reset(tok)

    return ProductFactory(tenant_a)


# ---------------------------------------------------------------------------
# U03 blogger 模块 fixtures（追加）
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def pr_manager_role(session: AsyncSession) -> Any:
    """PR 主管角色（U03 quote/wechat/phone 全可见可写）。"""
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (
        await session.execute(select(Role).where(Role.code == "pr_manager"))
    ).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="pr_manager", name="PR 主管", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def blogger_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U03 测试数据工厂."""
    from app.core.tenancy import tenant_id_ctx
    from app.modules.blogger.models import Blogger

    class BloggerFactory:
        # blogger() 认的 kwarg；加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "blogger": frozenset(
                {
                    "xiaohongshu_id",
                    "nickname",
                    "platform",
                    "wechat",
                    "phone",
                    "follower_count",
                    "blogger_type",
                    "gender_target",
                    "category_tags",
                    "quality_tags",
                    "quote",
                    "cooperation_history",
                    "remark",
                    "is_suspected_fake",
                    "audience_profile",
                    "is_active",
                    "is_deleted",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def blogger(self, tenant: Any | None = None, **kw: Any) -> Blogger:
            from decimal import Decimal

            _reject_unknown("blogger_factory.blogger", kw, self._KNOWN_KWARGS["blogger"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                b = Blogger(
                    tenant_id=t.id,
                    xiaohongshu_id=kw.get("xiaohongshu_id", f"XHS{uuid4().hex[:8]}"),
                    nickname=kw.get("nickname", "测试博主"),
                    platform=kw.get("platform", "小红书"),
                    wechat=kw.get("wechat"),
                    phone=kw.get("phone"),
                    follower_count=kw.get("follower_count"),
                    blogger_type=kw.get("blogger_type"),
                    gender_target=kw.get("gender_target"),
                    category_tags=kw.get("category_tags", []),
                    quality_tags=kw.get("quality_tags", []),
                    quote=kw.get("quote", Decimal("500.00")),
                    cooperation_history=kw.get("cooperation_history"),
                    remark=kw.get("remark"),
                    is_suspected_fake=kw.get("is_suspected_fake", False),
                    audience_profile=kw.get("audience_profile"),
                    is_active=kw.get("is_active", True),
                    is_deleted=kw.get("is_deleted", False),
                )
                session.add(b)
                await session.flush()
                return b
            finally:
                tenant_id_ctx.reset(tok)

    return BloggerFactory(tenant_a)


# ---------------------------------------------------------------------------
# U04 promotion 模块 fixtures（追加）
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(autouse=True)
async def _clear_event_handlers() -> AsyncIterator[None]:
    """每个测试前清空事件总线（FB6：防测试间累计 handler 污染）。"""
    from app.core.events import clear_handlers

    clear_handlers()
    yield
    clear_handlers()


# purge_promotions 的删除顺序：子表在前、promotion 最后。子表外键都是 RESTRICT；
# negotiation 是 SET NULL，不先删的话已定稿的谈款被置空，撞「已定稿 ⇔ 有推广单」CHECK。
# line_event、negotiation_item 对谈款也是 RESTRICT，要在删谈款之前删。
# 每加一张指向 promotion 的子表就加进来（流程线设计 9.2）。
_NEGOTIATIONS_OF_PROMOTIONS = (
    "(SELECT id FROM negotiation WHERE promotion_id = ANY(CAST(:ids AS uuid[])))"
)
_PURGE_PROMOTION_STEPS: tuple[str, ...] = (
    "DELETE FROM line_event WHERE promotion_id = ANY(CAST(:ids AS uuid[])) "
    f"OR negotiation_id IN {_NEGOTIATIONS_OF_PROMOTIONS}",
    f"DELETE FROM negotiation_item WHERE negotiation_id IN {_NEGOTIATIONS_OF_PROMOTIONS}",
    "DELETE FROM negotiation WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM promotion_item WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM promotion_platform_post WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM settlement_extra_item WHERE settlement_id IN "
    "(SELECT id FROM settlement WHERE promotion_id = ANY(CAST(:ids AS uuid[])))",
    "DELETE FROM settlement WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM return_freight_payment WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM promotion_amount_log WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM urge_record WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM urge_task WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM blogger_retrospective WHERE promotion_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM promotion WHERE id = ANY(CAST(:ids AS uuid[]))",
)


async def purge_promotions(session: AsyncSession, ids: Iterable[UUID]) -> None:
    """删掉这些推广单及其子表行（提交式测试的 finally 用；不提交，调用方自己 commit）。"""
    from sqlalchemy import text as sa_text

    id_list = list(ids)
    if not id_list:
        return
    for sql in _PURGE_PROMOTION_STEPS:
        await session.execute(sa_text(sql), {"ids": id_list})


# purge_negotiations：先按 purge_promotions 删掉这些谈款定稿建的推广单（连带谈款本身），
# 再删没定稿的谈款的事件、明细与谈款。copied_from_id 是 SET NULL，不用管复制关系。
_PURGE_NEGOTIATION_STEPS: tuple[str, ...] = (
    "DELETE FROM line_event WHERE negotiation_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM negotiation_item WHERE negotiation_id = ANY(CAST(:ids AS uuid[]))",
    "DELETE FROM negotiation WHERE id = ANY(CAST(:ids AS uuid[]))",
)


async def purge_negotiations(session: AsyncSession, ids: Iterable[UUID]) -> None:
    """删掉这些谈款、它们的事件与明细，以及定稿建出的推广单及其子表（提交式测试的 finally 用；不提交）。"""
    from sqlalchemy import text as sa_text

    id_list = list(ids)
    if not id_list:
        return
    promotion_ids = (
        (
            await session.execute(
                sa_text(
                    "SELECT promotion_id FROM negotiation "
                    "WHERE id = ANY(CAST(:ids AS uuid[])) AND promotion_id IS NOT NULL"
                ),
                {"ids": id_list},
            )
        )
        .scalars()
        .all()
    )
    await purge_promotions(session, promotion_ids)
    for sql in _PURGE_NEGOTIATION_STEPS:
        await session.execute(sa_text(sql), {"ids": id_list})


@pytest_asyncio.fixture
async def promotion_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U04 测试数据工厂."""
    from datetime import date as _date
    from decimal import Decimal
    from itertools import count

    from sqlalchemy import text as sa_text

    from app.core.tenancy import tenant_id_ctx
    from app.modules.promotion.enums import (
        PublishStatus,
        RecallStatus,
        SettlementStatus,
    )
    from app.modules.promotion.models import Promotion, PromotionItem

    class PromotionFactory:
        # promotion() 认的 kwarg（brand_comment 是开关，不是列）；加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "promotion": frozenset(
                {
                    "sku_id",
                    "goods_main_id",
                    "sales_platform_product_id",
                    "pr_id",
                    "internal_code",
                    "style_code_snapshot",
                    "style_short_name_snapshot",
                    "quote_amount",
                    "cost_snapshot",
                    "platform",
                    "cooperation_date",
                    "scheduled_publish_date",
                    "actual_publish_date",
                    "publish_url",
                    "note_title",
                    "remark",
                    "publish_status",
                    "recall_status",
                    "settlement_status",
                    "is_active",
                    "like_count",
                    "completed_at",
                    "metrics_recorded_at",
                    "content_category",
                    "source_extra",
                    "cooperation_mode",
                    "repeat_reason",
                    "approved_conditions",
                    "pending_conditions",
                    "conditions_changed_at",
                    "return_shipping_fee",
                    "return_shipping_payer",
                    "recall_waybill_attachment_id",
                    "return_waybill",
                    "collect_count",
                    "comment_count",
                    "reviewed_by",
                    "review_action",
                    "review_reason",
                    "review_reason_category",
                    "resubmit_note",
                    "resubmitted_at",
                    "brand_comment",
                    "payment_qr",
                    # 流程线 M1（060）收件 / 发货
                    "ship_status",
                    "receiver_name",
                    "receiver_phone",
                    "receiver_address",
                    "ship_courier",
                    "ship_waybill",
                    "shipped_at",
                    "ship_pushed_at",
                    "ship_pushed_by",
                    # 流程线 M2（063）主线号；不传由库发号
                    "line_id",
                    # 复盘（阶段 #14 ~ #16 造数用）；retro_status 不传走库默认。
                    # 7 天数据 metrics_recorded_at 在上面（main 已加）
                    "retro_status",
                    # [(style, sku), …]：按顺序插 promotion_item（不校验成员 / 归属，造数用）
                    "items",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant
            # 每个测试工厂独立递增，避免截短 UUID 偶发碰撞；显式编码仍由调用者指定。
            self._internal_code_sequence = count(1)

        async def promotion(
            self,
            *,
            style: Any,
            blogger: Any,
            pr: Any | None = None,
            tenant: Any | None = None,
            **kw: Any,
        ) -> Promotion:
            _reject_unknown("promotion_factory.promotion", kw, self._KNOWN_KWARGS["promotion"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                p = Promotion(
                    tenant_id=t.id,
                    style_id=style.id,
                    sku_id=kw.get("sku_id"),
                    # 不默认推定商品归属：工厂保持"未指定"，让报表走兜底路径，
                    # 需要显式归属的测试自己传 goods_main_id
                    goods_main_id=kw.get("goods_main_id"),
                    sales_platform_product_id=kw.get("sales_platform_product_id"),
                    blogger_id=blogger.id,
                    pr_id=kw.get("pr_id", pr.id if pr else None),
                    internal_code=kw.get(
                        "internal_code",
                        f"DE260526{next(self._internal_code_sequence):04d}",
                    ),
                    style_code_snapshot=kw.get(
                        "style_code_snapshot",
                        getattr(style, "style_code", "ST000"),
                    ),
                    style_short_name_snapshot=kw.get(
                        "style_short_name_snapshot",
                        getattr(style, "short_name", None)
                        or getattr(style, "style_name", "测试款式"),
                    ),
                    quote_amount=kw.get("quote_amount", Decimal("500.00")),
                    cost_snapshot=kw.get("cost_snapshot"),
                    platform=kw.get("platform", "小红书"),
                    content_category=kw.get("content_category"),
                    cooperation_date=kw.get("cooperation_date", _date(2026, 5, 26)),
                    scheduled_publish_date=kw.get("scheduled_publish_date"),
                    actual_publish_date=kw.get("actual_publish_date"),
                    publish_url=kw.get("publish_url"),
                    note_title=kw.get("note_title"),
                    remark=kw.get("remark"),
                    publish_status=kw.get("publish_status", PublishStatus.UNPUBLISHED.value),
                    recall_status=kw.get("recall_status", RecallStatus.NOT_RECALLED.value),
                    settlement_status=kw.get(
                        "settlement_status",
                        SettlementStatus.NOT_REVIEWED.value,
                    ),
                    is_active=kw.get("is_active", True),
                    like_count=kw.get("like_count"),
                    metrics_recorded_at=kw.get("metrics_recorded_at"),
                    # 列 NOT NULL + server_default '{}'，显式传 None 会违反约束
                    source_extra=kw.get("source_extra") or {},
                    # PRD V1.4 模块二 / 改动 4 的字段。工厂的 kwarg 清单是手写的，
                    # 不在这里列出来的 kwarg 会被静默忽略（这个坑真实踩过）。
                    cooperation_mode=kw.get("cooperation_mode"),
                    repeat_reason=kw.get("repeat_reason"),
                    approved_conditions=kw.get("approved_conditions"),
                    pending_conditions=kw.get("pending_conditions"),
                    conditions_changed_at=kw.get("conditions_changed_at"),
                    return_shipping_fee=kw.get("return_shipping_fee"),
                    return_shipping_payer=kw.get("return_shipping_payer"),
                    recall_waybill_attachment_id=kw.get("recall_waybill_attachment_id"),
                    return_waybill=kw.get("return_waybill"),
                    collect_count=kw.get("collect_count"),
                    comment_count=kw.get("comment_count"),
                    # 审核与 7a-4 重新提交
                    reviewed_by=kw.get("reviewed_by"),
                    review_action=kw.get("review_action"),
                    review_reason=kw.get("review_reason"),
                    review_reason_category=kw.get("review_reason_category"),
                    resubmit_note=kw.get("resubmit_note"),
                    resubmitted_at=kw.get("resubmitted_at"),
                    # 流程线 M1（060）收件 / 发货
                    ship_status=kw.get("ship_status"),
                    receiver_name=kw.get("receiver_name"),
                    receiver_phone=kw.get("receiver_phone"),
                    receiver_address=kw.get("receiver_address"),
                    ship_courier=kw.get("ship_courier"),
                    ship_waybill=kw.get("ship_waybill"),
                    shipped_at=kw.get("shipped_at"),
                    ship_pushed_at=kw.get("ship_pushed_at"),
                    ship_pushed_by=kw.get("ship_pushed_by"),
                    # 显式 None 会插 NULL（NOT NULL）：只在传了时给，否则走库默认
                    **({"line_id": kw["line_id"]} if "line_id" in kw else {}),
                    **({"completed_at": kw["completed_at"]} if "completed_at" in kw else {}),
                    **({"retro_status": kw["retro_status"]} if "retro_status" in kw else {}),
                )
                session.add(p)
                await session.flush()
                for order, (item_style, item_sku) in enumerate(kw.get("items") or []):
                    session.add(
                        PromotionItem(
                            tenant_id=t.id,
                            promotion_id=p.id,
                            style_id=item_style.id,
                            sku_id=item_sku.id,
                            sort_order=order,
                        )
                    )
                if kw.get("items"):
                    await session.flush()
                # PRD 改动 5：publish 要求品牌词评论截图。要测发布流程的用例传
                # brand_comment=True，省得每处自己造 attachment 行。
                # 这里直接插 attachment 不走 R2 —— 只为满足 FK 与「传过了」这个事实。
                if kw.get("brand_comment"):
                    att_id = uuid4()
                    await session.execute(
                        sa_text(
                            """
                            INSERT INTO attachment
                              (id, tenant_id, bucket, r2_key, purpose, filename,
                               mime_type, size_bytes, status, created_at, updated_at)
                            VALUES
                              (:id, :t, 'private', :key, 'brand_comment_screenshot',
                               'bc.png', 'image/png', 128, 'ready', NOW(), NOW())
                            """
                        ),
                        {"id": att_id, "t": t.id, "key": f"{t.id}/bc/{att_id}.png"},
                    )
                    p.brand_comment_attachment_id = att_id
                    await session.flush()
                # 流程线 PR-6：应付 > 0 审核通过要收款码（R2 ⑤）。payment_qr=True 同样直插 attachment 行
                if kw.get("payment_qr"):
                    qr_id = uuid4()
                    await session.execute(
                        sa_text(
                            """
                            INSERT INTO attachment
                              (id, tenant_id, bucket, r2_key, purpose, filename,
                               mime_type, size_bytes, status, created_at, updated_at)
                            VALUES
                              (:id, :t, 'private', :key, 'promotion_payment_qr',
                               'qr.png', 'image/png', 128, 'ready', NOW(), NOW())
                            """
                        ),
                        {"id": qr_id, "t": t.id, "key": f"{t.id}/qr/{qr_id}.png"},
                    )
                    p.payment_qr_attachment_id = qr_id
                    await session.flush()
                return p
            finally:
                tenant_id_ctx.reset(tok)

    return PromotionFactory(tenant_a)


# negotiation_factory 不经 service 直插的列：tenant_id / style_id / blogger_id 由参数给，其余列都能当 kwarg 传
_NEGOTIATION_ARG_COLUMNS = frozenset({"tenant_id", "style_id", "blogger_id"})


@pytest_asyncio.fixture
async def negotiation_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """谈款工厂（流程线设计 9.2）：直插任意状态，带 items、收件信息，不用从草稿一路走到目标状态。

    不校验状态机、审核人规则与成员关系（造数用）；库里的 CHECK 照样生效：
    「已定稿」要自己传 ``promotion_id``，其余状态不能带。
    """
    from decimal import Decimal

    from app.core.tenancy import tenant_id_ctx
    from app.modules.negotiation.models import Negotiation, NegotiationItem

    class NegotiationFactory:
        # negotiation() 认的 kwarg = 表的列（去掉参数给的三列）+ items；
        # test_factory_kwargs 断言它与 Negotiation.__table__.columns 一致，加列漏补会红
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "negotiation": frozenset(
                {
                    "id",
                    "created_at",
                    "updated_at",
                    "goods_main_id",
                    "sales_platform_product_id",
                    "pr_id",
                    "promotion_id",
                    "line_id",
                    "copied_from_id",
                    "account_snapshot",
                    "client_create_key",
                    "creation_group_id",
                    "creation_pr_id",
                    "creation_request_hash",
                    "selection_pending",
                    "cooperation_mode",
                    "repeat_reason",
                    "approved_conditions",
                    "pending_conditions",
                    "conditions_changed_at",
                    "platform",
                    "scheduled_publish_date",
                    "quote_amount",
                    "remark",
                    "status",
                    "submitted_at",
                    "reviewed_by",
                    "reviewed_at",
                    "review_opinion",
                    "final_reviewed_by",
                    "final_reviewed_at",
                    "final_review_opinion",
                    "receiver_name",
                    "receiver_phone",
                    "receiver_address",
                    "receiver_confirmed_at",
                    "receiver_confirmed_by",
                    # [(style, sku | None), …]：按顺序插 negotiation_item（不校验成员，造数用）
                    "items",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def negotiation(
            self,
            *,
            style: Any,
            blogger: Any,
            pr: Any | None = None,
            tenant: Any | None = None,
            **kw: Any,
        ) -> Negotiation:
            _reject_unknown(
                "negotiation_factory.negotiation", kw, self._KNOWN_KWARGS["negotiation"]
            )
            t = tenant or self.default_tenant
            columns = {k: v for k, v in kw.items() if k != "items"}
            columns.setdefault("pr_id", pr.id if pr else None)
            if columns["pr_id"] is None:
                raise TypeError("negotiation_factory.negotiation 要传 pr 或 pr_id")
            columns.setdefault("cooperation_mode", "寄拍")
            columns.setdefault("platform", "小红书")
            columns.setdefault("quote_amount", Decimal("500.00"))
            columns.setdefault("status", "草稿")
            tok = tenant_id_ctx.set(t.id)
            try:
                n = Negotiation(tenant_id=t.id, style_id=style.id, blogger_id=blogger.id, **columns)
                session.add(n)
                await session.flush()
                for order, (item_style, item_sku) in enumerate(kw.get("items") or []):
                    session.add(
                        NegotiationItem(
                            tenant_id=t.id,
                            negotiation_id=n.id,
                            style_id=item_style.id,
                            sku_id=item_sku.id if item_sku is not None else None,
                            sort_order=order,
                        )
                    )
                if kw.get("items"):
                    await session.flush()
                return n
            finally:
                tenant_id_ctx.reset(tok)

    return NegotiationFactory(tenant_a)


@pytest_asyncio.fixture
async def event_capture() -> AsyncIterator[Any]:
    """订阅事件总线，把 dispatch 的事件 push 到 list 供测试断言。"""
    from app.core.events import clear_handlers, subscribe

    captured: list[Any] = []

    async def _settlement_handler(event: Any, _session: Any) -> None:
        captured.append(event)

    async def _published_handler(event: Any, _session: Any) -> None:
        captured.append(event)

    async def _paid_handler(event: Any, _session: Any) -> None:
        captured.append(event)

    subscribe("SettlementRequested", _settlement_handler)
    subscribe("PromotionPublished", _published_handler)
    subscribe("SettlementPaid", _paid_handler)
    # 流程线 R6 / R7：两个必须有监听的跨模块事件，只捕获不处理（要真实链路用 cross_unit_event_bus）
    subscribe("SettlementRejected", _settlement_handler)
    subscribe("SettlementResubmitted", _settlement_handler)
    yield captured
    clear_handlers()


# ---------------------------------------------------------------------------
# U05 finance 模块 fixtures（追加）
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def attachment_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U05 attachment 测试数据工厂（shared 基础设施）。

    默认创建一个满足 ProofAttachmentValidator 6 项校验的 ready 附件。
    可通过 kwargs 覆盖任一字段以构造各类失败用例。
    """
    from app.core.attachment import Attachment
    from app.core.tenancy import tenant_id_ctx

    class AttachmentFactory:
        # attachment() 认的 kwarg；加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "attachment": frozenset(
                {
                    "id",
                    "bucket",
                    "r2_key",
                    "purpose",
                    "filename",
                    "mime_type",
                    "size_bytes",
                    "status",
                    "created_by",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def attachment(self, tenant: Any | None = None, **kw: Any) -> Attachment:
            _reject_unknown("attachment_factory.attachment", kw, self._KNOWN_KWARGS["attachment"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                att = Attachment(
                    id=kw.get("id", uuid4()),
                    tenant_id=t.id,
                    bucket=kw.get("bucket", "private"),
                    r2_key=kw.get("r2_key", f"{t.id}/settlement_proof/{uuid4().hex}/proof.jpg"),
                    purpose=kw.get("purpose", "settlement_proof"),
                    filename=kw.get("filename", "proof.jpg"),
                    mime_type=kw.get("mime_type", "image/jpeg"),
                    size_bytes=kw.get("size_bytes", 1024),
                    status=kw.get("status", "ready"),
                    created_by=kw.get("created_by"),
                )
                session.add(att)
                await session.flush()
                return att
            finally:
                tenant_id_ctx.reset(tok)

    return AttachmentFactory(tenant_a)


@pytest_asyncio.fixture
async def settlement_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U05 settlement 测试数据工厂。

    直接落 Settlement 行（绕过 listener），用于测试 review / fill_payment /
    mark_paid / extra_item / daily_summary 等下游流程。
    """
    from datetime import date as _date
    from decimal import Decimal

    from app.core.tenancy import tenant_id_ctx
    from app.modules.finance.enums import SettlementStatus
    from app.modules.finance.models import Settlement

    class SettlementFactory:
        # settlement() 认的 kwarg；加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "settlement": frozenset(
                {
                    "promotion_id",
                    "id",
                    "pr_id",
                    "settlement_no",
                    "amount",
                    "total_amount",
                    "payment_amount",
                    "payment_adjust_note",
                    "payment_date",
                    "payment_proof_attachment_id",
                    "note_title",
                    "remark",
                    "settlement_status",
                    "reviewed_by",
                    "reviewed_at",
                    "review_action",
                    "review_reason",
                    "paid_by",
                    "request_event_id",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def _ensure_promotion(
            self, *, tenant: Any, style: Any, blogger: Any, pr: Any | None
        ) -> Any:
            """创建一个满足 FK 的真实 promotion 行（settlement.promotion_id 非空 + FK）。"""
            from datetime import date as _date

            from app.modules.promotion.models import Promotion

            p = Promotion(
                id=uuid4(),
                tenant_id=tenant.id,
                style_id=style.id,
                blogger_id=blogger.id,
                pr_id=pr.id if pr else None,
                internal_code=f"DE{uuid4().hex[:12].upper()}",
                style_code_snapshot=getattr(style, "style_code", "ST000"),
                style_short_name_snapshot=(
                    getattr(style, "short_name", None) or getattr(style, "style_name", "测试款式")
                ),
                quote_amount=Decimal("500.00"),
                platform="小红书",
                cooperation_date=_date(2026, 5, 26),
                publish_status="已发布",
                recall_status="未召回",
                settlement_status="待付款",
                is_active=True,
            )
            session.add(p)
            await session.flush()
            return p

        async def settlement(
            self,
            *,
            style: Any,
            blogger: Any,
            promotion: Any | None = None,
            pr: Any | None = None,
            tenant: Any | None = None,
            **kw: Any,
        ) -> Settlement:
            _reject_unknown("settlement_factory.settlement", kw, self._KNOWN_KWARGS["settlement"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                # FK 完整性：promotion_id 非空且必须存在于 promotion 表
                if "promotion_id" not in kw:
                    if promotion is None:
                        promotion = await self._ensure_promotion(
                            tenant=t, style=style, blogger=blogger, pr=pr
                        )
                    resolved_promotion_id = promotion.id
                else:
                    resolved_promotion_id = kw["promotion_id"]

                s = Settlement(
                    id=kw.get("id", uuid4()),
                    tenant_id=t.id,
                    promotion_id=resolved_promotion_id,
                    blogger_id=blogger.id,
                    style_id=style.id,
                    pr_id=kw.get("pr_id", pr.id if pr else None),
                    settlement_no=kw.get("settlement_no", f"TES{uuid4().hex[:12]}"),
                    amount=kw.get("amount", Decimal("500.00")),
                    total_amount=kw.get("total_amount", Decimal("500.00")),
                    payment_amount=kw.get("payment_amount"),
                    payment_adjust_note=kw.get("payment_adjust_note"),
                    payment_date=kw.get("payment_date"),
                    payment_proof_attachment_id=kw.get("payment_proof_attachment_id"),
                    note_title=kw.get("note_title"),
                    remark=kw.get("remark"),
                    settlement_status=kw.get(
                        "settlement_status",
                        SettlementStatus.PENDING_REVIEW.value,
                    ),
                    reviewed_by=kw.get("reviewed_by"),
                    reviewed_at=kw.get("reviewed_at"),
                    review_action=kw.get("review_action"),
                    review_reason=kw.get("review_reason"),
                    paid_by=kw.get("paid_by"),
                    request_event_id=kw.get("request_event_id", uuid4()),
                )
                session.add(s)
                await session.flush()
                return s
            finally:
                tenant_id_ctx.reset(tok)

    _ = _date  # 保留 import（部分测试通过 kwargs 传 date）
    return SettlementFactory(tenant_a)


@pytest_asyncio.fixture
async def cross_unit_event_bus() -> AsyncIterator[Any]:
    """注册 U05 finance + U04 promotion 双向 listener（端到端跨单元事件测试用）。

    与 event_capture（只捕获不处理）不同：本 fixture 注册真实 handler，
    用于 test_e2e_review_to_paid / test_settlement_create_via_event /
    test_settlement_paid_listener 等需要真实事件链路的测试。
    """
    from app.core.events import clear_handlers
    from app.modules.finance.listeners import register as register_finance
    from app.modules.promotion.listeners import register as register_promotion

    clear_handlers()
    register_finance()
    register_promotion()
    yield
    clear_handlers()


# ---------------------------------------------------------------------------
# U06a importer 模块 fixtures（追加）
# ---------------------------------------------------------------------------

# 显式导入 importer ORM models（跨模块 FK mapper 配置完整性）
import app.modules.ai.models  # noqa: E402  (U18 ai_advice_log)
import app.modules.collect.models  # noqa: E402  (U13 采集 5 表)
import app.modules.credential.models  # noqa: E402  (U12 credential)
import app.modules.flow.models  # noqa: E402  (流程线 line_event)
import app.modules.importer.models  # noqa: E402
import app.modules.metric_config.models  # noqa: E402  (7e R7 promotion_platform_setting)
import app.modules.negotiation.models  # noqa: E402  (谈款审核)
import app.modules.product.goods_models  # noqa: E402  (goods_main/goods_style_item)
import app.modules.promotion.models  # noqa: E402  (blogger_retrospective 复盘子表)
import app.modules.report.user_preference_models  # noqa: E402  (U17 user_preference)
import app.modules.report.work_progress_models  # noqa: E402  (U14 target_planning/store_daily)
import app.modules.urge.models  # noqa: E402  (催发任务 urge_config/task/record)
import app.modules.wecom.alert_models  # noqa: E402  (U15 wecom_alert_config/log)
import app.modules.wecom.models  # noqa: F401, E402  (U07 wecom 5 表)


class FakeImportAdapter:
    """测试用导入 Adapter（不依赖真实业务表）。

    upsert 写一行到 ``brand`` 表（U02 真实租户表，受 RLS 约束），用于验证
    runner per-row 事务 + SET LOCAL + RLS 隔离。可通过 fail_on_rows 模拟行级失败。
    """

    source = "fake_source"
    target_table = "brand"

    def __init__(self, fail_on_rows: set[int] | None = None) -> None:
        self.fail_on_rows = fail_on_rows or set()
        self.parsed_rows: list[dict[str, Any]] = []

    def parse_row(self, row: dict[str, Any], mapping: Any) -> dict[str, Any]:
        # 恒等映射 + 记录 row_index（用于失败模拟）
        parsed = dict(row)
        self.parsed_rows.append(parsed)
        return parsed

    def validate(self, parsed: dict[str, Any]) -> list[str]:
        # raw_data 中 _force_fail=1 → 行校验失败
        if str(parsed.get("_force_fail", "")) == "1":
            return ["forced row failure"]
        return []

    async def upsert(
        self,
        parsed: dict[str, Any],
        *,
        session: AsyncSession,
        tenant_id: UUID,
        actor_id: UUID | None,
    ) -> tuple[UUID, bool]:
        from app.modules.product.models import Brand

        brand = Brand(
            id=uuid4(),
            tenant_id=tenant_id,
            brand_code=parsed.get("brand_code", f"FK{uuid4().hex[:8]}"),
            brand_name=parsed.get("brand_name", "fake"),
            is_active=True,
        )
        session.add(brand)
        await session.flush()
        return brand.id, True


@pytest_asyncio.fixture
async def operations_role(session: AsyncSession) -> Any:
    from sqlalchemy import select

    from app.modules.auth.models import Role

    role = (
        await session.execute(select(Role).where(Role.code == "operations"))
    ).scalar_one_or_none()
    if role is None:
        role = Role(id=uuid4(), code="operations", name="运营", is_system=True)
        session.add(role)
        await session.flush()
    return role


@pytest_asyncio.fixture
async def import_batch_factory(session: AsyncSession, tenant_a: Any) -> Any:
    """U06a import_batch 测试数据工厂。"""
    from app.core.tenancy import tenant_id_ctx
    from app.modules.importer.models import ImportBatch

    class ImportBatchFactory:
        # batch() 认的 kwarg；加 kw.get 时同步改这里
        _KNOWN_KWARGS: ClassVar[dict[str, frozenset[str]]] = {
            "batch": frozenset(
                {
                    "id",
                    "source",
                    "file_hash",
                    "original_filename",
                    "file_r2_key",
                    "file_bucket",
                    "mapping_version",
                    "status",
                    "total_rows",
                    "imported",
                    "failed",
                    "retry_count",
                    "error_summary",
                    "created_by",
                }
            ),
        }

        def __init__(self, default_tenant: Any) -> None:
            self.default_tenant = default_tenant

        async def batch(self, tenant: Any | None = None, **kw: Any) -> ImportBatch:
            _reject_unknown("import_batch_factory.batch", kw, self._KNOWN_KWARGS["batch"])
            t = tenant or self.default_tenant
            tok = tenant_id_ctx.set(t.id)
            try:
                b = ImportBatch(
                    id=kw.get("id", uuid4()),
                    tenant_id=t.id,
                    source=kw.get("source", "fake_source"),
                    file_hash=kw.get("file_hash", uuid4().hex),
                    original_filename=kw.get("original_filename", "test.csv"),
                    file_r2_key=kw.get("file_r2_key", f"imports/{t.id}/{uuid4()}/test.csv"),
                    file_bucket=kw.get("file_bucket", "private"),
                    mapping_version=kw.get("mapping_version"),
                    status=kw.get("status", "processing"),
                    total_rows=kw.get("total_rows", 0),
                    imported=kw.get("imported", 0),
                    failed=kw.get("failed", 0),
                    retry_count=kw.get("retry_count", 0),
                    error_summary=kw.get("error_summary"),
                    created_by=kw.get("created_by"),
                )
                session.add(b)
                await session.flush()
                return b
            finally:
                tenant_id_ctx.reset(tok)

    return ImportBatchFactory(tenant_a)


# ---------------------------------------------------------------------------
# 流程线（设计 9.2）：七个真实角色账号
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowUsers:
    """``flow_users`` 的返回值：同一租户下七个账号（pr2 = 另一个 PR）。"""

    tenant: Any
    pr: Any
    pr2: Any
    pr_manager: Any
    admin: Any
    finance: Any
    operations: Any
    warehouse: Any


@pytest_asyncio.fixture
async def flow_users(session: AsyncSession, tenant_a: Any, factory: Any) -> FlowUsers:
    """pr / pr2 / pr_manager / admin / finance / operations / warehouse 七个账号。

    角色一律取迁移 seed 的真实角色（按 code 读 role 表），缺了直接失败、不现造：
    现造的角色没有 role_permission，权限是空的，测出来的东西不算数。
    """
    from sqlalchemy import select

    from app.modules.auth.models import Role
    from app.modules.auth.service import AuthService

    codes = ("pr", "pr_manager", "admin", "finance", "operations", "warehouse")
    rows = (await session.execute(select(Role).where(Role.code.in_(codes)))).scalars().all()
    roles = {r.code: r for r in rows}
    missing = sorted(set(codes) - set(roles))
    if missing:
        pytest.fail(f"迁移 seed 缺角色: {', '.join(missing)}")

    users = FlowUsers(
        tenant=tenant_a,
        pr=await factory.user(tenant_a, roles=[roles["pr"]]),
        pr2=await factory.user(tenant_a, roles=[roles["pr"]]),
        pr_manager=await factory.user(tenant_a, roles=[roles["pr_manager"]]),
        admin=await factory.user(tenant_a, roles=[roles["admin"]]),
        finance=await factory.user(tenant_a, roles=[roles["finance"]]),
        operations=await factory.user(tenant_a, roles=[roles["operations"]]),
        warehouse=await factory.user(tenant_a, roles=[roles["warehouse"]]),
    )
    # 证明拿到的是真实 PR 角色：持 promotion.*:*，不持 *
    pr_perms = await AuthService(session).load_effective_permissions(users.pr.id)
    assert (
        "promotion.*:*" in pr_perms.scopes and "*" not in pr_perms.scopes
    ), "flow_users.pr 不是真实 PR 角色"
    return users
