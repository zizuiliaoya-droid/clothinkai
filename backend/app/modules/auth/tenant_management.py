"""小规模内测的租户管理：明确平台身份、原子开户和启停。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditService
from app.core.exceptions import (
    DuplicateResourceError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ValidationError,
)
from app.core.security.auth import hash_password
from app.core.security.permissions import invalidate_user_permissions_cache
from app.core.tenancy import support_context_ctx, support_readonly_ctx
from app.modules.auth.domain import generate_random_password
from app.modules.auth.models import RefreshToken, Role, Tenant, User, UserRole
from app.modules.auth.platform_access import require_platform_admin
from app.modules.auth.schemas import PageMeta
from app.modules.auth.service import AuthService
from app.modules.auth.tenant_onboarding import TenantDetails, TenantOnboarding, provision_tenant


class TenantView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    name: str
    status: str
    created_at: datetime


class TenantListResponse(BaseModel):
    items: list[TenantView]
    meta: PageMeta


class TenantCreatedResponse(BaseModel):
    tenant: TenantView
    admin_username: str
    initial_password: str
    must_change_password: bool = True


class TenantStatusRequest(BaseModel):
    status: Literal["active", "disabled"]


class TenantAdminView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    username: str
    display_name: str | None
    status: str
    locked_at: datetime | None
    failed_login_count: int
    password_must_change: bool


class TenantAdminListResponse(BaseModel):
    items: list[TenantAdminView]


class TenantAdminPasswordResponse(BaseModel):
    user_id: UUID
    username: str
    temporary_password: str
    must_change_password: bool = True


class TenantManagementService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _authorize(self, actor: User, action: str) -> None:
        if support_readonly_ctx.get() or support_context_ctx.get():
            raise PermissionDeniedError("只读排查会话不能管理租户")
        await require_platform_admin(self.session, actor.id)
        # 平台身份是额外门槛，仍遵守已有用户管理权限和个人拒绝优先。
        permissions = await AuthService(self.session).load_effective_permissions(actor.id)
        if not permissions.has("auth.user", action):
            raise PermissionDeniedError(f"缺少租户管理所需权限 auth.user:{action}")

    async def list(self, actor: User, *, page: int, page_size: int) -> TenantListResponse:
        await self._authorize(actor, "read")
        condition = Tenant.deleted_at.is_(None)
        total = (
            await self.session.execute(select(func.count()).select_from(Tenant).where(condition))
        ).scalar_one()
        rows = (
            (
                await self.session.execute(
                    select(Tenant)
                    .where(condition)
                    .order_by(Tenant.created_at.desc(), Tenant.id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        return TenantListResponse(
            items=[TenantView.model_validate(row) for row in rows],
            meta=PageMeta(page=page, page_size=page_size, total=total),
        )

    async def create(self, actor: User, payload: TenantOnboarding) -> TenantCreatedResponse:
        await self._authorize(actor, "write")
        try:
            result = await provision_tenant(
                self.session, payload, actor_id=actor.id, audit_tenant_id=actor.tenant_id
            )
            tenant = await self.session.get(Tenant, result.tenant_id)
            view = TenantView.model_validate(tenant)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise DuplicateResourceError("租户代码已存在，未覆盖任何账号") from exc
        except ValueError as exc:
            await self.session.rollback()
            raise ValidationError(str(exc)) from exc
        # 只有事务成功提交后才向调用者交付密码。
        return TenantCreatedResponse(
            tenant=view, admin_username=result.username, initial_password=result.initial_password
        )

    async def _tenant(self, tenant_id: UUID, *, lock: bool = False) -> Tenant:
        stmt = select(Tenant).where(Tenant.id == tenant_id, Tenant.deleted_at.is_(None))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        tenant = (await self.session.execute(stmt)).scalar_one_or_none()
        if tenant is None:
            raise ResourceNotFoundError("租户不存在")
        return tenant

    async def update(self, actor: User, tenant_id: UUID, payload: TenantDetails) -> TenantView:
        await self._authorize(actor, "write")
        tenant = await self._tenant(tenant_id, lock=True)
        if tenant.code == "default" and payload.code != "default":
            raise ValidationError("default 租户代码不能修改")
        before = {"code": tenant.code, "name": tenant.name}
        after = payload.model_dump()
        # 包含软删除租户；并发冲突仍由数据库唯一约束兜底。
        duplicate = (
            await self.session.execute(
                select(Tenant.id).where(Tenant.code == payload.code, Tenant.id != tenant_id)
            )
        ).first()
        if duplicate:
            raise DuplicateResourceError("租户代码已存在")
        tenant.code, tenant.name = payload.code, payload.name
        if before != after:
            await AuditService(self.session).log(
                action="tenant_update",
                actor_type="user",
                user_id=actor.id,
                tenant_id=actor.tenant_id,
                resource="tenant",
                resource_id=tenant.id,
                before=before,
                after=after,
            )
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise DuplicateResourceError("租户代码已存在") from exc
        return TenantView.model_validate(tenant)

    @staticmethod
    def _admin_query(tenant_id: UUID) -> Select[tuple[User]]:
        business_admin = (
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.user_id == User.id, UserRole.tenant_id == tenant_id, Role.code == "admin"
            )
            .correlate(User)
            .exists()
        )
        # 无论平台成员是否启用/锁定、是否属于 default，都不在客户维护范围。
        platform_member = (
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id == User.id, Role.code == "platform_admin")
            .correlate(User)
            .exists()
        )
        return select(User).where(
            User.tenant_id == tenant_id, User.deleted_at.is_(None), business_admin, ~platform_member
        )

    async def list_admins(self, actor: User, tenant_id: UUID) -> TenantAdminListResponse:
        await self._authorize(actor, "read")
        await self._tenant(tenant_id)
        rows = (
            (
                await self.session.execute(
                    self._admin_query(tenant_id).order_by(User.username, User.id)
                )
            )
            .scalars()
            .all()
        )
        return TenantAdminListResponse(items=[TenantAdminView.model_validate(row) for row in rows])

    async def _admin(self, tenant_id: UUID, user_id: UUID) -> User:
        await self._tenant(tenant_id, lock=True)
        user = (
            await self.session.execute(
                self._admin_query(tenant_id)
                .where(User.id == user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if user is None:
            raise ResourceNotFoundError("该租户的客户管理员不存在")
        return user

    async def reset_admin_password(
        self, actor: User, tenant_id: UUID, user_id: UUID
    ) -> TenantAdminPasswordResponse:
        await self._authorize(actor, "write")
        user = await self._admin(tenant_id, user_id)
        password = generate_random_password(16)
        now = datetime.now(UTC)
        user.password_hash = hash_password(password)
        user.password_changed_at = now
        user.password_must_change = True
        await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.tenant_id == tenant_id,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await invalidate_user_permissions_cache(str(user.id))
        await AuditService(self.session).log(
            action="tenant_admin_password_reset",
            actor_type="user",
            user_id=actor.id,
            tenant_id=actor.tenant_id,
            resource="user",
            resource_id=user.id,
            after={
                "tenant_id": str(tenant_id),
                "username": user.username,
                "must_change_password": True,
            },
        )
        result = TenantAdminPasswordResponse(
            user_id=user.id, username=user.username, temporary_password=password
        )
        await self.session.commit()
        return result

    async def unlock_admin(self, actor: User, tenant_id: UUID, user_id: UUID) -> TenantAdminView:
        await self._authorize(actor, "write")
        user = await self._admin(tenant_id, user_id)
        before = {
            "locked": user.locked_at is not None,
            "failed_login_count": user.failed_login_count,
        }
        user.locked_at, user.failed_login_count = None, 0
        await AuditService(self.session).log(
            action="tenant_admin_unlock",
            actor_type="user",
            user_id=actor.id,
            tenant_id=actor.tenant_id,
            resource="user",
            resource_id=user.id,
            before=before,
            after={
                "tenant_id": str(tenant_id),
                "username": user.username,
                "locked": False,
                "failed_login_count": 0,
            },
        )
        await self.session.commit()
        return TenantAdminView.model_validate(user)

    async def set_status(self, actor: User, tenant_id: UUID, status: str) -> TenantView:
        await self._authorize(actor, "write")
        tenant = (
            await self.session.execute(
                select(Tenant)
                .where(Tenant.id == tenant_id, Tenant.deleted_at.is_(None))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if tenant is None:
            raise ResourceNotFoundError("租户不存在")
        if tenant.code == "default" and status != "active":
            raise ValidationError("平台管理租户不能停用")
        if tenant.status != status:
            before = tenant.status
            tenant.status = status
            if status == "disabled":
                now = datetime.now(UTC)
                # 停用后旧登录不在再次启用时复活；账号自身状态不改。
                await self.session.execute(
                    update(User).where(User.tenant_id == tenant.id).values(password_changed_at=now)
                )
                await self.session.execute(
                    update(RefreshToken)
                    .where(RefreshToken.tenant_id == tenant.id, RefreshToken.revoked_at.is_(None))
                    .values(revoked_at=now)
                )
            await AuditService(self.session).log(
                action="tenant_status",
                actor_type="user",
                user_id=actor.id,
                tenant_id=actor.tenant_id,
                resource="tenant",
                resource_id=tenant.id,
                before={"status": before},
                after={"code": tenant.code, "status": status},
            )
        await self.session.commit()
        return TenantView.model_validate(tenant)
