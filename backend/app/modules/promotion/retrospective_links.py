"""Read publication links for the same tenant's shared blogger history."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.blogger.models import Blogger
from app.modules.promotion.models import Promotion
from app.modules.promotion.platform_posts import posts_by_promotion
from app.modules.promotion.schemas import RetrospectivePublishLink


async def current_publish_links(
    session: AsyncSession, *, tenant_id: UUID, promotion_ids: Sequence[UUID]
) -> dict[UUID, list[RetrospectivePublishLink]]:
    if not promotion_ids:
        return {}
    rows = (
        await session.execute(
            select(Promotion, Blogger.xiaohongshu_id, Blogger.nickname)
            .outerjoin(
                Blogger, (Blogger.id == Promotion.blogger_id) & (Blogger.tenant_id == tenant_id)
            )
            .where(Promotion.tenant_id == tenant_id, Promotion.id.in_(promotion_ids))
        )
    ).all()
    posts = await posts_by_promotion(session, promotion_ids, tenant_id=tenant_id)
    result: dict[UUID, list[RetrospectivePublishLink]] = {}
    for promotion, account, nickname in rows:
        identities = {
            a["account_id"]: a for a in (promotion.account_snapshot or {}).get("accounts", [])
        }
        primary = identities.get(str(promotion.blogger_id), {})
        links: list[RetrospectivePublishLink] = []
        primary_added = False
        for post in posts.get(promotion.id, []):
            is_primary = post.is_primary or post.account_id == promotion.blogger_id
            # Legacy rows have no account identity; keep same-platform accounts distinct.
            if post.account_id is None and post.platform == promotion.platform:
                is_primary = True
            url = (post.publish_url or promotion.publish_url) if is_primary else post.publish_url
            if not url:
                continue
            identity = identities.get(str(post.account_id), {})
            links.append(
                RetrospectivePublishLink(
                    account_id=post.account_id or (promotion.blogger_id if is_primary else None),
                    platform=identity.get("platform", post.platform),
                    account=identity.get(
                        "account", post.account or (account if is_primary else None)
                    ),
                    nickname=identity.get(
                        "nickname", post.nickname or (nickname if is_primary else None)
                    ),
                    is_primary=is_primary,
                    publish_url=url,
                )
            )
            primary_added |= is_primary
        if promotion.publish_url and not primary_added:
            links.insert(
                0,
                RetrospectivePublishLink(
                    account_id=promotion.blogger_id,
                    platform=primary.get("platform", promotion.platform),
                    account=primary.get("account", account),
                    nickname=primary.get("nickname", nickname),
                    is_primary=True,
                    publish_url=promotion.publish_url,
                ),
            )
        result[promotion.id] = links
    return result
