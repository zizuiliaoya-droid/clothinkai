from typing import Any

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.blogger.account_service import AccountGroupService
from app.modules.blogger.schemas import BloggerCreate, BloggerUpdate
from app.modules.blogger.service import BloggerService
from app.modules.promotion.models import BloggerRetrospective, PromotionPlatformPost
from app.modules.promotion.retrospective_links import current_publish_links
from app.modules.promotion.schemas import RetrospectiveWriteRequest
from app.modules.promotion.service import PromotionService
from tests.integration.test_retrospective import _paid_promo

pytestmark = [pytest.mark.integration, pytest.mark.asyncio, pytest.mark.usefixtures("tenant_ctx")]


@pytest.fixture
def tenant_ctx(tenant_a: Any):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


async def test_creator_url_crud_account_option_and_platform_change(session: Any, flow_users: Any):
    service = BloggerService(session)
    blogger = await service.create_blogger(
        BloggerCreate(
            xiaohongshu_id="creator1203",
            nickname="抖音账号",
            platform="抖音",
            homepage_url="https://www.douyin.com/user/example",
            douyin_creator_url="https://creator.douyin.com/example",
        ),
        flow_users.admin,
    )
    view = await AccountGroupService(session).view(blogger.id, flow_users.admin)
    assert view.accounts[0].homepage_url == blogger.homepage_url
    assert view.accounts[0].douyin_creator_url == blogger.douyin_creator_url
    updated = await service.update_blogger(
        blogger.id, BloggerUpdate(platform="小红书"), flow_users.admin
    )
    assert updated.douyin_creator_url is None
    assert updated.homepage_url == blogger.homepage_url
    with pytest.raises(ValidationError, match="仅适用于抖音"):
        await service.update_blogger(
            blogger.id,
            BloggerUpdate(douyin_creator_url="https://creator.douyin.com/a"),
            flow_users.admin,
        )


async def test_confirmed_links_keep_same_platform_accounts_and_survive_edits(
    session: Any,
    flow_users: Any,
    product_factory: Any,
    blogger_factory: Any,
    promotion_factory: Any,
    tenant_b: Any,
):
    promo = await _paid_promo(
        promotion_factory, product_factory, blogger_factory, flow_users.pr, code="LINKS1203"
    )
    other = await blogger_factory.blogger(platform=promo.platform)
    promo.publish_url = "https://example.com/primary"
    session.add(
        PromotionPlatformPost(
            tenant_id=promo.tenant_id,
            promotion_id=promo.id,
            platform=promo.platform,
            account_id=other.id,
            account=other.xiaohongshu_id,
            nickname=other.nickname,
            is_primary=False,
            publish_url="https://example.com/secondary",
        )
    )
    await session.flush()
    assert (
        await current_publish_links(session, tenant_id=tenant_b.id, promotion_ids=[promo.id]) == {}
    )
    service = PromotionService(session)
    await service.write_retrospective(
        promo.id, RetrospectiveWriteRequest(content="两账号发文复盘"), flow_users.pr_manager
    )
    promo.publish_url = "https://example.com/edited"
    await session.flush()
    archive = await service.blogger_retrospectives(promo.blogger_id, flow_users.pr)
    assert archive[0].publish_links_source == "snapshot"
    assert {x.account_id: x.publish_url for x in archive[0].publish_links} == {
        promo.blogger_id: "https://example.com/primary",
        other.id: "https://example.com/secondary",
    }
    assert next(x for x in archive[0].publish_links if x.is_primary).account_id == promo.blogger_id

    # Legacy confirmations have NULL; only they use explicitly labelled current links.
    record = (
        await session.scalars(
            select(BloggerRetrospective).where(BloggerRetrospective.id == archive[0].id)
        )
    ).one()
    record.publish_links_snapshot = None
    await session.flush()
    legacy = await service.blogger_retrospectives(promo.blogger_id, flow_users.pr)
    assert legacy[0].publish_links_source == "current"
    assert legacy[0].publish_links[0].publish_url == "https://example.com/edited"


async def test_empty_confirmation_does_not_adopt_future_link(
    session: Any,
    flow_users: Any,
    product_factory: Any,
    blogger_factory: Any,
    promotion_factory: Any,
):
    promo = await _paid_promo(
        promotion_factory, product_factory, blogger_factory, flow_users.pr, code="EMPTY1203"
    )
    promo.publish_url = None
    service = PromotionService(session)
    await service.write_retrospective(
        promo.id, RetrospectiveWriteRequest(content="旧单未登记链接"), flow_users.pr_manager
    )
    promo.publish_url = "https://example.com/later"
    await session.flush()
    archive = await service.blogger_retrospectives(promo.blogger_id, flow_users.pr)
    assert archive[0].publish_links == []
    assert archive[0].publish_links_source == "snapshot"
