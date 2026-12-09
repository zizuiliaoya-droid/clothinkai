"""平台新增路由精确放行；不扩大客户只读/业务写入范围。"""

import pytest

from app.modules.auth.support_policy import platform_request_allowed, support_read_allowed

pytestmark = pytest.mark.unit
TENANT = "/api/tenants/00000000-0000-0000-0000-000000000001"
ADMIN = TENANT + "/admins/00000000-0000-0000-0000-000000000002"


@pytest.mark.parametrize(
    "method,path",
    [
        ("PUT", TENANT),
        ("GET", TENANT + "/admins"),
        ("POST", ADMIN + "/reset-password"),
        ("POST", ADMIN + "/unlock"),
    ],
)
def test_normal_platform_allows_exact_maintenance_routes(method, path):
    assert platform_request_allowed(method, path)
    assert not support_read_allowed(method, path)


@pytest.mark.parametrize(
    "method,path",
    [
        ("DELETE", TENANT),
        ("POST", TENANT + "/admins"),
        ("PUT", ADMIN),
        ("POST", ADMIN + "/roles"),
        ("POST", "/api/users/00000000-0000-0000-0000-000000000002/unlock"),
    ],
)
def test_platform_still_cannot_write_customer_business_routes(method, path):
    assert not platform_request_allowed(method, path)
