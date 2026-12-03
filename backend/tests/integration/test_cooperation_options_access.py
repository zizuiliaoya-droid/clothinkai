"""PR可选单品/套装，不能因此读取商品成本或其他租户。"""

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.db import get_session
from app.core.tenancy import tenant_id_ctx
from app.main import app
from app.modules.auth.deps import get_current_perms, get_current_user_active
from app.modules.auth.service import AuthService
from tests.integration.test_shared_sales_links import goods

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_pr_can_choose_goods_without_cost_or_management_access(
    session,
    tenant_a,
    tenant_b,
    flow_users,
    product_factory,
):
    tok = tenant_id_ctx.set(tenant_a.id)
    try:
        style = await product_factory.style(short_name="可搜简称")
        own = await goods(session, tenant_a, [style], "本客户商品")
        other_style = await product_factory.style(tenant=tenant_b)
        token = tenant_id_ctx.set(tenant_b.id)
        other = await goods(session, tenant_b, [other_style], "别的客户商品")
        tenant_id_ctx.reset(token)
        user = flow_users.pr
        perms = await AuthService(session).load_effective_permissions(user.id)
        await session.commit()

        async def session_override():
            yield session

        overrides = {
            get_session: session_override,
            get_current_user_active: lambda: user,
            get_current_perms: lambda: perms,
        }
        app.dependency_overrides.update(overrides)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                listing = await client.get(
                    "/api/goods/cooperation-options", params={"keyword": "可搜简称"}
                )
                assert listing.status_code == 200, listing.text
                assert [row["id"] for row in listing.json()["items"]] == [str(own.id)]
                detail = await client.get(f"/api/goods/cooperation-options/{own.id}")
                assert detail.status_code == 200
                assert detail.json()["total_cost"] is None
                assert all(row["single_goods_cost"] is None for row in detail.json()["items"])
                assert (await client.get(f"/api/goods/{own.id}/sales-links")).status_code == 200
                assert (await client.get(f"/api/goods/{own.id}")).status_code == 403
                assert (
                    await client.get(f"/api/goods/cooperation-options/{other.id}")
                ).status_code == 404
        finally:
            for key in overrides:
                app.dependency_overrides.pop(key, None)
    finally:
        tenant_id_ctx.reset(tok)
