# ruff: noqa: F811
"""Two independent transactions prove deduplication and shipping/adjustment exclusion."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from app.core.exceptions import AppException
from app.core.tenancy import tenant_id_ctx
from app.modules.auth.models import User
from app.modules.negotiation.conditions import CooperationConditionsService
from app.modules.negotiation.models import Negotiation
from app.modules.negotiation.schemas import CooperationConditionsRequest, NegotiationCreate
from app.modules.negotiation.service import NegotiationService
from app.modules.promotion.models import Promotion
from app.modules.promotion.schemas import PromotionWarehouseWaybillRequest
from app.modules.promotion.service import PromotionService
from tests.concurrency import run_concurrently
from tests.conftest import purge_negotiations
from tests.integration.test_negotiation_two_level import world  # noqa: F401
from tests.integration.test_promotion_deactivate_concurrency import session, tenant_a  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("race", ["create", "cancel_submit", "adjust_ship"])
async def test_only_one_conflicting_transition_wins(engine, session, flow_users, world, race):
    tid, pr, warehouse = flow_users.tenant.id, flow_users.pr.id, flow_users.warehouse.id
    token = tenant_id_ctx.set(tid)
    ids = []
    nid = pid = None
    sku_id, blogger_id, style_id = world.sku.id, world.blogger.id, world.style.id
    try:
        if race == "cancel_submit":
            n = await world.make(flow_users.pr, "审核驳回", reviewed_at=datetime.now(UTC))
            nid = n.id
            ids.append(nid)
        if race == "adjust_ship":
            n = await world.make(flow_users.pr, "已定稿")
            nid, pid = n.id, n.promotion_id
            ids.append(nid)
            p = await session.get(Promotion, pid)
            p.cooperation_mode = "寄拍"
            p.ship_status = "待打单"
            p.quote_amount = 300
            p.approved_conditions = {"cooperation_mode": "寄拍", "quote_amount": "300"}
        await session.commit()
        barrier = asyncio.Barrier(2)

        async def attempt(s, i):
            user = await s.get(User, warehouse if race == "adjust_ship" and i else pr)
            await asyncio.wait_for(barrier.wait(), 10)
            try:
                if race == "create":
                    await NegotiationService(s).create(
                        NegotiationCreate(
                            blogger_id=blogger_id,
                            style_id=style_id,
                            cooperation_mode="寄拍",
                            quote_amount=100,
                        ),
                        user,
                    )
                elif race == "cancel_submit":
                    if i:
                        await NegotiationService(s).submit(nid, user)
                    else:
                        await NegotiationService(s).cancel_rejected(nid, "并发取消", user)
                elif i:
                    await PromotionService(s).update_warehouse_waybill(
                        pid,
                        PromotionWarehouseWaybillRequest(courier="顺丰", waybill="SF1206"),
                        user,
                    )
                else:
                    await CooperationConditionsService(s).change(
                        "promotion",
                        pid,
                        CooperationConditionsRequest(
                            cooperation_mode="送拍", quote_amount=200, reason="变更方案"
                        ),
                        user,
                    )
                return "ok"
            except AppException as exc:
                await s.rollback()
                return exc.code

        result = await run_concurrently(engine, 2, attempt, tenant_id=tid)
        assert result.count("ok") == 1, result
        if race == "create":
            assert "COOPERATION_DUPLICATE" in result
        if race == "adjust_ship":
            state = (
                await session.execute(
                    text("SELECT cooperation_mode, ship_status FROM promotion WHERE id=:id"),
                    {"id": pid},
                )
            ).one()
            assert tuple(state) in [("送拍", "待打单"), ("寄拍", "已发货")]
    finally:
        await session.rollback()
        ids = list(
            (
                await session.scalars(select(Negotiation.id).where(Negotiation.tenant_id == tid))
            ).all()
        )
        await purge_negotiations(session, ids)
        await session.execute(text("DELETE FROM notification WHERE tenant_id=:t"), {"t": tid})
        await session.execute(text("DELETE FROM sku WHERE id=:id"), {"id": sku_id})
        await session.commit()
        tenant_id_ctx.reset(token)
