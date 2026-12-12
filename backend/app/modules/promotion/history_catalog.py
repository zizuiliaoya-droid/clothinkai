"""在一次预览中加载当前租户的匹配索引。匹配商品时保留单件与套装边界。"""

from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import Role, User, UserRole
from app.modules.blogger.account_models import BloggerAccountMember
from app.modules.blogger.claim_models import BloggerClaim
from app.modules.blogger.models import Blogger
from app.modules.finance.models import Settlement
from app.modules.negotiation.models import Negotiation
from app.modules.product.dict_models import DictItem
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.product.models import Style
from app.modules.promotion.models import Promotion, PromotionPlatformPost


def link_key(url: str) -> str:
    """仅折叠协议、末尾斜线和分享跟踪参数。保留用于定位作品的查询参数。"""
    try:
        parts = urlsplit(url.strip())
        query = sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k
            not in {
                "xsec_token",
                "xsec_source",
                "share_token",
                "share_id",
                "share_app_id",
                "share_link_id",
                "share_from_user_hidden",
                "timestamp",
                "source",
                "app_platform",
                "app_version",
            }
            and not k.startswith("utm_")
        )
        return str((parts.netloc.lower(), parts.path.rstrip("/"), query))
    except ValueError:
        return url.strip()


@dataclass
class Product:
    goods: GoodsMain
    style: Style
    members: list[Style]


@dataclass
class Catalog:
    users: dict[str, list[UUID]] = field(default_factory=lambda: defaultdict(list))
    usernames: dict[str, UUID] = field(default_factory=dict)
    accounts: dict[tuple[str, str], Blogger] = field(default_factory=dict)
    homepages: dict[tuple[str, str], list[Blogger]] = field(
        default_factory=lambda: defaultdict(list)
    )
    groups: dict[UUID, UUID] = field(default_factory=dict)
    claims: dict[tuple[UUID, UUID], str] = field(default_factory=dict)
    goods: dict[str, Product] = field(default_factory=dict)
    singles: dict[str, list[Product]] = field(default_factory=lambda: defaultdict(list))
    names: dict[str, list[Product]] = field(default_factory=lambda: defaultdict(list))
    by_id: dict[UUID, Product] = field(default_factory=dict)
    source: dict[str, Promotion] = field(default_factory=dict)
    codes: dict[str, list[Promotion]] = field(default_factory=lambda: defaultdict(list))
    promotions: dict[tuple, list[Promotion]] = field(default_factory=lambda: defaultdict(list))
    negotiations: dict[tuple, list[Negotiation]] = field(default_factory=lambda: defaultdict(list))

    links: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    settlements: dict[UUID, Settlement] = field(default_factory=dict)
    posts: dict[UUID, list[PromotionPlatformPost]] = field(
        default_factory=lambda: defaultdict(list)
    )

    def key(
        self,
        pr_id: UUID | None,
        blogger_id: UUID,
        style_id: UUID | None,
        goods_main_id: UUID | None,
    ) -> tuple:
        product = self.by_id.get(goods_main_id) if goods_main_id else None
        identity = (
            ("suit", goods_main_id) if product and product.goods.is_suit else ("style", style_id)
        )
        return (pr_id, self.groups.get(blogger_id, blogger_id), identity)

    def product(self, code: str, name: str) -> Product:
        options = self.names.get(name, []) if not code else self.singles.get(code, []).copy()
        if code in self.goods:
            options = list({p.goods.id: p for p in [*options, self.goods[code]]}.values())
        if len(options) != 1:
            raise ValueError("商品无法唯一匹配，请填本租户的单品或套装编码")
        return options[0]

    def account(self, data: dict[str, str]) -> Blogger:
        platform = data.get("platform", "")
        account = self.accounts.get((platform, data.get("account", "")))
        by_home = self.homepages.get((platform, data.get("homepage", "")), [])
        if "account" in data:
            if not account:
                raise ValueError("指定的平台账号不存在，请核对平台与账号")
            if by_home and all(b.id != account.id for b in by_home):
                raise ValueError("主页与平台账号指向不同博主")
        elif len(by_home) == 1:
            account = by_home[0]
        if not account:
            raise ValueError("需要可唯一匹配的平台账号或已有主页，昵称仅作核对")
        return account


