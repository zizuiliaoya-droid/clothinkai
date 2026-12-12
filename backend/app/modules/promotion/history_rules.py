"""历史事实优先；无依据的发布、付款、物流不推进。"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.blogger.models import Blogger
from app.modules.promotion.exceptions import InvalidReceiverPhoneError
from app.modules.promotion.history_catalog import Catalog, Product
from app.modules.promotion.history_workbook import HistoryRow, day, money
from app.modules.promotion.receiver import normalize_receiver_phone
from app.modules.promotion.schemas import _check_publish_url


@dataclass
class Resolved:
    row: HistoryRow
    pr: UUID
    product: Product
    bloggers: list[Blogger]
    cooperation: date
    quote: Decimal
    paid: Decimal | None
    freight: Decimal | None
    concluded: bool
    cancelled: bool
    recalling: bool
    published: bool
    settled: bool
    receiver: tuple[str, str, str] | None


def _receiver(value: str) -> tuple[str, str, str] | None:
    if not value:
        return None
    parts = [s.strip() for s in value.replace("｜", "|").split("|")]
    if len(parts) != 3 or not all(parts) or len(parts[0]) > 32 or len(parts[2]) > 255:
        raise ValueError("待发货的原始收货资料请填 收件人|电话|详细地址，或留空后续补录")
    name, raw, address = parts
    try:
        phone = normalize_receiver_phone(raw)
    except InvalidReceiverPhoneError as exc:
        raise ValueError("收货电话格式不正确，请核对") from exc
    assert phone
    return (name, phone, address)


def resolve(row: HistoryRow, catalog: Catalog, today: date) -> Resolved:
    d = row.data
    action = d.get("action")
    if action not in {"继续跟进", "已结清归档", "取消或召回"}:
        raise ValueError("请选择处理方式，待核实行需先核实")
    archived = action == "已结清归档"
    cancelled = action == "取消或召回"
    if cancelled and d.get("old_status") not in {"已取消", "已召回", "召回中", "召回成功"}:
        raise ValueError("取消或召回请在原始状态中区分已取消、召回中或已召回")
    recalling = cancelled and (d.get("old_status") == "召回中" or d.get("returned") == "待寄回")
    concluded = archived or (cancelled and not recalling)
    pr_name = d.get("pr", "")
    matches = catalog.users.get(pr_name, [])
    pr = catalog.usernames.get(pr_name) or (matches[0] if len(matches) == 1 else None)
    if not pr:
        raise ValueError("对接 PR 无法唯一匹配，请填本租户的登录名")
    product = catalog.product(d.get("goods", ""), d.get("product_name", ""))
    accounts = [d, *row.accounts]
    bloggers = [catalog.account(item) for item in accounts]
    primary = bloggers[0]
    if len({b.id for b in bloggers}) != len(bloggers):
        raise ValueError("同一合作的约定账号重复")
    if len(bloggers) > 1:
        group = catalog.groups.get(primary.id)
        if not group or any(catalog.groups.get(b.id) != group for b in bloggers):
            raise ValueError("多个约定账号须属于同一已绑定的博主账号组")
    if not concluded:
        if (
            any(not b.is_active for b in bloggers)
            or not product.goods.is_active
            or any(s.is_deleted or not s.is_active for s in product.members)
        ):
            raise ValueError("跟进单须使用启用的博主和商品")
        work = catalog.claims.get((pr, primary.id))
        if not work or (d.get("wechat") and d["wechat"] != work):
            raise ValueError("请先绑定该 PR、主博主和对应工作微信")
    cooperation = day(d.get("date"))
    if cooperation is None or cooperation > today:
        raise ValueError("需要真实合作日期，且不能晚于今天")
    if d.get("mode") not in {"寄拍", "送拍", "置换"}:
        raise ValueError("合作模式需为寄拍、送拍或置换")
    payment = d.get("payment", "")
    if payment not in {"未付款", "部分付款", "已结清", "无需付款"}:
        raise ValueError("请核实付款情况，不能根据结款意见推断实付")
    quote = money(d.get("quote"))
    paid = money(d.get("paid"))
    freight = money(d.get("freight"))
    settled = payment in {"已结清", "无需付款"}
    if archived and not settled:
        raise ValueError("结清归档须确认已结清或无需付款")
    if payment == "已结清" and paid is None:
        raise ValueError("请确认实付服务费，实付0元请填写0")
    if payment == "无需付款" and paid not in (None, Decimal(0)):
        raise ValueError("无需付款不能同时有历史实付服务费")
    if payment == "未付款" and (paid or d.get("paid_date")):
        raise ValueError("未付款不能同时有正数实付或付款日期")
    if quote is None and not settled:
        raise ValueError("仍需结款的合作请填写约定服务费")
    if payment == "部分付款" and (
        quote is None or paid is None or not 0 < paid < quote or cancelled
    ):
        raise ValueError("部分付款请填写低于约定服务费的历史实付，取消或召回的退款差异须核实")
    fee = quote if quote is not None else (paid or Decimal(0))
    if d["mode"] == "置换" and (fee or paid):
        raise ValueError("置换与非零服务费冲突，请核对合作模式及款项")
    if cancelled and not recalling and not settled and fee:
        raise ValueError("取消或召回的合作仍有费用，请明确是否免付或已结清")
    for name in ("paid_date", "ship_date"):
        fact_date = day(d.get(name))
        if fact_date and not cooperation <= fact_date <= today:
            raise ValueError("付款或发货日期须在合作日期与今天之间")
    due = day(d.get("due"))
    if due and due < cooperation:
        raise ValueError("约定发布日期早于合作日期")
    for item in accounts:
        status = item.get("publication")
        if status not in {"已发布", "未发布"}:
            raise ValueError("请确认每个约定账号是否已发布")
        pub_date = day(item.get("published"))
        url = item.get("url", "")
        if url:
            if len(url) > 512:
                raise ValueError("发文链接超过512字")
            _check_publish_url(url)
        if pub_date and not cooperation <= pub_date <= today:
            raise ValueError("实际发布日期须在合作日期与今天之间")
        if status == "未发布" and (pub_date or url):
            raise ValueError("未发布账号同时填写了发文日期或链接，请核对")
        if status == "已发布" and not concluded and (not pub_date or not url):
            raise ValueError("在途单已发文的账号请补全实际日期及链接")
    published = d.get("publication") == "已发布"
    if not concluded and not recalling and not published and due is None:
        raise ValueError("未发文在途单需要约定发布日期")
    if d.get("shipping") and d["shipping"] not in {"待发货", "已发货", "无需发货"}:
        raise ValueError("请核实发货情况")
    if d.get("returned") and d["returned"] not in {"待寄回", "已寄回", "无需寄回"}:
        raise ValueError("请核实寄回情况")
    if d.get("shipping") == "待发货" and (
        cancelled or archived or any(item.get("publication") == "已发布" for item in accounts)
    ):
        raise ValueError("待发货与归档、召回、已发文情况冲突")
    if archived and d.get("returned") == "待寄回":
        raise ValueError("仍待寄回的合作请选择继续跟进")
    if not concluded and d.get("shipping") not in {"已发货", "无需发货", "待发货"}:
        raise ValueError("请明确在途单的发货情况")
    if d.get("shipping") in {"待发货", "无需发货"} and (d.get("ship_date") or d.get("waybill")):
        raise ValueError("发出运单或日期与发货情况冲突")
    if any(len(d.get(k, "")) > 128 for k in ("waybill", "return_waybill")):
        raise ValueError("运单号超过128字")
    if d.get("returned") in {"待寄回", "无需寄回"} and d.get("return_waybill"):
        raise ValueError("寄回运单与寄回情况冲突")
    return Resolved(
        row,
        pr,
        product,
        bloggers,
        cooperation,
        fee,
        paid,
        freight,
        concluded,
        cancelled,
        recalling,
        published,
        settled,
        _receiver(d.get("receiver", "")) if d.get("shipping") == "待发货" else None,
    )
