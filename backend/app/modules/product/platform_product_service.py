"""U10b PlatformProductService（平台商品映射 CRUD + 反查；改报表口径字段时清汇总覆盖）。"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditService
from app.core.exceptions import DuplicateResourceError, ResourceNotFoundError, ValidationError
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.goods_schemas import goods_display_name
from app.modules.product.models import Sku, Style
from app.modules.product.platform_product_models import PlatformProduct, PlatformProductGoods
from app.modules.product.platform_product_schemas import (
    PlatformProductCreate,
    PlatformProductResponse,
    PlatformProductUpdate,
)
from app.modules.report.exceptions import SummaryRefreshBusyError
from app.modules.report.summary_invalidation import invalidate_summary_coverage


class PlatformProductConflictError(DuplicateResourceError):
    code = "PLATFORM_PRODUCT_CONFLICT"
    status_code = 409


class PlatformProductNotFoundError(ResourceNotFoundError):
    code = "PLATFORM_PRODUCT_NOT_FOUND"


def _report_fields(pp: PlatformProduct) -> tuple[object, ...]:
    """影响报表口径的 4 个字段（7e-9，报表视图设计 2.9）。任一变了，汇总表里的旧数字就作废。

    启停决定进不进单品，渠道决定普通 / 直播列，归属与款式决定算到哪个商品。名称等其他字段不影响。
    """
    return (pp.is_active, pp.channel, pp.goods_main_id, pp.style_id)


class PlatformProductService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._audit = AuditService(session)

    async def _invalidate_summary(self, tenant_id: UUID) -> None:
        """同一事务清汇总覆盖；撞刷新锁超时 → 整事务回滚，原样抛 409（链接没改）。"""
        try:
            await invalidate_summary_coverage(
                self._session, tenant_id=tenant_id, reason="platform_link_change"
            )
        except SummaryRefreshBusyError:
            await self._session.rollback()
            raise

    # ------------------------------------------------------------------ #
    # 引用校验
    # ------------------------------------------------------------------ #
    async def _validate_refs(self, style_id: UUID, sku_id: UUID | None) -> None:
        style = await self._session.get(Style, style_id)
        if style is None or style.is_deleted:
            raise ValidationError(
                "style_id 不存在或已删除",
                code="INVALID_STYLE_REFERENCE",
                details={"style_id": str(style_id)},
            )
        if sku_id is not None:
            sku = await self._session.get(Sku, sku_id)
            if sku is None or sku.is_deleted or sku.style_id != style_id:
                raise ValidationError(
                    "sku_id 不存在或不属于该 style",
                    code="INVALID_SKU_REFERENCE",
                    details={"sku_id": str(sku_id), "style_id": str(style_id)},
                )

    async def _resolve_goods(self, style_id: UUID, goods_main_id: UUID | None) -> UUID | None:
        """商品归属：传了就校验商品确实包含该款式，没传就取主商品（非套装优先）。

        与推广记录同一套规则 —— 链接和推广都是「归到哪个商品」的问题。
        """
        if goods_main_id is not None:
            owns = (
                await self._session.execute(
                    select(func.count())
                    .select_from(GoodsStyleItem)
                    .where(
                        GoodsStyleItem.goods_main_id == goods_main_id,
                        GoodsStyleItem.style_id == style_id,
                        GoodsStyleItem.is_active.is_(True),
                    )
                )
            ).scalar_one()
            if not owns:
                raise ValidationError(
                    "goods_main_id 不包含该款式",
                    code="INVALID_GOODS_REFERENCE",
                    details={"goods_main_id": str(goods_main_id), "style_id": str(style_id)},
                )
            return goods_main_id
        stmt = (
            select(GoodsMain.id)
            .join(GoodsStyleItem, GoodsStyleItem.goods_main_id == GoodsMain.id)
            .where(
                GoodsStyleItem.style_id == style_id,
                GoodsStyleItem.is_active.is_(True),
                GoodsMain.is_deleted.is_(False),
            )
            .order_by(GoodsMain.is_suit, GoodsMain.goods_code)
            .limit(1)
        )
        resolved: UUID | None = (await self._session.execute(stmt)).scalar_one_or_none()
        return resolved

    # ------------------------------------------------------------------ #
    # 内部查找
    # ------------------------------------------------------------------ #
    async def _find(self, platform: str, platform_id: str) -> PlatformProduct | None:
        stmt = select(PlatformProduct).where(
            PlatformProduct.platform == platform,
            PlatformProduct.platform_id == platform_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def _to_response(self, pp: PlatformProduct) -> PlatformProductResponse:
        """带上商品与款式信息 —— 运维视图要一眼看出这条链接连到哪。"""
        result = await self._session.execute(
            text(
                """
                SELECT g.goods_code, g.goods_title, g.short_name AS goods_short_name,
                       COALESCE(g.is_suit, false) AS goods_is_suit,
                       s.style_code, s.style_name
                FROM platform_product pp
                LEFT JOIN goods_main g ON g.id = pp.goods_main_id
                LEFT JOIN style s ON s.id = pp.style_id
                WHERE pp.id = :pp_id
                """
            ),
            {"pp_id": pp.id},
        )
        row = result.mappings().one_or_none()
        resp = PlatformProductResponse.model_validate(pp)
        if row is not None:
            # 按列名回填：以后再加列不用跟着挪下标
            resp = resp.model_copy(update=dict(row))
        return resp

    async def _conflict_error(
        self, existing: PlatformProduct | None
    ) -> PlatformProductConflictError:
        """平台 ID 已有链接时的 409：告知归属商品的显示名（8a-5，§9.1）。

        不露商品编码、不覆盖、不改归属——改归属仍去平台链接页（FR-5.5）。
        """
        if existing is None:
            # 撞索引之后那条又被删了（极少）
            return PlatformProductConflictError(
                "这个平台 ID 已存在；要改归属请到平台链接页",
                details={
                    "existing_id": None,
                    "existing_goods_name": None,
                    "existing_goods_is_suit": None,
                },
            )
        goods = (
            await self._session.get(GoodsMain, existing.goods_main_id)
            if existing.goods_main_id is not None
            else None
        )
        if goods is None:
            return PlatformProductConflictError(
                "这个平台 ID 已存在（还没有归属商品）；要改归属请到平台链接页",
                details={
                    "existing_id": str(existing.id),
                    "existing_goods_name": None,
                    "existing_goods_is_suit": None,
                },
            )
        name = goods_display_name(goods.goods_title, goods.short_name)
        return PlatformProductConflictError(
            f"平台 ID 已绑定在「{name}」上；要改归属请到平台链接页",
            details={
                "existing_id": str(existing.id),
                "existing_goods_name": name,
                "existing_goods_is_suit": bool(goods.is_suit),
            },
        )

    # ------------------------------------------------------------------ #
    # create（HTTP，严格新建）
    # ------------------------------------------------------------------ #
    async def associate(
        self, payload: PlatformProductCreate, user_id: UUID
    ) -> PlatformProductResponse:
        """商品入口：同ID关联既有链接，既不复制销售，也不抢原归属。"""
        await self._validate_refs(payload.style_id, payload.sku_id)
        goods_id = await self._resolve_goods(payload.style_id, payload.goods_main_id)
        if goods_id is None:
            raise ValidationError("请先选择合作商品")
        existing = await self._find(payload.platform, payload.platform_id)
        if existing is None:
            return await self.create(
                payload.model_copy(update={"goods_main_id": goods_id}), user_id
            )
        if not existing.is_active or existing.goods_main_id is None:
            raise ValidationError("该链接已停用或尚无销售归属，请先在平台链接页完成设置")
        if existing.channel != payload.channel:
            raise ValidationError("该平台ID的渠道与所选渠道不同，请保持原渠道")
        if existing.goods_main_id != goods_id:
            await self._session.execute(
                insert(PlatformProductGoods)
                .values(
                    tenant_id=existing.tenant_id,
                    platform_product_id=existing.id,
                    goods_main_id=goods_id,
                )
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "platform_product_id", "goods_main_id"]
                )
            )
            await self._audit.log(
                action="platform_product.associate",
                resource="platform_product",
                resource_id=existing.id,
                after={"cooperation_goods_id": str(goods_id)},
                user_id=user_id,
            )
        await self._session.commit()
        return await self._to_response(existing)

    async def _has_cooperation_target(self, pp_id: UUID) -> bool:
        return bool(
            await self._session.scalar(
                text("""
            SELECT EXISTS(SELECT 1 FROM negotiation WHERE sales_platform_product_id=:id)
                OR EXISTS(SELECT 1 FROM promotion WHERE sales_platform_product_id=:id)
        """),
                {"id": pp_id},
            )
        )

    async def create(
        self, payload: PlatformProductCreate, user_id: UUID
    ) -> PlatformProductResponse:
        await self._validate_refs(payload.style_id, payload.sku_id)
        goods_main_id = await self._resolve_goods(payload.style_id, payload.goods_main_id)
        pp = PlatformProduct(
            platform=payload.platform,
            platform_id=payload.platform_id,
            style_id=payload.style_id,
            sku_id=payload.sku_id,
            goods_main_id=goods_main_id,
            channel=payload.channel,
            title=payload.title,
        )
        self._session.add(pp)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            if "uq_platform_product_" in str(getattr(exc, "orig", exc)):
                existing = await self._find(payload.platform, payload.platform_id)
                raise await self._conflict_error(existing) from exc
            raise
        await self._audit.log(
            action="platform_product.create",
            resource="platform_product",
            resource_id=pp.id,
            after={
                "platform": pp.platform,
                "platform_id": pp.platform_id,
                "style_id": str(pp.style_id),
                "goods_main_id": str(pp.goods_main_id) if pp.goods_main_id else None,
                "channel": pp.channel,
            },
            user_id=user_id,
        )
        await self._session.commit()
        return await self._to_response(pp)

    async def _resolve_goods_keep_if_valid(
        self, style_id: UUID, current: UUID | None
    ) -> UUID | None:
        """保留仍然有效的人工归属，否则重新推定主商品。"""
        if current is not None:
            still_valid = (
                await self._session.execute(
                    select(func.count())
                    .select_from(GoodsStyleItem)
                    .where(
                        GoodsStyleItem.goods_main_id == current,
                        GoodsStyleItem.style_id == style_id,
                        GoodsStyleItem.is_active.is_(True),
                    )
                )
            ).scalar_one()
            if still_valid:
                return current
        return await self._resolve_goods(style_id, None)

    # ------------------------------------------------------------------ #
    # find（反查，U13/U14）
    # ------------------------------------------------------------------ #
    async def find_by_platform_id(self, platform: str, platform_id: str) -> PlatformProduct | None:
        return await self._find(platform, platform_id)

    # ------------------------------------------------------------------ #
    # update / delete / list
    # ------------------------------------------------------------------ #
    async def update(
        self, pp_id: UUID, payload: PlatformProductUpdate, user_id: UUID
    ) -> PlatformProductResponse:
        pp = await self._session.get(PlatformProduct, pp_id)
        if pp is None:
            raise PlatformProductNotFoundError("平台商品映射不存在")
        before = _report_fields(pp)
        if payload.style_id is not None:
            await self._validate_refs(payload.style_id, payload.sku_id)
            pp.style_id = payload.style_id
        if payload.sku_id is not None:
            pp.sku_id = payload.sku_id
        if payload.title is not None:
            pp.title = payload.title
        if payload.channel is not None:
            pp.channel = payload.channel
        if payload.is_active is not None:
            pp.is_active = payload.is_active
        # 归属显式改了就校验；只改了款式没改归属时重新推定（旧归属未必含新款式）
        if "goods_main_id" in payload.model_fields_set and payload.goods_main_id is not None:
            pp.goods_main_id = await self._resolve_goods(pp.style_id, payload.goods_main_id)
        elif payload.style_id is not None:
            pp.goods_main_id = await self._resolve_goods_keep_if_valid(
                pp.style_id, pp.goods_main_id
            )
        if (pp.channel, pp.goods_main_id) != (before[1], before[2]):
            if await self._has_cooperation_target(pp.id):
                raise ValidationError(
                    "该链接已用于合作费用核算，不能改变销售归属或渠道；请另建销售链接"
                )
        await self._session.flush()
        if _report_fields(pp) != before:
            await self._invalidate_summary(pp.tenant_id)
        await self._audit.log(
            action="platform_product.update",
            resource="platform_product",
            resource_id=pp.id,
            after={
                "goods_main_id": str(pp.goods_main_id) if pp.goods_main_id else None,
                "channel": pp.channel,
                "is_active": pp.is_active,
            },
            user_id=user_id,
        )
        await self._session.commit()
        return await self._to_response(pp)

    async def delete(self, pp_id: UUID, user_id: UUID) -> None:
        pp = await self._session.get(PlatformProduct, pp_id)
        if pp is None:
            raise PlatformProductNotFoundError("平台商品映射不存在")
        if await self._has_cooperation_target(pp.id):
            raise ValidationError("该链接已有合作核算记录，请停用而不要删除")
        tenant_id = pp.tenant_id
        await self._session.delete(pp)
        await self._invalidate_summary(tenant_id)
        await self._audit.log(
            action="platform_product.delete",
            resource="platform_product",
            resource_id=pp.id,
            user_id=user_id,
        )
        await self._session.commit()

    async def list(
        self, *, tenant_id: UUID, style_id: UUID | None = None, page: int = 1, page_size: int = 20
    ) -> tuple[Sequence[PlatformProduct], int]:
        stmt = select(PlatformProduct).where(PlatformProduct.tenant_id == tenant_id)
        count_stmt = (
            select(func.count())
            .select_from(PlatformProduct)
            .where(PlatformProduct.tenant_id == tenant_id)
        )
        if style_id is not None:
            stmt = stmt.where(PlatformProduct.style_id == style_id)
            count_stmt = count_stmt.where(PlatformProduct.style_id == style_id)
        stmt = (
            stmt.order_by(PlatformProduct.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = (await self._session.execute(stmt)).scalars().all()
        total = (await self._session.execute(count_stmt)).scalar_one()
        return items, int(total)

    async def list_detailed(
        self,
        *,
        tenant_id: UUID,
        style_id: UUID | None = None,
        goods_main_id: UUID | None = None,
        platform: str | None = None,
        channel: str | None = None,
        keyword: str | None = None,
        unmapped_only: bool = False,
        page: int = 1,
        page_size: int = 20,
        # 本类有名为 ``list`` 的方法，会在类作用域内遮蔽内置 ``list``，
        # 故返回注解必须写 ``builtins.list``，否则会被解析成那个方法。
    ) -> tuple[builtins.list[PlatformProductResponse], int]:
        """运维视图列表：一次 JOIN 出商品与款式，避免逐行回表。

        ``keyword`` 同时搜平台ID、款式货号、款名与商品编码 —— 运维手里可能只有其中
        任意一个。``unmapped_only`` 用来捞「还没归到商品」的链接，那是数据缺口。
        """
        clauses = ["pp.tenant_id = :tenant_id"]
        params: dict[str, object] = {"tenant_id": tenant_id}
        if style_id is not None:
            clauses.append("pp.style_id = :style_id")
            params["style_id"] = style_id
        if goods_main_id is not None:
            clauses.append("""(pp.goods_main_id = :goods_main_id OR EXISTS (
                SELECT 1 FROM platform_product_goods pg
                WHERE pg.tenant_id=pp.tenant_id AND pg.platform_product_id=pp.id
                  AND pg.goods_main_id=:goods_main_id))""")
            params["goods_main_id"] = goods_main_id
        if platform:
            clauses.append("pp.platform = :platform")
            params["platform"] = platform
        if channel:
            clauses.append("pp.channel = :channel")
            params["channel"] = channel
        if unmapped_only:
            clauses.append("pp.goods_main_id IS NULL")
        if keyword:
            clauses.append(
                "(pp.platform_id ILIKE :kw OR s.style_code ILIKE :kw"
                " OR s.style_name ILIKE :kw OR g.goods_code ILIKE :kw)"
            )
            params["kw"] = f"%{keyword}%"
        where = " AND ".join(clauses)
        joins = """
            FROM platform_product pp
            LEFT JOIN goods_main g ON g.id = pp.goods_main_id
            LEFT JOIN style s ON s.id = pp.style_id
        """
        total = int(
            (
                await self._session.execute(text(f"SELECT COUNT(*) {joins} WHERE {where}"), params)
            ).scalar_one()
        )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT pp.id, pp.platform, pp.platform_id, pp.style_id, pp.sku_id,
                           pp.goods_main_id, pp.channel, pp.title, pp.is_active,
                           pp.created_at, pp.updated_at,
                           g.goods_code, g.goods_title, g.short_name AS goods_short_name,
                           COALESCE(g.is_suit, false) AS goods_is_suit,
                           s.style_code, s.style_name
                    {joins}
                    WHERE {where}
                    ORDER BY pp.platform, pp.platform_id
                    OFFSET :offset LIMIT :limit
                    """
                ),
                {**params, "offset": (page - 1) * page_size, "limit": page_size},
            )
        ).mappings()
        return [PlatformProductResponse.model_validate(dict(r)) for r in rows], total


__all__ = ["PlatformProductService"]