async def catalog(session: AsyncSession, tid: UUID) -> Catalog:
    c = Catalog()
    users = await session.execute(
        select(User.id, User.username, User.display_name)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            UserRole.tenant_id == tid,
            Role.code == "pr",
            User.locked_at.is_(None),
            User.tenant_id == tid,
            User.status == "active",
            User.deleted_at.is_(None),
        )
    )
    for uid, name, display in users:
        c.usernames[name] = uid
        if display:
            c.users[display].append(uid)
    for blogger in await session.scalars(
        select(Blogger)
        .execution_options(populate_existing=True)
        .where(Blogger.tenant_id == tid, Blogger.is_deleted.is_(False))
    ):
        c.accounts[(blogger.platform, blogger.xiaohongshu_id)] = blogger
        if blogger.homepage_url:
            c.homepages[blogger.platform, blogger.homepage_url].append(blogger)
    for blogger_id, group_id in await session.execute(
        select(BloggerAccountMember.blogger_id, BloggerAccountMember.group_id).where(
            BloggerAccountMember.tenant_id == tid, BloggerAccountMember.is_active.is_(True)
        )
    ):
        c.groups[blogger_id] = group_id
    claims = await session.execute(
        select(BloggerClaim.pr_id, BloggerClaim.blogger_id, DictItem.value)
        .join(DictItem, DictItem.id == BloggerClaim.work_wechat_id)
        .where(
            BloggerClaim.tenant_id == tid,
            DictItem.tenant_id == tid,
            DictItem.is_active.is_(True),
            DictItem.dict_type == "blogger_work_wechat",
        )
    )
    c.claims.update({(pr, b): w for pr, b, w in claims})
    goods = await session.execute(
        select(GoodsMain, Style)
        .execution_options(populate_existing=True)
        .join(GoodsStyleItem, GoodsStyleItem.goods_main_id == GoodsMain.id)
        .join(Style, Style.id == GoodsStyleItem.style_id)
        .where(
            GoodsMain.tenant_id == tid,
            GoodsStyleItem.tenant_id == tid,
            Style.tenant_id == tid,
            GoodsStyleItem.is_active.is_(True),
        )
        .order_by(GoodsStyleItem.sort_order, GoodsStyleItem.id)
    )
    for item, style in goods:
        if item.id in c.by_id:
            c.by_id[item.id].members.append(style)
            continue
        product = Product(item, style, [style])
        c.by_id[item.id] = product
        if item.is_deleted:
            continue
        c.goods[item.goods_code] = product
        if not item.is_suit:
            c.singles[style.style_code].append(product)
        for name in {item.short_name, item.goods_title}:
            if name:
                c.names[name].append(product)
    c.settlements = {
        s.promotion_id: s
        for s in await session.scalars(
            select(Settlement)
            .execution_options(populate_existing=True)
            .where(Settlement.tenant_id == tid)
        )
    }
    for post in await session.scalars(
        select(PromotionPlatformPost)
        .execution_options(populate_existing=True)
        .where(PromotionPlatformPost.tenant_id == tid)
    ):
        c.posts[post.promotion_id].append(post)
    for p in await session.scalars(
        select(Promotion)
        .execution_options(populate_existing=True)
        .where(Promotion.tenant_id == tid)
    ):
        for link in [p.publish_url, *(post.publish_url for post in c.posts.get(p.id, []))]:
            if link:
                c.links[link_key(link)].add(p.internal_code)
        if p.history_import and p.history_import.get("source_id"):
            c.source[p.history_import["source_id"]] = p
        c.codes[p.internal_code].append(p)
        c.promotions[c.key(p.pr_id, p.blogger_id, p.style_id, p.goods_main_id)].append(p)
    for n in await session.scalars(
        select(Negotiation)
        .execution_options(populate_existing=True)
        .where(Negotiation.tenant_id == tid, Negotiation.status.notin_(["已取消", "已定稿"]))
    ):
        c.negotiations[c.key(n.pr_id, n.blogger_id, n.style_id, n.goods_main_id)].append(n)
    return c
