"""约定账号一次登记：部分完成、审核分桶、原子失败与既有发布事实。"""

from uuid import uuid4

import pytest

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.blogger.account_schemas import AccountIdentity, AccountSnapshot
from app.modules.promotion.exceptions import (
    BrandCommentScreenshotRequiredError,
    PromotionNotFoundError,
)
from app.modules.promotion.fulfillment import (
    account_posts,
    initialize_account_posts,
    require_fulfilled,
)
from app.modules.promotion.schemas import (
    PlatformPostIn,
    PromotionListFilters,
    PromotionPublishRequest,
)
from app.modules.promotion.service import PromotionService
from app.modules.promotion.urge_calculator import get_today
from tests.integration.test_settlement_routing import _call

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def tenant_ctx(tenant_a):
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


@pytest.fixture
async def publication(session, flow_users, product_factory, blogger_factory, promotion_factory):
    p = await promotion_factory.promotion(
        style=await product_factory.style(),
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        platform="抖音",
        cooperation_mode="送拍",
        brand_comment=True,
        cooperation_date=get_today(),
    )
    other = await blogger_factory.blogger(platform="抖音")
    p.account_snapshot = AccountSnapshot(
        primary_account_id=p.blogger_id,
        accounts=[
            AccountIdentity(
                account_id=p.blogger_id, platform="抖音", account="primary", nickname="主账号"
            ),
            AccountIdentity(
                account_id=other.id, platform="抖音", account="second", nickname="副账号"
            ),
        ],
        price_source="manual",
    ).model_dump(mode="json")
    await initialize_account_posts(session, p, flow_users.pr.id)
    await session.flush()
    return p


def payload(p, *, primary=True, secondary=False):
    return PromotionPublishRequest(
        account_posts=[
            PlatformPostIn(
                account_id=a["account_id"],
                platform=a["platform"],
                publish_url=f"https://example.test/{i}" if done else None,
                actual_publish_date=get_today() if done else None,
                like_count=0,
            )
            for i, (a, done) in enumerate(
                zip(p.account_snapshot["accounts"], [primary, secondary], strict=True)
            )
        ]
    )


async def test_partial_publication_counts_and_later_completion(
    session, publication, flow_users, event_capture
):
    p = publication
    service = PromotionService(session)
    first = await service.publish(p.id, payload(p), flow_users.pr)
    assert first.publish_status == "已发布"
    assert first.stage == "待补发布"
    assert first.fulfillment.completed == 1 and not first.fulfillment.complete
    assert first.extra_platforms == []  # 两个抖音账号保留为两份履约，不重复平台标签。
    assert "review_approve" not in first.ui["actions"]
    counts = await service.stage_counts(PromotionListFilters(), flow_users.pr)
    assert counts.stages["待补发布"] == 1 and counts.stages.get("待主管审核", 0) == 0
    pending = await service.list_promotions(
        filters=PromotionListFilters(stage="待主管审核"), page=1, page_size=20, user=flow_users.pr
    )
    assert pending.total == 0
    partial = await service.list_promotions(
        filters=PromotionListFilters(stage="待补发布"), page=1, page_size=20, user=flow_users.pr
    )
    assert partial.total == 1 and partial.items[0].stage == "待补发布"
    with pytest.raises(ValidationError, match="副账号.*发文链接.*发布日期"):
        await require_fulfilled(session, p.id, p.tenant_id)
    # 已发布过的主账号补附账号时不重复要求截图、不重复发 PromotionPublished。
    p.brand_comment_attachment_id = None
    done = await service.publish(p.id, payload(p, secondary=True), flow_users.pr)
    assert done.stage == "待主管审核" and done.fulfillment.complete
    assert all(row.like_count == 0 for row in done.platform_posts)
    assert sum(e.event_type == "PromotionPublished" for e in event_capture) == 1
    await require_fulfilled(session, p.id, p.tenant_id)
    counts = await service.stage_counts(PromotionListFilters(), flow_users.pr)
    assert counts.stages.get("待补发布", 0) == 0 and counts.stages["待主管审核"] == 1


