"""U04 Promotion CRUD 集成测试（EP05-S02 / S03 / S04 / S05）。

覆盖：
- 创建推广 + 自动 internal_code 生成
- 字段快照（style_code / style_short_name / quote_amount）
- 重复检测（同 PR 进行中合作阻断，返回已有单标识）
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.tenancy import tenant_id_ctx
from app.modules.flow.exceptions import FlowGateMissingError
from app.modules.promotion.enums import (
    CooperationMode,
    RejectReasonCategory,
    ReviewAction,
)
from app.modules.promotion.exceptions import (
    CooperationModeImmutableError,
    InvalidBloggerReferenceError,
    InvalidGoodsReferenceError,
    InvalidStyleReferenceError,
    PromotionNotFoundError,
)
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import (
    PromotionCreate,
    PromotionListFilters,
    PromotionPublishRequest,
    PromotionRecallStartRequest,
    PromotionReturnWaybillRequest,
    PromotionReviewRequest,
    PromotionUpdate,
)
from app.modules.promotion.service import PromotionService
from app.modules.promotion.urge_calculator import get_today


@pytest.mark.integration
@pytest.mark.asyncio
class TestCreatePromotion:
    async def test_create_basic_with_blogger_quote_snapshot(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """EP05-S02: 创建推广，blogger.quote 自动快照为 quote_amount."""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(short_name="测试简称")
            blogger = await blogger_factory.blogger(quote=Decimal("888.00"))
            svc = PromotionService(session)
            response = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 5, 26),
                ),
                user,
            )
            assert response.style_code_snapshot == style.style_code
            assert response.style_short_name_snapshot == "测试简称"
            assert response.quote_amount == Decimal("888.00")
            assert response.publish_status == "未发布"
            assert response.recall_status == "未召回"
            assert response.settlement_status == "未核查"
            assert response.is_active is True
            # internal_code 格式：<前缀><yyMMdd><0001>
            # 直接补录的新单按实际合作日期编号，不改真实创建时间。
            assert response.internal_code.endswith("0001")
            assert "260526" in response.internal_code
            assert response.cooperation_date == date(2026, 5, 26)
        finally:
            tenant_id_ctx.reset(token)

    async def test_create_with_short_name_fallback(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """EP05-S03: short_name 为 None 时 fallback 用 style_name."""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_name="完整款名", short_name=None)
            blogger = await blogger_factory.blogger()
            svc = PromotionService(session)
            response = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 5, 26),
                ),
                user,
            )
            assert response.style_short_name_snapshot == "完整款名"
        finally:
            tenant_id_ctx.reset(token)

    async def test_create_with_explicit_quote_amount_override(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """PR 显式传 quote_amount 优先于 blogger.quote."""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style()
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            svc = PromotionService(session)
            response = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 5, 26),
                    quote_amount=Decimal("999.00"),
                ),
                user,
            )
            assert response.quote_amount == Decimal("999.00")
        finally:
            tenant_id_ctx.reset(token)

    async def test_create_with_nonexistent_style(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        blogger_factory: Any,
    ) -> None:
        from uuid import uuid4

        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            blogger = await blogger_factory.blogger()
            svc = PromotionService(session)
            with pytest.raises(InvalidStyleReferenceError):
                await svc.create_promotion(
                    PromotionCreate(
                        cooperation_mode=CooperationMode.GIFT,
                        style_id=uuid4(),
                        blogger_id=blogger.id,
                        platform="小红书",
                        cooperation_date=date(2026, 5, 26),
                    ),
                    user,
                )
        finally:
            tenant_id_ctx.reset(token)

    async def test_create_with_nonexistent_blogger(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
    ) -> None:
        from uuid import uuid4

        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style()
            svc = PromotionService(session)
            with pytest.raises(InvalidBloggerReferenceError):
                await svc.create_promotion(
                    PromotionCreate(
                        cooperation_mode=CooperationMode.GIFT,
                        style_id=style.id,
                        blogger_id=uuid4(),
                        platform="小红书",
                        cooperation_date=date(2026, 5, 26),
                    ),
                    user,
                )
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestGoodsAttribution:
    """商品归属：决定这笔推广费算给哪个商品的投产比。"""

    @staticmethod
    async def _goods(
        session: AsyncSession, tenant: Any, *styles: Any, code: str, is_suit: bool = False
    ) -> Any:
        from app.modules.product.goods_models import GoodsMain, GoodsStyleItem

        goods = GoodsMain(
            tenant_id=tenant.id,
            goods_code=code,
            goods_title=code,
            is_suit=is_suit,
        )
        session.add(goods)
        await session.flush()
        for idx, style in enumerate(styles):
            session.add(
                GoodsStyleItem(
                    tenant_id=tenant.id,
                    goods_main_id=goods.id,
                    style_id=style.id,
                    sort_order=idx,
                )
            )
        await session.flush()
        return goods

    async def test_auto_resolves_main_goods_when_not_given(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """不传归属时取主商品（非套装优先），保证旧客户端与 Excel 导入行为不变。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="GA_AUTO")
            partner = await product_factory.style(style_code="GA_PARTNER")
            solo = await self._goods(session, tenant_a, style, code="GA-SOLO")
            await self._goods(session, tenant_a, style, partner, code="GA-SUIT", is_suit=True)
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 6, 20),
                ),
                user,
            )
            assert resp.goods_main_id == solo.id
            assert resp.goods_code == "GA-SOLO"
            assert resp.goods_is_suit is False
        finally:
            tenant_id_ctx.reset(token)

    async def test_explicit_goods_is_kept(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="GA_EXP")
            partner = await product_factory.style(style_code="GA_EXP_P")
            await self._goods(session, tenant_a, style, code="GA-EXP-SOLO")
            suit = await self._goods(
                session, tenant_a, style, partner, code="GA-EXP-SUIT", is_suit=True
            )
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    goods_main_id=suit.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 6, 20),
                ),
                user,
            )
            assert resp.goods_main_id == suit.id
            assert resp.goods_is_suit is True
        finally:
            tenant_id_ctx.reset(token)

    async def test_goods_not_containing_style_rejected(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """不能把推广挂到不含该款式的商品上。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="GA_BAD")
            other = await product_factory.style(style_code="GA_OTHER")
            await self._goods(session, tenant_a, style, code="GA-BAD-OWN")
            unrelated = await self._goods(session, tenant_a, other, code="GA-UNRELATED")
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            with pytest.raises(InvalidGoodsReferenceError):
                await PromotionService(session).create_promotion(
                    PromotionCreate(
                        cooperation_mode=CooperationMode.GIFT,
                        style_id=style.id,
                        goods_main_id=unrelated.id,
                        blogger_id=blogger.id,
                        platform="小红书",
                        cooperation_date=date(2026, 6, 20),
                    ),
                    user,
                )
        finally:
            tenant_id_ctx.reset(token)

    async def test_update_goods_attribution(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """归属可改 —— 录错或套装后建都要能修，改完投产报表跟着变。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="GA_UPD")
            partner = await product_factory.style(style_code="GA_UPD_P")
            solo = await self._goods(session, tenant_a, style, code="GA-UPD-SOLO")
            suit = await self._goods(
                session, tenant_a, style, partner, code="GA-UPD-SUIT", is_suit=True
            )
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 6, 20),
                ),
                user,
            )
            assert created.goods_main_id == solo.id

            updated = await svc.update_promotion(
                created.id, PromotionUpdate(goods_main_id=suit.id), user
            )
            assert updated.goods_main_id == suit.id
            assert updated.goods_code == "GA-UPD-SUIT"
            assert updated.goods_is_suit is True

            with pytest.raises(InvalidGoodsReferenceError):
                other = await product_factory.style(style_code="GA_UPD_X")
                unrelated = await self._goods(session, tenant_a, other, code="GA-UPD-X")
                await svc.update_promotion(
                    created.id, PromotionUpdate(goods_main_id=unrelated.id), user
                )
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestDuplicateGuard:
    async def test_duplicate_is_blocked_with_existing_record(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        promotion_factory: Any,
    ) -> None:
        """同 PR、同款和同博主的进行中合作必须阻断，提供原单且不暴露金额。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style()
            blogger = await blogger_factory.blogger()

            # 已存在 1 条活跃推广
            existing = await promotion_factory.promotion(style=style, blogger=blogger, pr=user)

            svc = PromotionService(session)
            with pytest.raises(AppException) as exc:
                await svc.create_promotion(
                    PromotionCreate(
                        cooperation_mode=CooperationMode.GIFT,
                        style_id=style.id,
                        blogger_id=blogger.id,
                        platform="小红书",
                        cooperation_date=date(2026, 5, 27),
                    ),
                    user,
                )
            assert (exc.value.code, exc.value.status_code) == ("COOPERATION_DUPLICATE", 409)
            assert exc.value.details == {
                "kind": "promotion",
                "id": str(existing.id),
                "status": existing.publish_status,
                "created_at": existing.created_at.isoformat(),
                "line_id": str(existing.line_id),
            }
            assert (
                await session.scalar(
                    sa_text(
                        "SELECT count(*) FROM promotion WHERE tenant_id=:tid AND style_id=:sid AND blogger_id=:bid"
                    ),
                    {"tid": tenant_a.id, "sid": style.id, "bid": blogger.id},
                )
                == 1
            )

        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestSequenceGeneration:
    async def test_sequence_increments_per_day(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """同租户同 cooperation_date 序号递增 0001 → 0002."""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style()
            blogger = await blogger_factory.blogger()
            svc = PromotionService(session)

            r1 = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 5, 26),
                ),
                user,
            )
            second_style = await product_factory.style()
            r2 = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=second_style.id,
                    blogger_id=blogger.id,
                    platform="抖音",
                    cooperation_date=date(2026, 5, 26),
                ),
                user,
            )
            assert r1.internal_code.endswith("0001")
            assert r2.internal_code.endswith("0002")
        finally:
            tenant_id_ctx.reset(token)

    async def test_sequence_resets_per_date(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style()
            blogger = await blogger_factory.blogger()
            svc = PromotionService(session)

            # 按日期分别计数；未传合作日期的 HTTP 建单仍然使用今天。
            seq_day1_first = await svc._repo.next_internal_sequence(
                tenant_id=tenant_a.id, date_key=date(2026, 5, 26)
            )
            seq_day1_second = await svc._repo.next_internal_sequence(
                tenant_id=tenant_a.id, date_key=date(2026, 5, 26)
            )
            seq_day2_first = await svc._repo.next_internal_sequence(
                tenant_id=tenant_a.id, date_key=date(2026, 5, 27)
            )
            assert seq_day1_first == 1
            assert seq_day1_second == 2
            assert seq_day2_first == 1, "换一天应该重新从 1 开始"

            # 同一天建两单则递增
            r1 = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                ),
                user,
            )
            second_style = await product_factory.style()
            r2 = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=second_style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                ),
                user,
            )
            assert r1.cooperation_date == r2.cooperation_date == get_today()
            assert int(r2.internal_code[-4:]) == int(r1.internal_code[-4:]) + 1
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestUpdatePromotion:
    async def test_update_quote_amount(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        pr_manager_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        promotion_factory: Any,
    ) -> None:
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            # 流程线 PR-5 起服务费入矩阵：PR 只读，主管改（PR 被拒见 test_promotion_patch_groups）
            user = await factory.user(tenant_a, roles=[pr_manager_role])
            style = await product_factory.style()
            blogger = await blogger_factory.blogger()
            promotion = await promotion_factory.promotion(
                style=style,
                blogger=blogger,
                pr=user,
                quote_amount=Decimal("100.00"),
            )
            svc = PromotionService(session)
            response = await svc.update_promotion(
                promotion.id,
                PromotionUpdate(quote_amount=Decimal("300.00")),
                user,
            )
            assert response.quote_amount == Decimal("300.00")
        finally:
            tenant_id_ctx.reset(token)

    async def test_update_nonexistent(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
    ) -> None:
        from uuid import uuid4

        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            svc = PromotionService(session)
            with pytest.raises(PromotionNotFoundError):
                await svc.update_promotion(
                    uuid4(),
                    PromotionUpdate(remark="x"),
                    user,
                )
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestShipStatusFilter:
    """推广列表的「发货」筛选（流程线 7.3 ``ship_status``；替代 060 前按 source_extra 打单地址 / 发货单号的
    ``has_print_address`` / ``has_waybill``）。筛选落在服务端（原「仓库打单页每次加载都很慢」的回归）。

    ``待发货`` 只算阶段「待推送仓库」那批：被取消的待发货单归「已完结 · 不合作」，不在待推送队列里。
    """

    async def _seed(
        self,
        *,
        factory: Any,
        tenant_a: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        promotion_factory: Any,
    ) -> Any:
        user = await factory.user(tenant_a, roles=[admin_role])
        style = await product_factory.style()
        blogger = await blogger_factory.blogger()
        # internal_code → 工厂参数
        specs: dict[str, dict[str, Any]] = {
            "WH_TO_PUSH": {"ship_status": "待发货"},
            "WH_PENDING": {"ship_status": "待打单", "receiver_address": "浙江省杭州市某路 1 号"},
            "WH_DONE": {"ship_status": "已发货", "ship_waybill": "SF123456"},
            "WH_HISTORY": {},  # 历史单（发货为空）
            # 被取消的待发货单：发货仍是待发货，但阶段 = 已完结 · 不合作
            "WH_CANCELLED": {"ship_status": "待发货", "publish_status": "已取消"},
        }
        for code, kw in specs.items():
            await promotion_factory.promotion(
                style=style, blogger=blogger, pr=user, internal_code=code, **kw
            )
        return user

    @pytest.mark.parametrize(
        ("ship_status", "expected"),
        [
            ("待发货", {"WH_TO_PUSH"}),
            ("待打单", {"WH_PENDING"}),
            ("已发货", {"WH_DONE"}),
            ("none", {"WH_HISTORY"}),
        ],
    )
    async def test_ship_status_buckets(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        promotion_factory: Any,
        ship_status: str,
        expected: set[str],
    ) -> None:
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await self._seed(
                factory=factory,
                tenant_a=tenant_a,
                admin_role=admin_role,
                product_factory=product_factory,
                blogger_factory=blogger_factory,
                promotion_factory=promotion_factory,
            )
            page = await PromotionService(session).list_promotions(
                filters=PromotionListFilters(ship_status=ship_status),
                page=1,
                page_size=50,
                user=user,
            )
            assert {p.internal_code for p in page.items} == expected
            assert page.total == len(expected)
        finally:
            tenant_id_ctx.reset(token)

    async def test_old_params_removed_and_value_checked(self) -> None:
        """``has_print_address`` / ``has_waybill`` 删掉（JSONB 键 060 已搬走）；``ship_status`` 只认 4 个值。"""
        from pydantic import ValidationError as PydanticValidationError

        assert not {"has_print_address", "has_waybill"} & set(PromotionListFilters.model_fields)
        with pytest.raises(PydanticValidationError):
            PromotionListFilters(ship_status="待推送")

    async def test_filters_absent_returns_everything(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        promotion_factory: Any,
    ) -> None:
        """不传发货筛选时行为不变（其它页面不受影响）。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await self._seed(
                factory=factory,
                tenant_a=tenant_a,
                admin_role=admin_role,
                product_factory=product_factory,
                blogger_factory=blogger_factory,
                promotion_factory=promotion_factory,
            )
            svc = PromotionService(session)
            page = await svc.list_promotions(
                filters=PromotionListFilters(),
                page=1,
                page_size=50,
                user=user,
            )
            assert page.total == 5
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
class TestCooperationMode:
    """合作模式的成本口径与不可变约束（PRD V1.4 模块二）。

    PRD 反复强调这几条「后端必须强制，不可只靠前端」，所以这里全部用「前端传了错的值」
    的方式测 —— 传进去的数字必须被后端改掉，而不是被接受。
    """

    @staticmethod
    async def _goods_with_cost(
        session: AsyncSession,
        tenant: Any,
        *pairs: tuple[Any, Decimal | None],
        code: str,
        is_suit: bool = False,
    ) -> Any:
        """建一个商品，成员款式带单件货品成本。"""
        from app.modules.product.goods_models import GoodsMain, GoodsStyleItem

        goods = GoodsMain(
            tenant_id=tenant.id,
            goods_code=code,
            goods_title=code,
            is_suit=is_suit,
        )
        session.add(goods)
        await session.flush()
        for idx, (style, cost) in enumerate(pairs):
            session.add(
                GoodsStyleItem(
                    tenant_id=tenant.id,
                    goods_main_id=goods.id,
                    style_id=style.id,
                    single_goods_cost=cost,
                    sort_order=idx,
                )
            )
        await session.flush()
        return goods

    async def test_consignment_forces_sample_cost_to_zero(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """寄拍：衣服要寄回，样品成本恒为 0，即使商品成员填了成本。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_CONSIGN")
            await self._goods_with_cost(
                session, tenant_a, (style, Decimal("200.00")), code="CM-CONSIGN"
            )
            blogger = await blogger_factory.blogger(quote=Decimal("500.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.CONSIGNMENT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 1),
                ),
                user,
            )
            assert resp.cooperation_mode == "寄拍"
            assert resp.cost_snapshot == Decimal("0.00")
            assert resp.quote_amount == Decimal("500.00")
            # 站外推广成本 = 服务费 + 0 + 无运费
            assert resp.total_promo_cost == Decimal("500.00")
        finally:
            tenant_id_ctx.reset(token)

    async def test_gift_takes_sum_of_member_costs(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """送拍：样品成本 = 商品启用成员的单件货品成本之和（套装就是整套的钱）。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            top = await product_factory.style(style_code="CM_GIFT_TOP")
            skirt = await product_factory.style(style_code="CM_GIFT_SKIRT")
            goods = await self._goods_with_cost(
                session,
                tenant_a,
                (top, Decimal("72.50")),
                (skirt, Decimal("38.00")),
                code="CM-GIFT-SUIT",
                is_suit=True,
            )
            blogger = await blogger_factory.blogger(quote=Decimal("300.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=top.id,
                    goods_main_id=goods.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 2),
                ),
                user,
            )
            assert resp.cost_snapshot == Decimal("110.50")
            assert resp.quote_amount == Decimal("300.00")
            assert resp.total_promo_cost == Decimal("410.50")
        finally:
            tenant_id_ctx.reset(token)

    async def test_barter_forces_quote_to_zero(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """置换：以货换推广，博主服务费恒为 0，但样品成本照算。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_BARTER")
            await self._goods_with_cost(
                session, tenant_a, (style, Decimal("88.00")), code="CM-BARTER"
            )
            blogger = await blogger_factory.blogger(quote=Decimal("600.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.BARTER,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 3),
                    quote_amount=Decimal("600.00"),  # 前端硬塞一个报价，必须被压回 0
                ),
                user,
            )
            assert resp.quote_amount == Decimal("0.00")
            assert resp.cost_snapshot == Decimal("88.00")
            assert resp.total_promo_cost == Decimal("88.00")
        finally:
            tenant_id_ctx.reset(token)

    async def test_return_shipping_fee_counts_into_total(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """寄回运费计入站外推广成本；寄拍场景下它是唯一的非服务费成本。

        total_promo_cost 是数据库生成列，这里顺带验证它会跟着 PATCH 自动重算。
        """
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_FEE")
            await self._goods_with_cost(
                session, tenant_a, (style, Decimal("150.00")), code="CM-FEE"
            )
            blogger = await blogger_factory.blogger(quote=Decimal("400.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.CONSIGNMENT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 4),
                ),
                user,
            )
            assert created.total_promo_cost == Decimal("400.00")

            # 首版寄回运费属于召回信息：先准备已发货单，再进入合法的召回阶段。
            promotion = await session.get(Promotion, created.id)
            assert promotion is not None
            promotion.ship_status = "已发货"
            await session.flush()
            await svc.start_recall(
                created.id, PromotionRecallStartRequest(recall_reason="寄拍召回"), user
            )

            updated = await svc.update_promotion(
                created.id,
                PromotionUpdate(return_shipping_fee=Decimal("12.50")),
                user,
            )
            assert updated.return_shipping_fee == Decimal("12.50")
            # 400 服务费 + 0 样品成本（寄拍）+ 12.50 运费
            assert updated.total_promo_cost == Decimal("412.50")
        finally:
            tenant_id_ctx.reset(token)

    async def test_mode_cannot_be_changed_once_set(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """单据生成后合作模式锁死 —— 改它等于改成本口径，历史报表会对不上。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_LOCK")
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 5),
                ),
                user,
            )
            with pytest.raises(CooperationModeImmutableError):
                await svc.update_promotion(
                    created.id,
                    PromotionUpdate(cooperation_mode=CooperationMode.BARTER),
                    user,
                )
            # 传同一个值不算修改，不该报错
            same = await svc.update_promotion(
                created.id,
                PromotionUpdate(cooperation_mode=CooperationMode.GIFT),
                user,
            )
            assert same.cooperation_mode == "送拍"
        finally:
            tenant_id_ctx.reset(token)

    async def test_legacy_null_mode_can_be_filled_once(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """历史导入数据没有合作模式，允许补一次，补完即锁。

        生产上有 5154 条这样的记录（Excel 导入的「未发布」老单）。
        """
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_LEGACY")
            blogger = await blogger_factory.blogger(quote=Decimal("250.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 6),
                ),
                user,
            )
            # 人为还原成历史数据的样子
            promotion = await svc._repo.get_by_id(created.id)
            assert promotion is not None
            promotion.cooperation_mode = None
            await session.flush()

            filled = await svc.update_promotion(
                created.id,
                PromotionUpdate(cooperation_mode=CooperationMode.BARTER),
                user,
            )
            assert filled.cooperation_mode == "置换"
            # 补成置换，服务费被归零
            assert filled.quote_amount == Decimal("0.00")

            with pytest.raises(CooperationModeImmutableError):
                await svc.update_promotion(
                    created.id,
                    PromotionUpdate(cooperation_mode=CooperationMode.GIFT),
                    user,
                )
        finally:
            tenant_id_ctx.reset(token)

    async def test_patching_quote_on_barter_is_forced_back_to_zero(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """置换单事后 PATCH 一个报价，仍然被压回 0 —— 强制规则不只在建单时生效。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_PATCH")
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.BARTER,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 7),
                ),
                user,
            )
            assert created.quote_amount == Decimal("0.00")

            updated = await svc.update_promotion(
                created.id,
                PromotionUpdate(quote_amount=Decimal("999.00")),
                user,
            )
            assert updated.quote_amount == Decimal("0.00")
        finally:
            tenant_id_ctx.reset(token)

    async def test_gift_sample_cost_can_be_manually_adjusted(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """送拍的样品成本 PRD 允许 PR 手动微调，更新时不能被汇总值重新覆盖。

        这是 _enforce_mode_costs 与 _resolve_mode_costs 分开的原因：前者只压两个恒为 0
        的字段，不去重算可人工调整的部分。
        """
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="CM_ADJUST")
            await self._goods_with_cost(
                session, tenant_a, (style, Decimal("100.00")), code="CM-ADJUST"
            )
            blogger = await blogger_factory.blogger(quote=Decimal("200.00"))
            svc = PromotionService(session)
            created = await svc.create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2026, 7, 8),
                ),
                user,
            )
            assert created.cost_snapshot == Decimal("100.00")

            # 尾货拼单，实际只按 60 核算
            adjusted = await svc.update_promotion(
                created.id,
                PromotionUpdate(remark="尾货，按 60 核算"),
                user,
            )
            assert adjusted.cost_snapshot == Decimal("100.00")

            promotion = await svc._repo.get_by_id(created.id)
            assert promotion is not None
            promotion.cost_snapshot = Decimal("60.00")
            await session.flush()

            # 再次更新别的字段，手调过的成本不该被汇总值冲掉
            again = await svc.update_promotion(
                created.id,
                PromotionUpdate(note_title="标题改一下"),
                user,
            )
            assert again.cost_snapshot == Decimal("60.00")
            assert again.total_promo_cost == Decimal("260.00")
        finally:
            tenant_id_ctx.reset(token)


@pytest.mark.integration
@pytest.mark.asyncio
async def _attach_brand_comment(
    session: AsyncSession, *, tenant_id: Any, promotion_id: Any
) -> None:
    """给推广单挂一张品牌词评论截图（PRD 改动 5 的 publish 前提）。

    直接插 attachment 行不走 R2：调用方要测的是发布之后的流程，不是上传本身。
    """
    from uuid import uuid4 as _uuid4

    from sqlalchemy import text as _text

    att_id = _uuid4()
    await session.execute(
        _text(
            "INSERT INTO attachment (id, tenant_id, bucket, r2_key, purpose, filename, "
            "mime_type, size_bytes, status, created_at, updated_at) "
            "VALUES (:id, :t, 'private', :key, 'brand_comment_screenshot', 'bc.png', "
            "'image/png', 128, 'ready', NOW(), NOW())"
        ),
        {"id": att_id, "t": tenant_id, "key": f"{tenant_id}/bc/{att_id}.png"},
    )
    await session.execute(
        _text("UPDATE promotion SET brand_comment_attachment_id = :a WHERE id = :p"),
        {"a": att_id, "p": promotion_id},
    )
    await session.flush()


async def _attach_payment_qr(session: AsyncSession, *, tenant_id: Any, promotion_id: Any) -> None:
    """给推广单挂收款码（流程线 R2 ⑤：应付 > 0 审核通过要有）。直接插 attachment 行，经 ORM 绑上。"""
    from uuid import uuid4 as _uuid4

    from sqlalchemy import text as _text

    from app.modules.promotion.models import Promotion

    att_id = _uuid4()
    await session.execute(
        _text(
            "INSERT INTO attachment (id, tenant_id, bucket, r2_key, purpose, filename, "
            "mime_type, size_bytes, status, created_at, updated_at) "
            "VALUES (:id, :t, 'private', :key, 'promotion_payment_qr', 'qr.png', "
            "'image/png', 128, 'ready', NOW(), NOW())"
        ),
        {"id": att_id, "t": tenant_id, "key": f"{tenant_id}/qr/{att_id}.png"},
    )
    promotion = await session.get(Promotion, promotion_id)
    assert promotion is not None
    promotion.payment_qr_attachment_id = att_id
    await session.flush()


class TestThreeModeReviewFlow:
    """审核通过后的三个出口（PRD V1.4 模块二）。

    PRD 把这三条列为「后端必须分支判断，不可只靠前端」，所以每条都从 service 层验，
    不走 HTTP —— 要证明的是绕过前端也挡得住。
    """

    @staticmethod
    async def _published(
        session: AsyncSession,
        tenant: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        *,
        mode: CooperationMode,
        code: str,
    ) -> tuple[Any, Any, Any]:
        """建一条已发布、已推进到待核查的推广单，返回 (service, promotion, reviewer)。

        注意要两个用户：建单的 PR 和审核的主管。自审会被 SelfReviewForbiddenError 挡掉。
        """
        pr_user = await factory.user(tenant, roles=[admin_role])
        reviewer = await factory.user(tenant, roles=[admin_role])
        style = await product_factory.style(style_code=code)
        blogger = await blogger_factory.blogger(quote=Decimal("300.00"))
        svc = PromotionService(session)
        created = await svc.create_promotion(
            PromotionCreate(
                cooperation_mode=mode,
                style_id=style.id,
                blogger_id=blogger.id,
                platform="小红书",
            ),
            pr_user,
        )
        # PRD 改动 5：publish 要求品牌词评论截图。直接插 attachment 行满足 FK ——
        # 这里要测的是审核分支，不是上传流程。
        await _attach_brand_comment(session, tenant_id=tenant.id, promotion_id=created.id)
        published = await svc.publish(
            created.id,
            PromotionPublishRequest(
                publish_url="https://www.xiaohongshu.com/explore/abc",
                actual_publish_date=date(2026, 7, 20),
            ),
            pr_user,
        )
        assert published.settlement_status == "待核查"
        await _attach_payment_qr(session, tenant_id=tenant.id, promotion_id=created.id)
        return svc, published, reviewer

    async def test_consignment_blocked_without_return_waybill(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """寄拍缺寄回单号和运费时不能提交财务，并完整提示两个缺项。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            svc, promo, reviewer = await self._published(
                session,
                tenant_a,
                factory,
                admin_role,
                product_factory,
                blogger_factory,
                mode=CooperationMode.CONSIGNMENT,
                code="FLOW_CONSIGN",
            )
            # 流程线 PR-6：寄回单号是推广审核的 ★ 卡点（与收款码一起报 FLOW_GATE_MISSING）
            with pytest.raises(FlowGateMissingError) as exc:
                await svc.review(
                    promo.id,
                    PromotionReviewRequest(action=ReviewAction.APPROVE),
                    reviewer,
                )
            assert [m["key"] for m in exc.value.details["missing"]] == [
                "return_waybill",
                "return_shipping_fee",
            ]
            # 状态没有被推进
            still = await svc._repo.get_by_id(promo.id)
            assert still is not None
            assert still.settlement_status == "待核查"
        finally:
            tenant_id_ctx.reset(token)

    async def test_consignment_passes_after_waybill_and_zero_fee_recorded(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        cross_unit_event_bus: Any,
    ) -> None:
        """补上寄回单号并明确记录无运费后，寄拍能过审并进入待财务付款。

        需要 cross_unit_event_bus：走待付款的路径会发 SettlementRequested，
        那是强一致事件，没有 listener 会直接抛错。
        """
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            svc, promo, reviewer = await self._published(
                session,
                tenant_a,
                factory,
                admin_role,
                product_factory,
                blogger_factory,
                mode=CooperationMode.CONSIGNMENT,
                code="FLOW_CONSIGN_OK",
            )
            with_waybill = await svc.set_return_waybill(
                promo.id,
                PromotionReturnWaybillRequest(
                    return_waybill="SF1234567890",
                    return_shipping_fee=Decimal("0.00"),
                    return_shipping_payer="博主垫付",
                ),
                reviewer,
            )
            assert with_waybill.return_waybill == "SF1234567890"
            assert with_waybill.return_shipping_fee == Decimal("0.00")

            reviewed = await svc.review(
                promo.id,
                PromotionReviewRequest(action=ReviewAction.APPROVE),
                reviewer,
            )
            assert reviewed.settlement_status == "待付款"
        finally:
            tenant_id_ctx.reset(token)

    async def test_gift_goes_straight_to_pending_payment(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        cross_unit_event_bus: Any,
    ) -> None:
        """送拍不要寄回单号，审核通过直接待付款。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            svc, promo, reviewer = await self._published(
                session,
                tenant_a,
                factory,
                admin_role,
                product_factory,
                blogger_factory,
                mode=CooperationMode.GIFT,
                code="FLOW_GIFT",
            )
            reviewed = await svc.review(
                promo.id,
                PromotionReviewRequest(action=ReviewAction.APPROVE),
                reviewer,
            )
            assert reviewed.settlement_status == "待付款"
            assert reviewed.return_waybill is None
        finally:
            tenant_id_ctx.reset(token)

    async def test_barter_jumps_to_settled_without_settlement(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        cross_unit_event_bus: Any,
    ) -> None:
        """置换审核通过直接到已结款（R3），且**不建结款单**。

        PRD：置换没有博主服务费，跳过待财务付款、财务付款、PR 通知博主整套流程。
        发 SettlementRequested 会让 finance 多出一张金额 0 的单子，所以这里连事件都不发。

        刻意带上 cross_unit_event_bus：finance 的 listener 是注册好的，所以「没有结款单」
        证明的是我们没发事件，而不是没人接。
        """
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            svc, promo, reviewer = await self._published(
                session,
                tenant_a,
                factory,
                admin_role,
                product_factory,
                blogger_factory,
                mode=CooperationMode.BARTER,
                code="FLOW_BARTER",
            )
            reviewed = await svc.review(
                promo.id,
                PromotionReviewRequest(action=ReviewAction.APPROVE),
                reviewer,
            )
            assert reviewed.settlement_status == "已结款"
            # 置换的服务费本来就是 0
            assert reviewed.quote_amount == Decimal("0.00")

            settlements = (
                await session.execute(
                    sa_text("SELECT COUNT(*) FROM settlement WHERE promotion_id = :pid"),
                    {"pid": promo.id},
                )
            ).scalar_one()
            assert settlements == 0, "置换不应该产生结款单"
        finally:
            tenant_id_ctx.reset(token)

    async def test_reject_requires_reason_category(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
    ) -> None:
        """驳回必须选原因分类（PRD 改动 5 三选一），光给文字不够。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            svc, promo, reviewer = await self._published(
                session,
                tenant_a,
                factory,
                admin_role,
                product_factory,
                blogger_factory,
                mode=CooperationMode.GIFT,
                code="FLOW_REJECT",
            )
            # schema 层就该挡住「只给文字不给分类」
            with pytest.raises(PydanticValidationError):
                PromotionReviewRequest(action=ReviewAction.REJECT, review_reason="笔记迟了一周")

            rejected = await svc.review(
                promo.id,
                PromotionReviewRequest(
                    action=ReviewAction.REJECT,
                    review_reason="笔记迟了一周",
                    review_reason_category=RejectReasonCategory.LATE_PUBLISH,
                ),
                reviewer,
            )
            assert rejected.settlement_status == "已驳回"
            assert rejected.review_reason_category == "延迟发文"
        finally:
            tenant_id_ctx.reset(token)

    @pytest.mark.parametrize("reviewed_copy", [False, True])
    async def test_historical_cooperation_date_only_for_direct_creation(
        self,
        session: AsyncSession,
        tenant_a: Any,
        factory: Any,
        admin_role: Any,
        product_factory: Any,
        blogger_factory: Any,
        reviewed_copy: bool,
    ) -> None:
        """直接补录采用历史日期，谈款定稿保持今天；审计时间不回填。"""
        token = tenant_id_ctx.set(tenant_a.id)
        try:
            user = await factory.user(tenant_a, roles=[admin_role])
            style = await product_factory.style(style_code="FLOW_DATE")
            blogger = await blogger_factory.blogger(quote=Decimal("100.00"))
            resp = await PromotionService(session).create_promotion(
                PromotionCreate(
                    cooperation_mode=CooperationMode.GIFT,
                    style_id=style.id,
                    blogger_id=blogger.id,
                    platform="小红书",
                    cooperation_date=date(2020, 1, 1),
                ),
                user,
                reviewed_negotiation_copy=reviewed_copy,
            )
            expected = get_today() if reviewed_copy else date(2020, 1, 1)
            assert resp.cooperation_date == expected
            assert resp.internal_code.endswith("0001") or resp.internal_code[-4:].isdigit()
            assert expected.strftime("%y%m%d") in resp.internal_code
            assert resp.created_at.year != 2020
            assert resp.reviewed_at is None
        finally:
            tenant_id_ctx.reset(token)
