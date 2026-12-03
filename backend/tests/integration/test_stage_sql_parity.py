"""推广单派生阶段：Python ``compute_stage`` 与 SQL ``stage_sql_expr`` 穷举对拍（流程线 3.8）。

PR-6 的离散输入：发布 5 × 召回 4 × 结款 7 × 发货 4（含 NULL）× 启用 2 × 排期相对今天 6 档
× 复盘 4 × 已录 2 × 发布日相对今天 3 档 = 161,280 组，每列一个数组参数、``unnest`` 一次算完（不插表）。
PR-7 补完结（``completed_at``）时同步加维度、复盘收成 3 档。
场景有效性：22 个阶段名每个至少命中一次（「已完结」此时靠过渡规则 D8 命中）——
防止「两边都没走到」的假绿。
"""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import tenant_id_ctx
from app.modules.metric_config.settings import PlatformMetricSettings
from app.modules.promotion.enums import (
    PublishStatus,
    RecallStatus,
    RetroStatus,
    SettlementStatus,
    ShipStatus,
)
from app.modules.promotion.repository import PromotionListFilters as RepoFilters
from app.modules.promotion.repository import PromotionRepository
from app.modules.promotion.stage_calculator import (
    METRICS_WAIT_DAYS,
    PROMOTION_STAGES,
    compute_stage,
    stage_sql_expr,
)
from app.modules.promotion.urge_calculator import UrgeThresholds, get_today

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TH = UrgeThresholds(urge_days=10, important_days=3)
RECORDED = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)

Combo = tuple[
    str, str, str, str | None, bool, date | None, str, datetime | None, date | None, datetime | None
]


def _sched_tiers(today: date) -> list[date | None]:
    """排期 6 档：未排期 / 档期内 / 催发边界 / 重要催发边界 / 当天 / 超时。"""
    return [
        None,
        today + timedelta(days=TH.urge_days + 1),
        today + timedelta(days=TH.urge_days),
        today + timedelta(days=TH.important_days),
        today,
        today - timedelta(days=1),
    ]


def _publish_tiers(today: date) -> list[date | None]:
    """发布日 3 档：没有 / 恰满 7 天（发布日 + 7 = 今天）/ 差一天。"""
    return [
        None,
        today - timedelta(days=METRICS_WAIT_DAYS),
        today - timedelta(days=METRICS_WAIT_DAYS - 1),
    ]


def _combos(today: date) -> list[Combo]:
    return list(
        itertools.product(
            [s.value for s in PublishStatus],
            [s.value for s in RecallStatus],
            [s.value for s in SettlementStatus],
            [None, *(s.value for s in ShipStatus)],
            [True, False],
            _sched_tiers(today),
            [s.value for s in RetroStatus],
            [None, RECORDED],
            _publish_tiers(today),
            [None, RECORDED],
        )
    )


async def _sql_stages(session: AsyncSession, combos: list[Combo], today: date) -> list[str]:
    cols = list(zip(*combos, strict=True))
    sql = text(
        f"""
        SELECT t.i, {stage_sql_expr()} AS stage
        FROM unnest(
            CAST(:i AS integer[]),
            CAST(:pub AS text[]),
            CAST(:rec AS text[]),
            CAST(:stl AS text[]),
            CAST(:ship AS text[]),
            CAST(:act AS boolean[]),
            CAST(:sched AS date[]),
            CAST(:retro AS text[]),
            CAST(:recorded AS timestamptz[]),
            CAST(:published AS date[]),
            CAST(:completed AS timestamptz[])
        ) AS t(i, publish_status, recall_status, settlement_status, ship_status,
               is_active, scheduled_publish_date, retro_status, metrics_recorded_at,
               actual_publish_date, completed_at)
        ORDER BY t.i
        """
    )
    rows = (
        await session.execute(
            sql,
            {
                "i": list(range(len(combos))),
                "pub": list(cols[0]),
                "rec": list(cols[1]),
                "stl": list(cols[2]),
                "ship": list(cols[3]),
                "act": list(cols[4]),
                "sched": list(cols[5]),
                "retro": list(cols[6]),
                "recorded": list(cols[7]),
                "published": list(cols[8]),
                "completed": list(cols[9]),
                "today": today,
                **TH.sql_params(),
            },
        )
    ).all()
    assert [r[0] for r in rows] == list(range(len(combos)))
    return [r[1] for r in rows]


def _py_stages(combos: list[Combo], today: date) -> list[str]:
    return [
        compute_stage(
            publish_status=pub,
            recall_status=rec,
            settlement_status=stl,
            ship_status=ship,
            is_active=act,
            retro_status=retro,
            metrics_recorded_at=recorded,
            completed_at=completed,
            actual_publish_date=published,
            scheduled_publish_date=sched,
            today=today,
            thresholds=TH,
        )
        for pub, rec, stl, ship, act, sched, retro, recorded, published, completed in combos
    ]


