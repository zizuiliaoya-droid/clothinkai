"""谈款审核仓储层。

列表与详情都要带出博主昵称、款式、商品、PR 名字 —— 走 raw SQL 一次 JOIN 完，
用 ORM 关系会变成逐行回表。写操作用 ORM（要走审计与状态流转）。
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.negotiation.models import Negotiation, NegotiationItem
from app.modules.product.components import ItemRow, component_of
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.models import Sku, Style
from app.modules.promotion.display_name import PROMOTION_DISPLAY_SHORT_NAME_SQL

# 详情与列表共用的 JOIN + 投影，避免两处口径漂移
_SELECT_COLUMNS = """
    n.id, n.blogger_id, n.style_id, n.goods_main_id, n.sales_platform_product_id, n.selection_pending, n.pr_id, n.promotion_id,
    n.cooperation_mode, n.platform, n.scheduled_publish_date, n.quote_amount,
    n.remark, n.status, n.submitted_at, n.reviewed_by, n.reviewed_at,
    n.review_opinion, n.created_at, n.updated_at,
    n.line_id, n.copied_from_id, n.account_snapshot,
    n.final_reviewed_by, n.final_reviewed_at, n.final_review_opinion,
    n.receiver_name, n.receiver_phone, n.receiver_address,
    n.receiver_confirmed_at, n.receiver_confirmed_by,
    b.nickname AS blogger_nickname,
    s.style_code, s.style_name,
    -- 品名：商品简称 → 款式简称 → 款式名（BTRIM 后为空算没填，同 promotion/display_name.py）
    COALESCE(NULLIF(BTRIM(g.short_name), ''), NULLIF(BTRIM(s.short_name), ''), s.style_name)
      AS display_short_name,
    g.goods_code, g.goods_title, COALESCE(g.is_suit, false) AS goods_is_suit,
    -- display_name 可空，回落到 username 保证界面上总有个人名
    COALESCE(pru.display_name, pru.username) AS pr_name,
    COALESCE(rvu.display_name, rvu.username) AS reviewer_name,
    COALESCE(fvu.display_name, fvu.username) AS final_reviewer_name,
    p.internal_code AS promotion_internal_code
"""

_JOINS = """
    FROM negotiation n
    LEFT JOIN blogger b ON b.id = n.blogger_id
    LEFT JOIN style s ON s.id = n.style_id
    LEFT JOIN goods_main g ON g.id = n.goods_main_id
    LEFT JOIN "user" pru ON pru.id = n.pr_id
    LEFT JOIN "user" rvu ON rvu.id = n.reviewed_by
    LEFT JOIN "user" fvu ON fvu.id = n.final_reviewed_by
    LEFT JOIN promotion p ON p.id = n.promotion_id
"""

# 可见范围（3.2）：本人；或持 negotiation_all:read（管理员靠 *）看草稿之外的。草稿只有本人看得到
_VISIBLE = (
    "(n.pr_id = CAST(:viewer_id AS uuid) OR (n.status <> '草稿' AND CAST(:see_all AS boolean)))"
)

# 「在谈」（7c-16）：草稿 / 主管待审 / 待老板审核 / 老板退回 / 待补收货地址
IN_PROGRESS_STATUSES: tuple[str, ...] = (
    "草稿",
    "主管待审",
    "审核驳回",
    "待老板审核",
    "老板退回",
    "待补收货地址",
)

# 超 36 小时（7c-6）：截止时刻由 service 用 Python 算好传进来（按实际时长比，freeze_time 可测）
_OVERDUE = "(n.status = '主管待审' AND n.submitted_at < CAST(:overdue_cutoff AS timestamptz))"


@dataclass(frozen=True)
class NegotiationItemView:
    """谈款明细一行 + 款式 / SKU 上要显示的列。``sku_id`` 可空（草稿还没选）。"""

    id: UUID
    negotiation_id: UUID
    style_id: UUID
    sku_id: UUID | None
    color: str | None
    size: str | None
    sku_style_id: UUID | None
    """SKU 实际所属款式：≠ 行的款式（或 SKU 已删）都算没选齐（N3）。"""
    sku_is_deleted: bool | None
    style_name: str
    style_short_name: str | None
    style_main_image_key: str | None
    style_code: str
    style_external_image_url: str | None
    component_key: str = ""


# 博主 hover 卡「历史合作」的投影（取自推广单）。display_short_name = 商品简称，没填回落
# 建单快照（7a-8，规则见 promotion/display_name.py）；style_name 仍是快照，接口兼容保留
_COOPERATION_COLUMNS = f"""
    p.id AS promotion_id, p.internal_code, p.style_id,
    p.style_code_snapshot AS style_code,
    p.style_short_name_snapshot AS style_name,
    {PROMOTION_DISPLAY_SHORT_NAME_SQL} AS display_short_name,
    g.goods_title AS goods_title,
    s.main_image_key AS style_main_image_key,
    p.cooperation_date, p.cooperation_mode, p.publish_status,
    p.actual_publish_date, p.like_count, p.quote_amount,
    p.total_promo_cost, p.metrics_recorded_at,
    p.platform
