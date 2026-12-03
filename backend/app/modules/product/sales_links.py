"""合作选择与销售核算分离；一份合作只选一个销售目标。"""

from uuid import UUID

from sqlalchemy import exists, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.core.tenancy import get_current_tenant_id
from app.modules.product.goods_models import GoodsMain
from app.modules.product.platform_product_models import PlatformProduct, PlatformProductGoods


async def sales_links_for_goods(
    session: AsyncSession,
    goods_main_id: UUID,
    *,
    tenant_id: UUID | None = None,
    include_inactive: bool = False,
) -> list[PlatformProduct]:
    stmt = select(GoodsMain).where(GoodsMain.id == goods_main_id)
    tenant_id = tenant_id or get_current_tenant_id()
    if tenant_id is not None:
        stmt = stmt.where(GoodsMain.tenant_id == tenant_id)
    goods = await session.scalar(stmt)
    if goods is None or goods.is_deleted:
        raise ValidationError("合作商品不存在或已删除")
    shared = exists().where(
        PlatformProductGoods.tenant_id == goods.tenant_id,
        PlatformProductGoods.platform_product_id == PlatformProduct.id,
        PlatformProductGoods.goods_main_id == goods_main_id,
    )
    return list(
        (
            await session.scalars(
                select(PlatformProduct)
                .where(
                    PlatformProduct.tenant_id == goods.tenant_id,
                    or_(PlatformProduct.is_active.is_(True), literal(include_inactive)),
                    PlatformProduct.goods_main_id.is_not(None),
                    or_(PlatformProduct.goods_main_id == goods_main_id, shared),
                )
                .order_by(PlatformProduct.platform, PlatformProduct.platform_id)
            )
        ).all()
    )


async def resolve_sales_link(
    session: AsyncSession,
    *,
    goods_main_id: UUID | None,
    selected_id: UUID | None = None,
    explicit: bool = False,
    preserve_existing: bool = False,
) -> UUID | None:
    if goods_main_id is None:
        if selected_id is not None:
            raise ValidationError("请先选择合作商品，再选择销售归集链接")
        return None
    if explicit and selected_id is None:
        return None
    links = await sales_links_for_goods(session, goods_main_id, include_inactive=preserve_existing)
    if selected_id is not None:
        if not any(link.id == selected_id for link in links):
            raise ValidationError("销售链接未关联本次合作商品或已停用", code="INVALID_SALES_LINK")
        return selected_id
    if not links:
        return None
    default_id = await session.scalar(
        select(GoodsMain.default_sales_platform_product_id).where(
            GoodsMain.id == goods_main_id, GoodsMain.tenant_id == links[0].tenant_id
        )
    )
    if default_id is not None and any(link.id == default_id for link in links):
        return default_id
    # 千牛与万相台保持各自的来源记录；既有核算按归属商品/渠道合并，
    # 同一目标的两种来源不构成两份合作费用。
    targets = {(link.goods_main_id, link.channel) for link in links}
    if len(targets) > 1:
        raise ValidationError(
            "该商品关联多个销售核算目标，请联系商品维护人员在商品管理配置默认销售归集",
            code="SALES_LINK_REQUIRED",
        )
    return min(
        links, key=lambda link: (link.platform != "千牛", link.platform, link.platform_id)
    ).id
