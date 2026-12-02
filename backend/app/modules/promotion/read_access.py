"""推广详情单条 / 报表批量读取共用的权限与数据范围；不采用 Timeline 授权。"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.exceptions import PermissionDeniedError
from app.core.security.permissions import EffectivePermissions
from app.modules.flow.matrix import FlowActor
from app.modules.promotion.exceptions import PromotionNotFoundError
from app.modules.promotion.models import Promotion


def can_read_promotion(perms: EffectivePermissions) -> bool:
    return perms.has("promotion", "read")


def only_own_promotions(perms: EffectivePermissions, role_codes: frozenset[str]) -> bool:
    """普通 PR 只看本人；多角色的管理范围仍以现有有效权限为准。"""
    return "pr" in role_codes and not perms.has("negotiation_all", "read")


def require_promotion_owner(promotion: Promotion, actor: FlowActor) -> None:
    if (
        only_own_promotions(actor.perms, actor.field_ctx.role_codes)
        and promotion.pr_id != actor.user_id
    ):
        raise PromotionNotFoundError()


def _read_conditions(
    tenant_id: UUID, perms: EffectivePermissions, role_codes: frozenset[str]
) -> tuple[ColumnElement[bool], ...]:
    conditions: tuple[ColumnElement[bool], ...] = (
        Promotion.tenant_id == tenant_id,
        Promotion.is_active.is_(True),
    )
    if only_own_promotions(perms, role_codes):
        conditions += (Promotion.pr_id == UUID(perms.user_id),)
    return conditions


class PromotionReadAccess:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self,
        promotion_id: UUID,
        *,
        tenant_id: UUID,
        perms: EffectivePermissions,
        role_codes: frozenset[str],
    ) -> Promotion | None:
        if not can_read_promotion(perms):
            raise PermissionDeniedError(
                details={"required_scope": "promotion", "required_action": "read"}
            )
        stmt = select(Promotion).where(
            *_read_conditions(tenant_id, perms, role_codes), Promotion.id == promotion_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def visible_ids(
        self,
        ids: Sequence[UUID],
        *,
        tenant_id: UUID,
        perms: EffectivePermissions,
        role_codes: frozenset[str],
    ) -> set[UUID]:
        if not ids or not can_read_promotion(perms):
            return set()
        stmt = select(Promotion.id).where(
            *_read_conditions(tenant_id, perms, role_codes), Promotion.id.in_(ids)
        )
        return set((await self._session.execute(stmt)).scalars().all())
