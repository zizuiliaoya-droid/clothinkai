"""U02 product 仓储层（StyleRepository / SkuRepository）。

按 nfr-design/logical-components.md §4.4-4.5：
- DB 操作（CRUD + 复杂查询）
- 不写业务规则
- 自动应用 RLS（依赖 Session 注入 tenant_id）
- ``StyleRepository.search_by_keyword``：使用 GIN trgm 索引
- ``SkuRepository.upsert_atomic``：使用 ON CONFLICT DO UPDATE 原子操作
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.product.brand_repository import BrandRepository  # 再导出，见 __all__
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.models import Brand, Sku, Style

# ---------------------------------------------------------------------------
# StyleRepository
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StyleSearchResult:
    """模糊搜索的轻量返回结构（避免额外加载 ORM 关系）。"""

    id: UUID
    style_code: str
    style_name: str
    short_name: str | None


@dataclass(frozen=True)
class StyleListFilters:
    """列表查询筛选条件。"""

    keyword: str | None = None
    brand_id: UUID | None = None
    category: str | None = None
    season: str | None = None
    gender: str | None = None
    design_status: str | None = None
    is_active: bool | None = None
    include_inactive: bool = False


class StyleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ----------------------- get / count ----------------------- #

    async def get_by_id(self, style_id: UUID, *, include_deleted: bool = False) -> Style | None:
        style = await self._session.get(Style, style_id)
        if style is None:
            return None
        if style.is_deleted and not include_deleted:
            return None
        return style

    async def get_by_code(self, style_code: str, *, include_deleted: bool = False) -> Style | None:
        stmt = select(Style).where(Style.style_code == style_code)
        if not include_deleted:
            stmt = stmt.where(Style.is_deleted.is_(False))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def code_exists(self, style_code: str) -> bool:
        stmt = (
            select(sa.literal(1))
            .select_from(Style)
            .where(
                Style.style_code == style_code,
                Style.is_deleted.is_(False),
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    # ----------------------- list ----------------------- #

    async def list(
        self,
        *,
        filters: StyleListFilters,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[Sequence[Style], int]:
        stmt = select(Style).where(Style.is_deleted.is_(False))

        # 状态过滤三态：
        # - is_active 显式给值 → 只看该状态（用于「只看停用」）
        # - is_active=None + include_inactive=True → 启用/停用都看
        # - 两者都未给（默认）→ 只看启用，与历史行为一致
        if filters.is_active is not None:
            stmt = stmt.where(Style.is_active.is_(filters.is_active))
        elif not filters.include_inactive:
            stmt = stmt.where(Style.is_active.is_(True))

        if filters.keyword:
            pattern = f"%{filters.keyword}%"
            stmt = stmt.where(
                or_(
                    Style.style_code.ilike(pattern),
                    Style.style_name.ilike(pattern),
                    Style.short_name.ilike(pattern),
                )
            )
        if filters.brand_id is not None:
            stmt = stmt.where(Style.brand_id == filters.brand_id)
        if filters.category is not None:
            stmt = stmt.where(Style.category == filters.category)
        if filters.season is not None:
            stmt = stmt.where(Style.season == filters.season)
        if filters.gender is not None:
            stmt = stmt.where(Style.gender == filters.gender)
        if filters.design_status is not None:
            stmt = stmt.where(Style.design_status == filters.design_status)

        total_stmt = select(func.count()).select_from(stmt.subquery())
        total = int((await self._session.execute(total_stmt)).scalar_one())

        # 停用的排在最后（混合查看时不干扰在用款式），组内再按创建时间倒序
        stmt = (
            stmt.order_by(Style.is_active.desc(), Style.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        items = (await self._session.execute(stmt)).scalars().all()
        return items, total

    # ----------------------- 商品归属（goods_main） ----------------------- #

    async def goods_by_style_ids(
        self, style_ids: Collection[UUID]
    ) -> dict[UUID, Mapping[str, Any]]:
        """按款式批量取商品归属，一次查完避免 N+1。

        套装不再由「多个款式共用同一个千牛ID」推断 —— 那只是历史上的表达方式，
        现在套装是 ``goods_main`` 里的一等公民（``is_suit``）。千牛ID 属于平台链接层，
        款式管理页不再关心。

        返回每个款式的：
        - ``goods_code`` / ``goods_title`` / ``goods_short_name`` / ``goods_is_suit``：
          主商品（非套装优先、货号次之，与推广和链接的归属推定同序）
        - ``suite_name``：该款式所属套装的显示名（有简称用简称）；不在任何套装里则为 None。
          一个款式可以既单卖又进套装（生产上 260419 就是），那时主商品是单品，
          套装名另外给出，两个信息都要让人看到。
        """
        ids = list(dict.fromkeys(style_ids))
        if not ids:
            return {}
        sql = text(
            """
            SELECT gi.style_id,
                   (array_agg(g.goods_code ORDER BY g.is_suit, g.goods_code))[1] AS goods_code,
                   (array_agg(g.goods_title ORDER BY g.is_suit, g.goods_code))[1] AS goods_title,
                   (array_agg(g.short_name ORDER BY g.is_suit, g.goods_code))[1]
                     AS goods_short_name,
                   (array_agg(g.is_suit ORDER BY g.is_suit, g.goods_code))[1] AS goods_is_suit,
                   (array_agg(COALESCE(g.short_name, g.goods_title) ORDER BY g.goods_code)
                      FILTER (WHERE g.is_suit))[1] AS suite_name
            FROM goods_style_item gi
            JOIN goods_main g ON g.id = gi.goods_main_id
            WHERE gi.style_id = ANY(:style_ids)
              AND gi.is_active = true
              AND g.is_deleted = false
            GROUP BY gi.style_id
            """
        )
        rows = (await self._session.execute(sql, {"style_ids": ids})).mappings()
        return {row["style_id"]: dict(row) for row in rows}

    # ----------------------- match (BR-U02-50/51) ----------------------- #

    # 本类有名为 ``list`` 的方法，会在类作用域内遮蔽内置 ``list``，
    # 故此处必须写 ``builtins.list``，否则注解会被解析成那个方法（类型检查静默失效）。
    async def search_by_keyword(
        self, keyword: str, *, limit: int = 20
    ) -> builtins.list[StyleSearchResult]:
        """模糊搜索（拼接表达式 ILIKE，命中 ``idx_style_search_trgm`` GIN 索引）。

        查询表达式必须与索引表达式严格一致，否则不命中：
        ``style_code || ' ' || style_name || ' ' || COALESCE(short_name, '')``
        """
        # 拼接表达式：与 idx_style_search_trgm 索引完全一致
        concat_expr = func.concat_ws(
            " ",
            Style.style_code,
            Style.style_name,
            func.coalesce(Style.short_name, ""),
        )
        sim = func.similarity(concat_expr, sa.bindparam("keyword"))
        pattern = f"%{keyword}%"
        exact = f"{keyword}%"

        order_priority = sa.case(
            (Style.short_name.ilike(exact), 1),
            (Style.style_name.ilike(exact), 2),
            else_=3,
        )

        stmt = (
            select(
                Style.id,
                Style.style_code,
                Style.style_name,
                Style.short_name,
            )
            .where(
                Style.is_deleted.is_(False),
                Style.is_active.is_(True),
                concat_expr.ilike(pattern),
            )
            .order_by(order_priority, sim.desc(), Style.created_at.desc())
            .limit(limit)
            .params(keyword=keyword)
        )

        rows = (await self._session.execute(stmt)).all()
        return [
            StyleSearchResult(
                id=row.id,
                style_code=row.style_code,
                style_name=row.style_name,
                short_name=row.short_name,
            )
            for row in rows
        ]

    # ----------------------- write ----------------------- #

    def add(self, style: Style) -> None:
        self._session.add(style)


# ---------------------------------------------------------------------------
# SkuRepository
# ---------------------------------------------------------------------------


class SkuRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, sku_id: UUID, *, include_deleted: bool = False) -> Sku | None:
        sku = await self._session.get(Sku, sku_id)
        if sku is None:
            return None
        if sku.is_deleted and not include_deleted:
            return None
        return sku

    async def get_by_code(self, sku_code: str, *, include_deleted: bool = False) -> Sku | None:
        stmt = select(Sku).where(Sku.sku_code == sku_code)
        if not include_deleted:
            stmt = stmt.where(Sku.is_deleted.is_(False))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def code_exists(self, sku_code: str) -> bool:
        stmt = (
            select(sa.literal(1))
            .select_from(Sku)
            .where(Sku.sku_code == sku_code, Sku.is_deleted.is_(False))
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def list_by_style(
        self, style_id: UUID, *, include_inactive: bool = False
    ) -> Sequence[Sku]:
        stmt = (
            select(Sku)
            .where(
                Sku.style_id == style_id,
                Sku.is_deleted.is_(False),
            )
            .order_by(Sku.size.asc(), Sku.color.asc(), Sku.sku_code.asc())
            .limit(1000)
        )
        if not include_inactive:
            stmt = stmt.where(Sku.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def list_cost_table(
        self,
        *,
        keyword: str | None = None,
        brand_id: UUID | None = None,
        include_inactive: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Any], int]:
        """商品成本表（SKU 级，join 款式 + 款式的主商品 + 主商品的品牌）。

        「商品简称」「品牌」读商品层（8a-4，FR-4.7）：款式的主商品 = 非套装优先、商品编码次之
        （与 ``StyleRepository.goods_by_style_ids`` 同序），用 LATERAL 子查询一页一次取，不逐行回表；
        品牌筛选按主商品的品牌，关键词另搜主商品简称。

        返回 (rows, total)，row 为带 style / 主商品 / brand 字段的命名元组。
        """
        main_goods = (
            select(
                GoodsMain.short_name.label("goods_short_name"),
                GoodsMain.brand_id.label("goods_brand_id"),
            )
            .join(GoodsStyleItem, GoodsStyleItem.goods_main_id == GoodsMain.id)
            .where(
                GoodsStyleItem.style_id == Style.id,
                GoodsStyleItem.is_active.is_(True),
                GoodsMain.is_deleted.is_(False),
            )
            .order_by(GoodsMain.is_suit.asc(), GoodsMain.goods_code.asc())
            .limit(1)
            .correlate(Style)
            .lateral("main_goods")
        )
        base = (
            select(
                Sku.id.label("sku_id"),
                Sku.sku_code,
                Sku.color,
                Sku.size,
                Sku.other_attribute_1,
                Sku.other_attribute_2,
                Sku.other_attribute_3,
                Sku.supplier_name,
                Sku.base_price,
                Sku.cost_price,
                Sku.purchase_price,
                Sku.tag_price,
                Sku.sourcing_type,
                Sku.is_active,
                Style.id.label("style_id"),
                Style.style_code,
                Style.style_name,
                main_goods.c.goods_short_name.label("short_name"),
                Style.main_image_key,
                Style.external_image_url,
                Style.previous_image_key,
                Style.previous_image_url,
                Brand.brand_name,
            )
            .select_from(Sku)
            .join(Style, Style.id == Sku.style_id)
            .outerjoin(main_goods, sa.true())
            .outerjoin(Brand, Brand.id == main_goods.c.goods_brand_id)
            .where(Sku.is_deleted.is_(False), Style.is_deleted.is_(False))
        )
        if not include_inactive:
            base = base.where(Sku.is_active.is_(True))
        if keyword:
            pattern = f"%{keyword}%"
            base = base.where(
                or_(
                    Sku.sku_code.ilike(pattern),
                    Style.style_code.ilike(pattern),
                    Style.style_name.ilike(pattern),
                    Style.short_name.ilike(pattern),
                    main_goods.c.goods_short_name.ilike(pattern),
                )
            )
        if brand_id is not None:
            base = base.where(main_goods.c.goods_brand_id == brand_id)

        total_stmt = select(func.count()).select_from(base.subquery())
        total = int((await self._session.execute(total_stmt)).scalar_one())

        stmt = (
            base.order_by(Style.style_code.asc(), Sku.sku_code.asc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        rows = (await self._session.execute(stmt)).all()
        return list(rows), total

    async def count_by_style(
        self,
        style_id: UUID,
        *,
        is_active: bool | None = None,
        is_deleted: bool = False,
    ) -> int:
        stmt = select(func.count(Sku.id)).where(
            Sku.style_id == style_id,
            Sku.is_deleted.is_(is_deleted),
        )
        if is_active is not None:
            stmt = stmt.where(Sku.is_active.is_(is_active))
        return int((await self._session.execute(stmt)).scalar_one())

    # ----------------------- upsert (BR-U02-13 + Pattern P-U02-03) ----------------------- #

    async def upsert_atomic(
        self,
        *,
        tenant_id: UUID,
        values: dict[str, Any],
    ) -> tuple[Sku, bool]:
        """``ON CONFLICT (tenant_id, sku_code) WHERE is_deleted=false DO UPDATE``。

        Returns:
            ``(sku, is_inserted)`` —— is_inserted=True 表示 INSERT 路径；
            False 表示 UPDATE 路径。

        通过 ``RETURNING (xmax = 0) AS is_inserted`` 判断（PostgreSQL 内部 MVCC）。

        约束：
        - ``values`` 必须包含 ``sku_code, style_id, color, size, sourcing_type``
        - 不更新 ``id`` / ``created_at`` / ``style_id`` / ``sku_code``
        """
        # 排除 INSERT-only 字段（防止重写）
        update_fields = {
            k: v
            for k, v in values.items()
            if k
            not in {
                "id",
                "tenant_id",
                "created_at",
                "style_id",
                "sku_code",
                "is_deleted",
            }
        }
        update_fields["updated_at"] = sa.func.now()

        full_values = {"tenant_id": tenant_id, **values}

        # 分两个变量：.returning() 的结果是 ReturningInsert，与 Insert 不是同一类型，
        # 复用同名变量会让 mypy 报不兼容赋值。
        insert_stmt = pg_insert(Sku).values(**full_values)
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[Sku.tenant_id, Sku.sku_code],
            # 谓词须与 partial UNIQUE 索引匹配（migration 用 ``is_deleted = false``）；
            # ``.is_(False)`` 生成 ``IS false`` 会导致 ON CONFLICT 无法匹配索引。
            index_where=sa.text("is_deleted = false"),
            set_=update_fields,
        ).returning(
            Sku,
            sa.text("(xmax = 0) AS is_inserted"),
        )

        result = await self._session.execute(stmt)
        row = result.one()
        sku: Sku = row[0]
        # 混合 ORM 实体 + 原生列时按位置取（``row.is_inserted`` 在 ORM 行不可用）
        is_inserted: bool = bool(row[1])
        return sku, is_inserted

    # ----------------------- write ----------------------- #

    def add(self, sku: Sku) -> None:
        self._session.add(sku)


__all__ = [
    "BrandRepository",
    "SkuRepository",
    "StyleListFilters",
    "StyleRepository",
    "StyleSearchResult",
]
