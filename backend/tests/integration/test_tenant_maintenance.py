"""平台维护的目标边界、独立重置/解锁及审计。"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from app.core.exceptions import PermissionDeniedError, TokenInvalidError
from app.core.security.auth import hash_password, verify_password
from app.core.tenancy import support_readonly_ctx
from app.modules.auth.deps import get_current_user
from app.modules.auth.models import (
    AuditLog,
    Permission,
    RefreshToken,
    UserPermissionOverride,
    UserRole,
)
from app.modules.auth.schemas import LoginRequest
from app.modules.auth.service import AuthService
from app.modules.auth.tenant_management import TenantManagementService
from tests.integration.test_auth_login import PASSWORD
from tests.integration.test_auth_login import stub_cache as login_cache_fixture
from tests.integration.test_tenant_management import context, request, users

stub_cache = login_cache_fixture
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_edit_unique_code_name_and_default_protection(
    session, factory, tenant_a, tenant_b, admin_role
):
    accounts = await users(session, factory, tenant_a, admin_role)
    actor = accounts.platform
    original_code = tenant_a.code
    payload = {"name": "修改后的客户", "code": original_code + "_new"}
    response = await request(session, actor, "PUT", f"/api/tenants/{tenant_a.id}", payload)
    assert response.status_code == 200, response.text
    assert response.json()["name"] == payload["name"]
    with context(actor):
        audit = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.action == "tenant_update", AuditLog.resource_id == str(tenant_a.id)
                )
            )
        ).scalar_one()
        assert audit.user_id == actor.id and audit.before["code"] == original_code
        assert audit.after == payload
    for change, expected in [
        ({"name": "duplicate", "code": tenant_b.code}, 409),
        ({"name": "invalid", "code": "has spaces"}, 422),
        ({"name": " ", "code": "valid"}, 422),
    ]:
        response = await request(session, actor, "PUT", f"/api/tenants/{tenant_a.id}", change)
        assert response.status_code == expected, response.text
    response = await request(
        session,
        actor,
        "PUT",
        f"/api/tenants/{actor.tenant_id}",
        {"name": "平台", "code": "renamed"},
    )
    assert response.status_code == 422
    response = await request(
        session,
        actor,
        "PUT",
        f"/api/tenants/{actor.tenant_id}",
        {"name": "平台新名", "code": "default"},
    )
    assert response.status_code == 200


async def test_admin_list_and_target_boundaries(session, factory, tenant_a, tenant_b, admin_role):
    accounts = await users(session, factory, tenant_a, admin_role)
    actor = accounts.platform
    with context():
        employee = await factory.user(tenant_a)
        outsider = await factory.user(tenant_b, roles=[admin_role])
        hidden = await factory.user(tenant_a, roles=[admin_role, accounts.platform_role])
        hidden.status = "disabled"
        await session.flush()
    response = await request(session, actor, "GET", f"/api/tenants/{tenant_a.id}/admins")
    assert response.status_code == 200, response.text
    assert {row["id"] for row in response.json()["items"]} == {str(accounts.customer.id)}
    assert "password_hash" not in response.text
    for target, tenant in [
        (employee, tenant_a),
        (outsider, tenant_a),
        (hidden, tenant_a),
        (actor, actor),
    ]:
        tenant_id = tenant.id if tenant is not actor else actor.tenant_id
        for operation in ["reset-password", "unlock"]:
            response = await request(
                session, actor, "POST", f"/api/tenants/{tenant_id}/admins/{target.id}/{operation}"
            )
            assert response.status_code == 404, response.text


@pytest.mark.parametrize("operation", ["edit", "list", "reset-password", "unlock"])
async def test_customer_cannot_maintain_tenants(session, factory, tenant_a, admin_role, operation):
    accounts = await users(session, factory, tenant_a, admin_role)
    method, path, payload = (
        "POST",
        f"/api/tenants/{tenant_a.id}/admins/{accounts.customer.id}/{operation}",
        None,
    )
    if operation == "edit":
        method, path, payload = (
            "PUT",
            f"/api/tenants/{tenant_a.id}",
            {"name": "unauthorized", "code": tenant_a.code},
        )
    elif operation == "list":
        method, path = "GET", f"/api/tenants/{tenant_a.id}/admins"
    response = await request(session, accounts.ordinary, method, path, payload)
    assert response.status_code == 403, response.text


async def test_reset_revokes_old_sessions_requires_change_and_preserves_status_lock(
    session, factory, tenant_a, admin_role, stub_cache, monkeypatch
):
    accounts = await users(session, factory, tenant_a, admin_role)
    target, actor = accounts.customer, accounts.platform
    invalidate = AsyncMock()
    monkeypatch.setattr(
        "app.modules.auth.tenant_management.invalidate_user_permissions_cache", invalidate
    )
    with context(), patch("app.modules.auth.service.cache", stub_cache):
        target.password_hash = hash_password(PASSWORD)
        await session.flush()
        access, refresh, _, _ = await AuthService(session).login(
            LoginRequest(tenant_code=tenant_a.code, username=target.username, password=PASSWORD),
            ip="127.0.0.1",
        )
        target.locked_at = datetime.now(UTC)
        target.failed_login_count = 10
        target.status = "disabled"
        lock, stamp = target.locked_at, target.password_changed_at
        other_hash = accounts.ordinary.password_hash
        await session.flush()
    response = await request(
        session, actor, "POST", f"/api/tenants/{tenant_a.id}/admins/{target.id}/reset-password"
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    password = response.json()["temporary_password"]
    with context():
        await session.refresh(target)
        assert verify_password(password, target.password_hash) and target.password_must_change
        assert target.password_changed_at != stamp
        assert (
            target.status == "disabled"
            and target.locked_at == lock
            and target.failed_login_count == 10
        )
        assert accounts.ordinary.password_hash == other_hash
        tokens = (
            (await session.execute(select(RefreshToken).where(RefreshToken.user_id == target.id)))
            .scalars()
            .all()
        )
        assert tokens and all(token.revoked_at is not None for token in tokens)
        audit = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.action == "tenant_admin_password_reset",
                    AuditLog.resource_id == str(target.id),
                )
            )
        ).scalar_one()
        assert audit.user_id == actor.id and audit.after["tenant_id"] == str(tenant_a.id)
        assert password not in str(audit.after) and target.password_hash not in str(audit.after)
        # 恢复锁定/启用状态后，旧登录仍不能复活。
        target.status, target.locked_at = "active", None
        await session.flush()
        with (
            patch("app.modules.auth.deps.is_revoked", return_value=False),
            pytest.raises(TokenInvalidError),
        ):
            await get_current_user(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=access), session
            )
        with (
            patch("app.modules.auth.service.is_revoked", return_value=False),
            pytest.raises(TokenInvalidError),
        ):
            await AuthService(session).refresh(refresh)
        with patch("app.modules.auth.service.cache", stub_cache):
            _, _, _, must_change = await AuthService(session).login(
                LoginRequest(
                    tenant_code=tenant_a.code, username=target.username, password=password
                ),
                ip="127.0.0.1",
            )
            assert must_change
    invalidate.assert_awaited_once_with(str(target.id))


async def test_unlock_only_clears_lock_and_failures(session, factory, tenant_a, admin_role):
    accounts = await users(session, factory, tenant_a, admin_role)
    target, actor = accounts.customer, accounts.platform
    with context():
        target.locked_at, target.failed_login_count, target.status = (
            datetime.now(UTC),
            10,
            "disabled",
        )
        await session.flush()
        before = (target.password_hash, target.password_must_change, target.password_changed_at)
        roles = (
            (await session.execute(select(UserRole.role_id).where(UserRole.user_id == target.id)))
            .scalars()
            .all()
        )
    response = await request(
        session, actor, "POST", f"/api/tenants/{tenant_a.id}/admins/{target.id}/unlock"
    )
    assert response.status_code == 200, response.text
    with context():
        await session.refresh(target)
        assert target.locked_at is None and target.failed_login_count == 0
        assert target.status == "disabled" and before == (
            target.password_hash,
            target.password_must_change,
            target.password_changed_at,
        )
        assert (
            roles
            == (
                await session.execute(select(UserRole.role_id).where(UserRole.user_id == target.id))
            )
            .scalars()
            .all()
        )
        audit = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.action == "tenant_admin_unlock", AuditLog.resource_id == str(target.id)
                )
            )
        ).scalar_one()
        assert audit.user_id == actor.id and audit.before["failed_login_count"] == 10


async def test_personal_write_denial_and_support_context_block_maintenance(
    session, factory, tenant_a, admin_role
):
    accounts = await users(session, factory, tenant_a, admin_role)
    actor = accounts.platform
    with context(actor):
        permission = (
            await session.execute(select(Permission).where(Permission.scope == "auth.user:write"))
        ).scalar_one()
        session.add(
            UserPermissionOverride(
                tenant_id=actor.tenant_id,
                user_id=actor.id,
                permission_id=permission.id,
                effect="revoke",
            )
        )
        await session.flush()
    for method, path, payload in [
        ("PUT", f"/api/tenants/{tenant_a.id}", {"name": "denied", "code": tenant_a.code}),
        ("POST", f"/api/tenants/{tenant_a.id}/admins/{accounts.customer.id}/reset-password", None),
        ("POST", f"/api/tenants/{tenant_a.id}/admins/{accounts.customer.id}/unlock", None),
    ]:
        response = await request(session, actor, method, path, payload)
        assert response.status_code == 403, response.text
    token = support_readonly_ctx.set(True)
    try:
        with pytest.raises(PermissionDeniedError):
            await TenantManagementService(session).list_admins(actor, tenant_a.id)
    finally:
        support_readonly_ctx.reset(token)


async def test_deleted_admin_and_tenant_are_not_maintenance_targets(
    session, factory, tenant_a, admin_role
):
    accounts = await users(session, factory, tenant_a, admin_role)
    actor, target = accounts.platform, accounts.customer
    with context():
        target.deleted_at = datetime.now(UTC)
        await session.flush()
    response = await request(session, actor, "GET", f"/api/tenants/{tenant_a.id}/admins")
    assert response.status_code == 200 and response.json()["items"] == []
    for operation in ["reset-password", "unlock"]:
        response = await request(
            session, actor, "POST", f"/api/tenants/{tenant_a.id}/admins/{target.id}/{operation}"
        )
        assert response.status_code == 404
    with context():
        tenant_a.deleted_at = datetime.now(UTC)
        await session.flush()
    response = await request(session, actor, "GET", f"/api/tenants/{tenant_a.id}/admins")
    assert response.status_code == 404