async def test_python_and_sql_agree_on_every_combo(session: AsyncSession) -> None:
    today = get_today()
    combos = _combos(today)
    assert len(combos) == 241_920
    py = _py_stages(combos, today)
    sql = await _sql_stages(session, combos, today)
    mismatches = [
        f"{combos[i]!r}: py={p!r} sql={s!r}"
        for i, (p, s) in enumerate(zip(py, sql, strict=True))
        if p != s
    ]
    assert not mismatches, "FLOW7_FAULT_EXPECTED:stage_sql\n" + "\n".join(mismatches[:20])
    # 场景有效性：22 个阶段全命中、没有矩阵外的名字
    hit = set(py)
    # 旧离散状态组合不含账号发布维度；新待补发布在实库统一发布测试中单独对拍。
    assert len(PROMOTION_STAGES) == 23
    assert hit == set(PROMOTION_STAGES) - {
        "待补发布"
    }, f"缺 {sorted(set(PROMOTION_STAGES) - hit)}，多 {sorted(hit - set(PROMOTION_STAGES))}"


async def test_list_with_cte_carries_stage(
    session: AsyncSession,
    tenant_a: Any,
    factory: Any,
    admin_role: Any,
    product_factory: Any,
    blogger_factory: Any,
    promotion_factory: Any,
) -> None:
    """列表 CTE 算出的 ``stage`` 与 Python 版逐行相等（覆盖 JOIN 了款式的那层不歧义）。"""
    today = get_today()
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        pr = await factory.user(tenant_a, roles=[admin_role])
        style = await product_factory.style(style_code="STAGE_CTE")
        blogger = await blogger_factory.blogger()
        settled: dict[str, Any] = {"publish_status": "已发布", "settlement_status": "已结款"}
        cases: list[dict[str, Any]] = [
            {"ship_status": "待发货"},
            {"ship_status": "待打单", "publish_status": "异常"},
            {"scheduled_publish_date": today - timedelta(days=2)},
            {"is_active": False, "ship_status": "待发货"},
            {"publish_status": "已发布", "settlement_status": "待付款"},
            {"publish_status": "已取消", "recall_status": "召回成功", "completed_at": RECORDED},
            {"publish_status": "已发布", "settlement_status": "未核查"},
            {"publish_status": "已发布", "settlement_status": "结款驳回"},
            {"publish_status": "已发布", "settlement_status": "已付款"},
            {**settled, "actual_publish_date": today - timedelta(days=METRICS_WAIT_DAYS - 1)},
            {**settled, "actual_publish_date": today - timedelta(days=METRICS_WAIT_DAYS)},
            {**settled, "metrics_recorded_at": RECORDED, "retro_status": "待复盘"},
            {
                **settled,
                "metrics_recorded_at": RECORDED,
                "retro_status": "已完成",
                "completed_at": RECORDED,
            },
        ]
        expected: dict[Any, str] = {}
        for kw in cases:
            # 工厂默认编号只有 3 位随机，一次建十几张会撞唯一键：给足 8 位
            p = await promotion_factory.promotion(
                style=style,
                blogger=blogger,
                pr=pr,
                internal_code=f"DESG{uuid4().hex[:8].upper()}",
                **kw,
            )
            expected[p.id] = compute_stage(
                publish_status=p.publish_status,
                recall_status=p.recall_status,
                settlement_status=p.settlement_status,
                ship_status=p.ship_status,
                is_active=p.is_active,
                retro_status=p.retro_status,
                metrics_recorded_at=p.metrics_recorded_at,
                completed_at=p.completed_at,
                actual_publish_date=p.actual_publish_date,
                scheduled_publish_date=p.scheduled_publish_date,
                today=today,
                thresholds=TH,
            )
        rows, _total = await PromotionRepository(session).list_with_cte(
            tenant_id=tenant_a.id,
            filters=RepoFilters(is_active=None),  # 默认只列启用的，停用那张也要看
            page=1,
            page_size=100,
            today=today,
            urge_threshold_days=TH.urge_days,
            important_threshold_days=TH.important_days,
            metric_settings=PlatformMetricSettings.defaults(),
        )
        got = {r.promotion.id: r.stage for r in rows if r.promotion.id in expected}
        assert got == expected
        assert set(expected.values()) == {
            "待推送仓库",
            "待仓库发货",
            "超时",
            "已停用",
            "待财务付款",
            "已完结 · 召回",
            "状态异常",
            "结款驳回 · 待重提",
            "待传结款截图",
            "待满 7 天",
            "待录 7 天数据",
            "待复盘",
            "已完结",
        }
    finally:
        tenant_id_ctx.reset(token)
