"""旧谈款可显式补充双平台，复用原账号快照与全部发布门槛。"""

from datetime import date

import pytest

from app.core.exceptions import ValidationError
from app.core.tenancy import tenant_id_ctx
from app.modules.blogger.account_schemas import AccountGroupInput
from app.modules.blogger.account_service import AccountGroupService
from app.modules.negotiation.schemas import (
    NegotiationFinalReviewRequest,
    NegotiationReceiverConfirm,
    NegotiationReviewRequest,
    NegotiationUpdate,
)
from app.modules.negotiation.service import NegotiationService
from app.modules.promotion.fulfillment import account_posts, require_fulfilled
from app.modules.promotion.models import Promotion
from app.modules.promotion.urge_calculator import get_today

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_legacy_draft_explicit_dual_platform_selection_survives_finalization(
    session, tenant_a, flow_users, blogger_factory, product_factory, negotiation_factory
):
    token = tenant_id_ctx.set(tenant_a.id)
    try:
        primary = await blogger_factory.blogger(platform="抖音")
        second = await blogger_factory.blogger(platform="小红书")
        await AccountGroupService(session).save_group(
            AccountGroupInput(name="双平台测试账号", account_ids=[primary.id, second.id]),
            flow_users.pr_manager,
        )
        style = await product_factory.style()
        sku = await product_factory.sku(style)
        original = await negotiation_factory.negotiation(
            style=style,
            blogger=primary,
            pr=flow_users.pr,
            scheduled_publish_date=date(2026, 12, 20),
            items=[(style, sku)],
        )
        svc = NegotiationService(session)
        unchanged = await svc.update(
            original.id, NegotiationUpdate(remark="只改备注"), flow_users.pr
        )
        assert unchanged.account_snapshot is None
        changed = await svc.update(
            original.id,
            NegotiationUpdate(account_ids=[primary.id, second.id], quote_amount=200),
            flow_users.pr,
        )
        assert changed.quote_amount == 200
        assert changed.account_snapshot.primary_account_id == primary.id
        assert {a.platform for a in changed.account_snapshot.accounts} == {"抖音", "小红书"}
        await svc.submit(original.id, flow_users.pr)
        await svc.review(
            original.id, NegotiationReviewRequest(action="approve"), flow_users.pr_manager
        )
        await svc.final_review(
            original.id, NegotiationFinalReviewRequest(action="approve"), flow_users.admin
        )
        final = await svc.confirm_receiver(
            original.id,
            NegotiationReceiverConfirm(
                receiver_name="测试收件人",
                receiver_phone="13800138000",
                receiver_address="杭州测试地址",
            ),
            flow_users.pr,
        )
        promotion = await session.get(Promotion, final.promotion_id)
        assert promotion.quote_amount == 200
        posts = await account_posts(session, promotion)
        assert {(p.account_id, p.platform) for p in posts} == {
            (primary.id, "抖音"),
            (second.id, "小红书"),
        }
        assert [p.account_id for p in posts if p.is_primary] == [primary.id]
        promotion.publish_status = "已发布"
        promotion.actual_publish_date = get_today()
        posts[0].publish_url = "https://example.test/first"
        posts[0].actual_publish_date = get_today()
        await session.flush()
        with pytest.raises(ValidationError) as exc:
            await require_fulfilled(session, promotion.id, tenant_a.id)
        assert exc.value.code == "ACCOUNT_FULFILLMENT_REQUIRED"
        posts[1].publish_url = "https://example.test/second"
        posts[1].actual_publish_date = get_today()
        await session.flush()
        await require_fulfilled(session, promotion.id, tenant_a.id)
    finally:
        tenant_id_ctx.reset(token)
