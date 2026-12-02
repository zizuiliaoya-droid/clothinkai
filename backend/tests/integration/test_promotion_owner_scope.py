"""推广本人范围覆盖列表、直连详情及关联操作；管理和多角色范围保持。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import AppException
from app.core.tenancy import tenant_id_ctx
from app.modules.promotion.freight_schemas import FreightListFilters, FreightSubmitRequest
from app.modules.promotion.freight_service import ReturnFreightService, lock_freight_context
from app.modules.promotion.schemas import PromotionListFilters
from app.modules.promotion.service import PromotionService
from app.modules.urge.schemas import UrgeTaskListFilters
from app.modules.urge.service import UrgeService
from tests.integration import test_return_freight as _freight
from tests.integration.test_settlement_routing import _call

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
freight_promotion = _freight.freight_promotion


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


@pytest.fixture
async def rows(session, flow_users, product_factory, blogger_factory, promotion_factory):
    style = await product_factory.style()
    blogger = await blogger_factory.blogger(nickname="合作博主甲", wechat="private-wechat")
    mine = await promotion_factory.promotion(style=style, blogger=blogger, pr=flow_users.pr)
    other = await promotion_factory.promotion(style=style, blogger=blogger, pr=flow_users.pr2)
    return SimpleNamespace(style=style, blogger=blogger, mine=mine, other=other)


async def test_list_counts_and_public_blogger_details_use_same_owner_scope(
    session, flow_users, rows
):
    service = PromotionService(session)
    service._repo.blogger_public_details = AsyncMock(wraps=service._repo.blogger_public_details)
    page = await service.list_promotions(
        filters=PromotionListFilters(pr_id=flow_users.pr2.id),
        page=1,
        page_size=20,
        user=flow_users.pr,
    )
    assert page.total == 1 and [p.id for p in page.items] == [rows.mine.id]
    service._repo.blogger_public_details.assert_awaited_once()
    assert page.items[0].blogger_nickname == rows.blogger.nickname
    assert page.items[0].blogger_account == rows.blogger.xiaohongshu_id
    assert page.items[0].blogger_platform == rows.blogger.platform
    assert "private-wechat" not in page.model_dump_json()
    counts = await service.stage_counts(
        PromotionListFilters(pr_id=flow_users.pr2.id), flow_users.pr
    )
    assert counts.total == 1
    own = await _call(session, flow_users.pr, "GET", f"/api/promotions/{rows.mine.id}")
    assert own.status_code == 200 and own.json()["blogger_nickname"] == rows.blogger.nickname


async def test_other_pr_direct_reads_writes_and_timeline_are_not_accessible(
    session, flow_users, rows
):
    for method, path, body in (
        ("GET", f"/api/promotions/{rows.other.id}", None),
        ("PATCH", f"/api/promotions/{rows.other.id}", {"remark": "不可修改"}),
        ("GET", f"/api/promotions/{rows.other.id}/amount-log", None),
        ("GET", f"/api/lines/{rows.other.line_id}/events", None),
        ("GET", f"/api/urge/promotions/{rows.other.id}/records", None),
    ):
        response = await _call(session, flow_users.pr, method, path, body)
        assert response.status_code == 404, (path, response.text)
    with pytest.raises(AppException) as qr:
        await PromotionService(session)._load_payment_qr_target(rows.other.id, flow_users.pr)
    assert qr.value.status_code == 404
    with pytest.raises(AppException) as freight:
        await lock_freight_context(session, rows.other.id, flow_users.pr)
    assert freight.value.status_code == 404


async def test_manager_operations_and_pr_finance_union_keep_management_scope(
    session, tenant_a, flow_users, rows, factory, pr_role, finance_role
):
    union = await factory.user(tenant_a, roles=[pr_role, finance_role])
    for user in (flow_users.pr_manager, flow_users.admin, flow_users.operations, union):
        service = PromotionService(session)
        page = await service.list_promotions(
            filters=PromotionListFilters(), page=1, page_size=20, user=user
        )
        assert {p.id for p in page.items} == {rows.mine.id, rows.other.id}
        assert (await service.get_promotion(rows.other.id, user)).id == rows.other.id


async def test_urge_task_records_batch_and_dashboard_follow_promotion_owner(
    session, flow_users, rows
):
    service = UrgeService(session)
    mine = await service.urge_once(rows.mine.id, flow_users.pr_manager)
    other = await service.urge_once(rows.other.id, flow_users.pr_manager)
    tasks, total = await service.list_tasks(UrgeTaskListFilters(), flow_users.pr)
    assert total == 1 and [t.id for t in tasks] == [mine.id]
    dashboard = await service.dashboard(flow_users.pr)
    assert dashboard.pending == 1 and dashboard.urged_this_week == 1
    for run in (
        service.get_task_detail(other.id, flow_users.pr),
        service.urge_once(rows.other.id, flow_users.pr),
        service.close_task(other.id, flow_users.pr),
        service.complete_task(other.id, flow_users.pr),
    ):
        with pytest.raises(AppException) as error:
            await run
        assert error.value.status_code == 404
    batch = await service.urge_batch(rows.style.id, flow_users.pr)
    assert batch.urged_count == 1 and batch.task_ids == [mine.id]
    assert len(await service.get_records_for_promotion(rows.mine.id, flow_users.pr)) == 2


async def test_freight_direct_detail_keeps_finance_access_but_rejects_other_pr(
    session, flow_users, freight_promotion
):
    service = ReturnFreightService(session)
    created = await service.submit(freight_promotion.id, FreightSubmitRequest(), flow_users.pr)
    with pytest.raises(AppException) as denied:
        await service.get(created.id, flow_users.pr2)
    assert denied.value.status_code == 404
    assert (await service.get(created.id, flow_users.finance)).id == created.id
    page = await service.page(FreightListFilters(), page=1, page_size=20, user=flow_users.finance)
    assert page.total == 1 and page.items[0].id == created.id