async def test_secondary_can_save_before_primary_and_complete_later(
    session, publication, flow_users, event_capture
):
    p = publication
    screenshot = p.brand_comment_attachment_id
    p.brand_comment_attachment_id = None
    service = PromotionService(session)
    saved = await service.publish(p.id, payload(p, primary=False, secondary=True), flow_users.pr)
    assert saved.publish_status == "未发布" and saved.fulfillment.completed == 1
    assert saved.publish_url is None
    assert not any(e.event_type == "PromotionPublished" for e in event_capture)
    with pytest.raises(BrandCommentScreenshotRequiredError):
        await service.publish(p.id, payload(p, secondary=True), flow_users.pr)
    assert (await account_posts(session, p))[0].publish_url is None
    p.brand_comment_attachment_id = screenshot
    done = await service.publish(p.id, payload(p, secondary=True), flow_users.pr)
    assert done.fulfillment.complete and done.stage == "待主管审核"


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "foreign", "platform"])
async def test_invalid_account_set_does_not_partially_publish(
    session, publication, flow_users, invalid
):
    p = publication
    request = payload(p, secondary=True)
    if invalid == "missing":
        request.account_posts.pop()
    elif invalid == "duplicate":
        request.account_posts[1].account_id = request.account_posts[0].account_id
    elif invalid == "foreign":
        request.account_posts[1].account_id = uuid4()
    else:
        request.account_posts[1].platform = "小红书"
    with pytest.raises(ValidationError):
        await PromotionService(session).publish(p.id, request, flow_users.pr)
    assert p.publish_status == "未发布" and p.publish_url is None
    assert all(row.publish_url is None for row in await account_posts(session, p))


async def test_other_pr_cannot_register_publication(session, publication, flow_users):
    with pytest.raises(PromotionNotFoundError):
        await PromotionService(session).publish(
            publication.id, payload(publication), flow_users.pr2
        )


async def test_http_publish_accepts_account_payload_and_preserves_hidden_fact_summary(
    session, publication, flow_users
):
    response = await _call(
        session,
        flow_users.pr,
        "POST",
        f"/api/promotions/{publication.id}/publish",
        payload(publication, secondary=True).model_dump(mode="json"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["fulfillment"]["complete"] is True
    # 财务的内部结款投影会隐藏平台链接；不授予其推广详情路由权限。
    finance = await PromotionService(session)._to_response(publication, flow_users.finance)
    assert finance.fulfillment.complete and finance.stage == "待主管审核"
    assert finance.platform_posts == []  # 财务不获发文链接，但仍显示真实完成数。


async def test_account_write_rolls_back_if_main_publish_fails(
    session, publication, flow_users, monkeypatch
):
    from sqlalchemy import select

    from app.modules.promotion.models import Promotion, PromotionPlatformPost

    service = PromotionService(session)
    pid = publication.id
    request = payload(publication, secondary=True)
    await session.commit()

    async def fail(**kwargs):
        raise RuntimeError("模拟主状态写入失败")

    monkeypatch.setattr(service._repo, "update_state", fail)
    with pytest.raises(RuntimeError, match="模拟主状态写入失败"):
        await service.publish(pid, request, flow_users.pr)
    await session.rollback()
    restored = await session.get(Promotion, pid)
    assert restored.publish_status == "未发布" and restored.publish_url is None
    posts = (
        await session.scalars(
            select(PromotionPlatformPost).where(PromotionPlatformPost.promotion_id == pid)
        )
    ).all()
    assert len(posts) == 2 and all(row.publish_url is None for row in posts)


async def test_register_long_urls_does_not_overflow_event_payload(session, publication, flow_users):
    request = payload(publication, secondary=True)
    for row in request.account_posts:
        row.publish_url = "https://example.test/" + "测" * 480
    result = await PromotionService(session).publish(publication.id, request, flow_users.pr)
    assert result.fulfillment.complete
    assert all(row.publish_url.endswith("测" * 480) for row in result.platform_posts)
