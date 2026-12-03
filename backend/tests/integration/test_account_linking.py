"""谈款追加真实账号：本人认领边界、主管能力与原报价保持。"""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.exceptions import PermissionDeniedError, ResourceNotFoundError, ValidationError
from app.core.tenancy import support_readonly_ctx, tenant_id_ctx
from app.modules.blogger.account_models import BloggerAccountQuote
from app.modules.blogger.account_schemas import AccountGroupInput, AccountQuoteInput
from app.modules.blogger.account_service import AccountGroupService
from app.modules.blogger.claim_models import BloggerClaim
from tests.integration.test_account_groups import deny
from tests.integration.test_settlement_routing import _call

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


async def claim(session, tenant, user, *accounts):
    for account in accounts:
        session.add(
            BloggerClaim(
                tenant_id=tenant.id,
                blogger_id=account.id,
                pr_id=user.id,
                operated_by=user.id,
                method="self_claim",
            )
        )
    await session.flush()


@pytest.mark.parametrize("enabled", [False, True])
async def test_pr_can_append_only_claimed_real_accounts_without_group_or_quote_edit(
    session, tenant_a, flow_users, blogger_factory, enabled
):
    if enabled:
        tenant_a.blogger_claims_enabled_at = datetime.now(UTC)
    a = await blogger_factory.blogger(platform="抖音")
    b = await blogger_factory.blogger(platform="小红书")
    c = await blogger_factory.blogger(platform="抖音")
    await claim(session, tenant_a, flow_users.pr, a, b, c)
    service = AccountGroupService(session)
    assert (await service.view(a.id, flow_users.pr)).can_link_accounts
    result = await service.link_account(a.id, b.id, flow_users.pr)
    gid = result.group.id
    assert set(result.group.account_ids) == {a.id, b.id}
    assert not result.can_manage and not result.can_write_quote
    assert result.can_create_account
    assert result.new_account_requires_work_wechat == enabled
    await service.save_quote(
        gid, AccountQuoteInput(account_ids=[a.id, b.id], amount=123), flow_users.pr_manager
    )
    original = await service.resolve_snapshot(a.id, [a.id, b.id], flow_users.pr)
    result = await service.link_account(a.id, c.id, flow_users.pr)
    assert set(result.group.account_ids) == {a.id, b.id, c.id}
    assert result.group.name == a.nickname
    again = await service.link_account(a.id, c.id, flow_users.pr)
    assert again.group.account_ids == result.group.account_ids
    quote = await session.scalar(
        select(BloggerAccountQuote).where(BloggerAccountQuote.group_id == gid)
    )
    assert quote.amount == 123 and set(quote.account_ids) == {str(a.id), str(b.id)}
    assert original == await service.resolve_snapshot(a.id, [a.id, b.id], flow_users.pr)
    with pytest.raises(PermissionDeniedError):
        await service.save_group(
            AccountGroupInput(name="不能改名删成员", account_ids=[a.id]), flow_users.pr, gid
        )
    with pytest.raises(PermissionDeniedError):
        await service.save_quote(
            gid, AccountQuoteInput(account_ids=[a.id], amount=999), flow_users.pr
        )


async def test_unclaimed_candidate_and_group_member_cannot_be_changed_by_pr(
    session, tenant_a, flow_users, blogger_factory
):
    tenant_a.blogger_claims_enabled_at = datetime.now(UTC)
    a, b, c = [await blogger_factory.blogger() for _ in range(3)]
    await claim(session, tenant_a, flow_users.pr, a, c)
    service = AccountGroupService(session)
    with pytest.raises(PermissionDeniedError, match="先认领要添加"):
        await service.link_account(a.id, b.id, flow_users.pr)
    assert (await service.view(a.id, flow_users.pr)).group is None
    group = await service.link_account(a.id, b.id, flow_users.pr_manager)
    view = await service.view(a.id, flow_users.pr)
    assert not view.can_link_accounts and "未认领" in view.link_blocked_reason
    option = next(account for account in view.accounts if account.id == b.id)
    assert (
        not option.available_for_new_cooperation and option.unavailable_reason == "请先认领该账号"
    )
    with pytest.raises(PermissionDeniedError, match="现有账号组"):
        await service.link_account(a.id, c.id, flow_users.pr)
    assert (await service.view(a.id, flow_users.pr)).group.account_ids == group.group.account_ids


async def test_link_keeps_tenant_membership_active_and_permission_checks(
    session, tenant_a, tenant_b, flow_users, blogger_factory
):
    a, b, c = [await blogger_factory.blogger() for _ in range(3)]
    other = await blogger_factory.blogger(tenant=tenant_b)
    await claim(session, tenant_a, flow_users.pr, a, b, c)
    service = AccountGroupService(session)
    with pytest.raises(ResourceNotFoundError):
        await service.link_account(a.id, other.id, flow_users.pr_manager)
    b.is_active = False
    await session.flush()
    with pytest.raises(ValidationError, match="停用"):
        await service.link_account(a.id, b.id, flow_users.pr)
    b.is_active = True
    await service.link_account(b.id, c.id, flow_users.pr_manager)
    with pytest.raises(ValidationError, match="其他关联组"):
        await service.link_account(a.id, b.id, flow_users.pr)
    token = support_readonly_ctx.set(True)
    try:
        view = await service.view(a.id, flow_users.admin)
        assert not view.can_link_accounts and not view.can_create_account
        with pytest.raises(PermissionDeniedError):
            await service.link_account(a.id, b.id, flow_users.admin)
    finally:
        support_readonly_ctx.reset(token)
    await deny(session, tenant_a, flow_users.pr, "blogger.*:*")
    assert not (await service.view(a.id, flow_users.pr)).can_link_accounts
    with pytest.raises(PermissionDeniedError):
        await service.link_account(a.id, b.id, flow_users.pr)


async def test_quick_created_account_uses_existing_creation_auto_claim_and_narrow_http_api(
    session, tenant_a, flow_users, blogger_factory
):
    a = await blogger_factory.blogger(platform="小红书")
    await claim(session, tenant_a, flow_users.pr, a)
    created = await _call(
        session,
        flow_users.pr,
        "POST",
        "/api/bloggers/",
        {
            "platform": "抖音",
            "xiaohongshu_id": "actual-account",
            "nickname": "同人第二账号",
            "homepage_url": "https://www.douyin.com/user/test-account",
        },
    )
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]
    assert created.json()["claimed_by_me"] is True
    path = f"/api/bloggers/{a.id}/account-group/accounts"
    response = await _call(session, flow_users.pr, "POST", path, {"account_id": account_id})
    assert response.status_code == 200, response.text
    assert set(response.json()["group"]["account_ids"]) == {str(a.id), account_id}
    invalid = await _call(
        session,
        flow_users.pr,
        "POST",
        path,
        {"account_id": account_id, "name": "不能改组名", "amount": 1},
    )
    assert invalid.status_code == 422
    stored = await session.scalar(
        select(BloggerClaim).where(BloggerClaim.blogger_id == UUID(account_id))
    )
    assert stored.pr_id == flow_users.pr.id and stored.method == "created"