"""

_COOPERATION_JOINS = """
    FROM promotion p
    LEFT JOIN style s ON s.id = p.style_id
    LEFT JOIN goods_main g ON g.id = p.goods_main_id AND g.tenant_id = p.tenant_id
"""


class NegotiationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ----------------------- get ----------------------- #

    async def get_by_id(self, negotiation_id: UUID) -> Negotiation | None:
        return await self._session.get(Negotiation, negotiation_id)

    async def get_detail(
        self, negotiation_id: UUID, *, viewer_id: UUID, see_all: bool
    ) -> Mapping[str, Any] | None:
        """看不到（别人的草稿、没有 negotiation_all:read 时别人的单）同不存在，返回 None。"""
        row = (
            await self._session.execute(
                text(f"SELECT {_SELECT_COLUMNS} {_JOINS} WHERE n.id = :nid AND {_VISIBLE}"),
                {"nid": negotiation_id, "viewer_id": viewer_id, "see_all": see_all},
            )
        ).mappings()
        first = row.first()
        return dict(first) if first is not None else None

    # ----------------------- list ----------------------- #

    async def list_detailed(
        self,
        *,
        tenant_id: UUID,
        viewer_id: UUID,
        see_all: bool,
        overdue_cutoff: datetime,
        status: str | None = None,
        blogger_id: UUID | None = None,
        style_id: UUID | None = None,
        pr_id: UUID | None = None,
        cooperation_mode: str | None = None,
        keyword: str | None = None,
        overdue_only: bool = False,
        only_unread_comments: bool = False,
        needs_follow_up: bool = False,
        engagement_actor: Any = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[builtins.list[Mapping[str, Any]], int]:
        from app.modules.flow.engagement import (
            COMMENT_STATE_SQL,
            engagement_joins,
            engagement_params,
            follow_up_state_sql,
            needs_follow_up_sql,
        )

        joins = _JOINS + engagement_joins("n")
        clauses = ["n.tenant_id = :tenant_id", _VISIBLE]
        params: dict[str, Any] = {
            "tenant_id": tenant_id,
            "viewer_id": viewer_id,
            "see_all": see_all,
            **engagement_params(engagement_actor),
        }
        if only_unread_comments:
            clauses.append("activity.unread_comment_count > 0")
        if needs_follow_up:
            clauses.append(needs_follow_up_sql("n", "negotiation"))
        if overdue_only:
            clauses.append(_OVERDUE)
            params["overdue_cutoff"] = overdue_cutoff
        if status:
            clauses.append("n.status = :status")
            params["status"] = status
        if blogger_id is not None:
            clauses.append("n.blogger_id = :blogger_id")
            params["blogger_id"] = blogger_id
        if style_id is not None:
            clauses.append("n.style_id = :style_id")
            params["style_id"] = style_id
        if pr_id is not None:
            clauses.append("n.pr_id = :pr_id")
            params["pr_id"] = pr_id
        if cooperation_mode:
            clauses.append("n.cooperation_mode = :cooperation_mode")
            params["cooperation_mode"] = cooperation_mode
        if keyword:
            clauses.append(
                "(b.nickname ILIKE :kw OR s.style_code ILIKE :kw OR s.style_name ILIKE :kw)"
            )
            params["kw"] = f"%{keyword}%"
        where = " AND ".join(clauses)

        total = int(
            (
                await self._session.execute(text(f"SELECT COUNT(*) {joins} WHERE {where}"), params)
            ).scalar_one()
        )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT {_SELECT_COLUMNS}, {COMMENT_STATE_SQL} AS comment_state,
                      {follow_up_state_sql('n', 'negotiation')} AS follow_up
                    {joins}
                    WHERE {where}
                    ORDER BY COALESCE(activity.last_comment_at,n.created_at) DESC, n.id DESC
                    OFFSET :offset LIMIT :limit
                    """
                ),
                {**params, "offset": (page - 1) * page_size, "limit": page_size},
            )
        ).mappings()
        return [dict(r) for r in rows], total

    async def list_items(
        self, negotiation_ids: Sequence[UUID]
    ) -> dict[UUID, builtins.list[NegotiationItemView]]:
        """一次查出这些谈款的全部明细（列表一页一条查询），按 ``sort_order`` 排。"""
        if not negotiation_ids:
            return {}
        single_short_name = (
            select(func.nullif(func.btrim(GoodsMain.short_name), ""))
            .join(GoodsStyleItem, GoodsStyleItem.goods_main_id == GoodsMain.id)
            .where(
                GoodsStyleItem.style_id == Style.id,
                GoodsStyleItem.tenant_id == Style.tenant_id,
                GoodsMain.tenant_id == Style.tenant_id,
                GoodsStyleItem.is_active.is_(True),
                GoodsMain.is_deleted.is_(False),
                GoodsMain.is_suit.is_(False),
                func.nullif(func.btrim(GoodsMain.short_name), "").is_not(None),
            )
            .order_by(GoodsMain.is_active.desc(), GoodsMain.created_at, GoodsMain.id)
            .limit(1)
            .correlate(Style)
            .scalar_subquery()
        )
        stmt = (
            select(
                NegotiationItem.id,
                NegotiationItem.negotiation_id,
                NegotiationItem.style_id,
                NegotiationItem.sku_id,
                Sku.color,
                Sku.size,
                Sku.style_id,
                Sku.is_deleted,
                Style.style_name,
                func.coalesce(
                    single_short_name,
                    func.nullif(func.btrim(Style.short_name), ""),
                    Style.style_name,
                ),
                Style.main_image_key,
                Style.style_code,
                Style.external_image_url,
                NegotiationItem.component_key,
            )
            .join(Style, Style.id == NegotiationItem.style_id)
            .outerjoin(Sku, Sku.id == NegotiationItem.sku_id)
            .where(NegotiationItem.negotiation_id.in_(list(negotiation_ids)))
            .order_by(
                NegotiationItem.negotiation_id, NegotiationItem.sort_order, NegotiationItem.id
            )
        )
        grouped: dict[UUID, builtins.list[NegotiationItemView]] = {}
        for row in (await self._session.execute(stmt)).all():
            grouped.setdefault(row[1], []).append(NegotiationItemView(*row))
        return grouped

    async def receiver_suggestion(
        self, *, tenant_id: UUID, blogger_id: UUID
    ) -> Mapping[str, Any] | None:
        """收货信息默认值（3.2）：该博主最近一张有收件信息的推广单；没有再取最近一张已定稿谈款。

        ``source`` = promotion / negotiation，``at`` 是给标签用的时刻（推广单建单、谈款确认收货）。
        """
        has_receiver = (
            "(x.receiver_name IS NOT NULL OR x.receiver_phone IS NOT NULL"
            " OR x.receiver_address IS NOT NULL)"
        )
        params = {"tenant_id": tenant_id, "blogger_id": blogger_id}
        row = (
            (
                await self._session.execute(
                    text(
                        f"""
                        SELECT 'promotion' AS source, x.internal_code, x.created_at AS at,
                               x.receiver_name, x.receiver_phone, x.receiver_address
                        FROM promotion x
                        WHERE x.tenant_id = :tenant_id AND x.blogger_id = :blogger_id
                          AND {has_receiver}
                        ORDER BY x.created_at DESC, x.id DESC
                        LIMIT 1
                        """  # noqa: S608  插值只有模块常量，用户输入走绑定参数
                    ),
                    params,
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            row = (
                (
                    await self._session.execute(
                        text(
                            f"""
                            SELECT 'negotiation' AS source, NULL AS internal_code,
                                   COALESCE(x.receiver_confirmed_at, x.updated_at) AS at,
                                   x.receiver_name, x.receiver_phone, x.receiver_address
                            FROM negotiation x
                            WHERE x.tenant_id = :tenant_id AND x.blogger_id = :blogger_id
                              AND x.status = '已定稿' AND {has_receiver}
                            ORDER BY COALESCE(x.receiver_confirmed_at, x.updated_at) DESC, x.id DESC
                            LIMIT 1
                            """  # noqa: S608  插值只有模块常量，用户输入走绑定参数
                        ),
                        params,
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    # ----------------------- 博主历史合作 ----------------------- #

    async def blogger_cooperations(
        self, *, tenant_id: UUID, blogger_id: UUID, limit: int = 5
    ) -> tuple[builtins.list[Mapping[str, Any]], int]:
        """某博主最近 N 次合作（取自推广单，不是谈款单）。

        用推广单而不是谈款单：hover 卡要看的是「实际推了什么、效果如何」，
        谈款单里有草稿和被驳回的，那些没真的推出去。
        """
        total = int(
            (
                await self._session.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM promotion
                        WHERE tenant_id = :tenant_id AND blogger_id = :blogger_id
                          AND is_active = true
                        """
                    ),
                    {"tenant_id": tenant_id, "blogger_id": blogger_id},
                )
            ).scalar_one()
        )
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT {_COOPERATION_COLUMNS}
                    {_COOPERATION_JOINS}
                    WHERE p.tenant_id = :tenant_id AND p.blogger_id = :blogger_id
                      AND p.is_active = true
                    ORDER BY p.cooperation_date DESC, p.created_at DESC
                    LIMIT :limit
                    """
                ),
                {"tenant_id": tenant_id, "blogger_id": blogger_id, "limit": limit},
            )
        ).mappings()
        return [dict(r) for r in rows], total

    async def blogger_rejections(
        self, *, tenant_id: UUID, blogger_id: UUID, limit: int
    ) -> tuple[builtins.list[Mapping[str, Any]], int]:
        """某博主最近 N 张主管驳回的谈款（7c-7），跨 PR、不按可见范围过滤；连同总数一次查完。

        按主管驳回事件逐次读取；无事件的旧驳回/取消行兼容读取。老板退回只进时间线。``pr_id`` / ``status`` 给 service 判
        ``negotiation_id`` 给不给；服务费由 service 按字段规则裁剪。
        """
        rows = (
            (
                await self._session.execute(
                    text(
                        """
                        WITH rejected AS (
                          SELECT n.id, n.pr_id, n.status, n.style_id, n.goods_main_id,
                                 n.platform, n.quote_amount, e.created_at AS rejected_at,
                                 e.note AS opinion, e.seq
                          FROM negotiation n JOIN line_event e
                            ON e.tenant_id=n.tenant_id AND e.negotiation_id=n.id
                          WHERE n.tenant_id=CAST(:tenant_id AS uuid)
                            AND n.blogger_id=CAST(:blogger_id AS uuid)
                            AND e.event_type='negotiation.manager_rejected'
                          UNION ALL
                          SELECT n.id,n.pr_id,n.status,n.style_id,n.goods_main_id,
                                 n.platform,n.quote_amount,COALESCE(n.reviewed_at,n.updated_at),
                                 n.review_opinion,0
                          FROM negotiation n
                          WHERE n.tenant_id=CAST(:tenant_id AS uuid)
                            AND n.blogger_id=CAST(:blogger_id AS uuid)
                            AND n.status IN ('审核驳回','已取消')
                            AND NOT EXISTS (SELECT 1 FROM line_event e
                              WHERE e.tenant_id=n.tenant_id AND e.negotiation_id=n.id
                                AND e.event_type='negotiation.manager_rejected')
                        )
                        SELECT n.id AS negotiation_id,n.pr_id,n.status,
                               COALESCE(u.display_name,u.username) AS pr_name,
                               n.rejected_at,s.style_code,
                               COALESCE(NULLIF(BTRIM(g.short_name),''),
                                        NULLIF(BTRIM(s.short_name),''),s.style_name)
                                 AS display_short_name,
                               n.platform,n.quote_amount,n.opinion,COUNT(*) OVER () AS total
                        FROM rejected n
                        LEFT JOIN "user" u ON u.id=n.pr_id
                        LEFT JOIN style s ON s.id=n.style_id
                        LEFT JOIN goods_main g ON g.id=n.goods_main_id
                        ORDER BY n.rejected_at DESC,n.seq DESC,n.id DESC
                        LIMIT CAST(:limit AS integer)
                        """
                    ),
                    {"tenant_id": tenant_id, "blogger_id": blogger_id, "limit": limit},
                )
            )
            .mappings()
            .all()
        )
        total = int(rows[0]["total"]) if rows else 0
        return [dict(r) for r in rows], total

    async def count_items_by_sku(self, sku_id: UUID) -> int:
        """引用这个 SKU 的谈款张数（明细 ``negotiation_item.sku_id``，SKU 删除前的引用检查，7.8）；租户隔离由 RLS 保证。"""
        stmt = select(func.count(func.distinct(NegotiationItem.negotiation_id))).where(
            NegotiationItem.sku_id == sku_id
        )
        return int((await self._session.execute(stmt)).scalar_one())

    # ----------------------- write ----------------------- #

    def add(self, negotiation: Negotiation) -> None:
        self._session.add(negotiation)

    async def style_exists(self, style_id: UUID) -> bool:
        row = (
            await self._session.execute(
                text("SELECT 1 FROM style WHERE id = :sid AND is_deleted = false"),
                {"sid": style_id},
            )
        ).first()
        return row is not None

    async def goods_contains_style(self, *, goods_main_id: UUID, style_id: UUID) -> bool:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT 1 FROM goods_style_item
                    WHERE goods_main_id = :gid AND style_id = :sid AND is_active = true
                    """
                ),
                {"gid": goods_main_id, "sid": style_id},
            )
        ).first()
        return row is not None

    async def count_by_status(
        self, *, tenant_id: UUID, viewer_id: UUID, see_all: bool, overdue_cutoff: datetime
    ) -> tuple[dict[str, int], int]:
        """各状态的单据数（与列表同一可见范围），外加主管待审超 36 小时的数，给前端做 Tab 角标。"""
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT n.status, COUNT(*) AS n,
                           COUNT(*) FILTER (WHERE {_OVERDUE}) AS overdue
                    FROM negotiation n
                    WHERE n.tenant_id = :tenant_id AND {_VISIBLE}
                    GROUP BY n.status
                    """  # noqa: S608  插值只有模块常量，用户输入走绑定参数
                ),
                {
                    "tenant_id": tenant_id,
                    "viewer_id": viewer_id,
                    "see_all": see_all,
                    "overdue_cutoff": overdue_cutoff,
                },
            )
        ).all()
        return {str(r[0]): int(r[1]) for r in rows}, sum(int(r[2]) for r in rows)

    async def update_state(
        self,
        *,
        negotiation_id: UUID,
        tenant_id: UUID,
        from_statuses: Sequence[str],
        values: Mapping[str, Any],
        to_status: str | None = None,
        pr_id: UUID | None = None,
        rejection_cutoff: datetime | None = None,
    ) -> Negotiation | None:
        """条件 UPDATE（3.1、D4）：``WHERE id AND tenant_id AND status = ANY(from) [AND pr_id] RETURNING``。

        ``to_status`` 为 None 时状态不变（N2 编辑）。0 行 → None，service 抛 409 ``NEGOTIATION_STATE_CONFLICT``。
        RETURNING 可能命中会话里的旧实例，refresh 一次反映库里的值（同推广单 ``update_state``）。
        """
        conds = [
            Negotiation.id == negotiation_id,
            Negotiation.tenant_id == tenant_id,
            Negotiation.status.in_(list(from_statuses)),
        ]
        if pr_id is not None:
            conds.append(Negotiation.pr_id == pr_id)
        if rejection_cutoff is not None:
            conds.append(
                func.coalesce(Negotiation.reviewed_at, Negotiation.updated_at) > rejection_cutoff
            )
        new_values: dict[str, Any] = dict(values)
        if to_status is not None:
            new_values["status"] = to_status
        new_values["updated_at"] = func.now()
        stmt = (
            update(Negotiation)
            .where(*conds)
            .values(**new_values)
            .returning(Negotiation)
            .execution_options(synchronize_session=False)
        )
        row = (await self._session.execute(stmt)).fetchone()
        if row is None:
            return None
        negotiation: Negotiation = row[0]
        await self._session.refresh(negotiation)
        return negotiation

    async def replace_items(
        self,
        *,
        tenant_id: UUID,
        negotiation_id: UUID,
        rows: Sequence[ItemRow],
    ) -> None:
        """明细整组替换：删旧行，按 ``rows`` 顺序插（``sort_order`` 从 0，``sku_id`` 可空）。不提交。"""
        await self._session.execute(
            delete(NegotiationItem).where(NegotiationItem.negotiation_id == negotiation_id)
        )
        for order, row in enumerate(rows):
            style_id, sku_id = row[:2]
            self._session.add(
                NegotiationItem(
                    tenant_id=tenant_id,
                    negotiation_id=negotiation_id,
                    component_key=component_of(row),
                    style_id=style_id,
                    sku_id=sku_id,
                    sort_order=order,
                )
            )
        await self._session.flush()

    async def others_in_progress(
        self,
        *,
        tenant_id: UUID,
        blogger_id: UUID,
        viewer_id: UUID,
        exclude_negotiation_id: UUID | None = None,
    ) -> builtins.list[Mapping[str, Any]]:
        """同一博主别的 PR 在谈的单（7c-16）：``pr_id`` ≠ 当前用户、状态在 ``IN_PROGRESS_STATUSES``。

        不受可见范围限制，只投影同事姓名、状态、更新时间（不回 id 与内容）。
        ``exclude_negotiation_id``：编辑时排除正在编辑的这张。
        """
        stmt = (
            select(
                func.coalesce(User.display_name, User.username).label("pr_name"),
                Negotiation.status,
                Negotiation.updated_at,
            )
            .join(User, User.id == Negotiation.pr_id)
            .where(
                Negotiation.tenant_id == tenant_id,
                Negotiation.blogger_id == blogger_id,
                Negotiation.pr_id != viewer_id,
                Negotiation.status.in_(IN_PROGRESS_STATUSES),
            )
            .order_by(Negotiation.updated_at.desc(), Negotiation.id)
        )
        if exclude_negotiation_id is not None:
            stmt = stmt.where(Negotiation.id != exclude_negotiation_id)
        return [dict(r) for r in (await self._session.execute(stmt)).mappings().all()]


__all__ = ["IN_PROGRESS_STATUSES", "NegotiationItemView", "NegotiationRepository"]
