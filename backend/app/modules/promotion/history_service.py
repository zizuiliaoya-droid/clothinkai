"""可复验的历史合作预览。提交在同一事务中重新匹配所有选中记录。"""

import hashlib
import hmac
import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, time
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditService
from app.core.config import settings
from app.core.exceptions import AppException
from app.modules.auth.models import Tenant, User
from app.modules.blogger.account_schemas import AccountIdentity, AccountSnapshot
from app.modules.flow.line_events import LineEventRepository, LineEventType
from app.modules.promotion.domain import format_internal_code
from app.modules.promotion.history_catalog import Catalog, catalog, link_key
from app.modules.promotion.history_rules import Resolved, resolve
from app.modules.promotion.history_workbook import HistoryRow, day, parse_history
from app.modules.promotion.models import Promotion, PromotionPlatformPost
from app.modules.promotion.repository import PromotionRepository
from app.modules.promotion.urge_calculator import get_today
from app.modules.report.summary_invalidation import invalidate_summary_coverage


class PreviewRow(BaseModel):
    row_number: int
    source_id: str
    disposition: str
    reason: str
    existing_codes: list[str]
    blogger_name: str
    product_name: str
    pr: str
    action: str
    cooperation_date: str = ""
    quote: str = ""
    paid: str = ""


class Preview(BaseModel):
    preview_token: str
    rows: list[PreviewRow]
    counts: dict[str, int]


class ImportResult(BaseModel):
    created: int = 0
    filled: int = 0
    skipped: int = 0
    codes: list[str] = []


@dataclass
class Decision:
    output: PreviewRow
    match: Resolved | None = None
    existing: Promotion | None = None
    fill: dict | None = None


def as_stamp(value: str | None) -> datetime | None:
    parsed = day(value)
    return datetime.combine(parsed, time(0), tzinfo=UTC) if parsed else None


def _explicit(r: Resolved, p: Promotion, c: Catalog) -> tuple[str, str, dict]:
    """只允许明确同一张单、非冲突事实的补空，不从旧表回退线上状态。"""
    d = r.row.data
    if (
        p.cooperation_date != r.cooperation
        or p.pr_id != r.pr
        or p.blogger_id != r.bloggers[0].id
        or p.platform != d["platform"]
        or p.style_id != r.product.style.id
        or (
            p.goods_main_id != r.product.goods.id
            and (p.goods_main_id is not None or r.product.goods.is_suit)
        )
    ):
        return "conflict", "已手录单号与 PR、博主、合作日期或商品不符", {}
    if p.history_import and p.history_import.get("source_id") != d["source_id"]:
        return "conflict", "该手录单已关联其他来源编号，核对重复记录", {}
    diffs = []
    # 即使是显式单号，金额、履约、发布或结款状态不一致时只列出，不覆盖。
    expected_pub = (
        "已取消" if r.cancelled and not r.recalling else ("已发布" if r.published else "未发布")
    )
    if p.publish_status != expected_pub:
        diffs.append("发布状态")
    if not p.is_active or p.publish_status == "已删除":
        diffs.append("原单已停用或删除")
    if p.quote_amount != Decimal(d.get("quote", str(r.quote))) or d.get("payment") == "部分付款":
        diffs.append("约定服务费")
    settlement = c.settlements.get(p.id)
    if settlement:
        # 财务实付包含额外项。总额有调整且另有额外项时，无法推断服务费，留给人工核对。
        if (settlement.settlement_status == "已付款") != r.settled:
            diffs.append("财务单状态")
        elif r.settled:
            paid = settlement.payment_amount
            if settlement.total_amount != settlement.amount:
                paid = settlement.amount if paid == settlement.total_amount else None
            if paid is None or paid != (r.paid or Decimal(0)):
                diffs.append("财务实付服务费")
            if (
                d.get("paid_date")
                and settlement.payment_date
                and day(d["paid_date"]) != settlement.payment_date
            ):
                diffs.append("付款日期")
    elif r.settled and (r.paid or 0) != p.quote_amount:
        diffs.append("实付金额缺少财务依据")
    for post in c.posts.get(p.id, []):
        if not post.is_primary or (post.account_id and post.account_id != p.blogger_id):
            diffs.append("多账号发文")
        if post.publish_url and d.get("url") and post.publish_url != d["url"]:
            diffs.append("账号发文链接")
        if (
            post.actual_publish_date
            and d.get("published")
            and post.actual_publish_date != day(d["published"])
        ):
            diffs.append("账号发文日期")
    if (p.settlement_status == "已结款") != r.settled or bool(p.completed_at) != r.concluded:
        diffs.append("结款/完结")
    if r.receiver and r.receiver != (p.receiver_name, p.receiver_phone, p.receiver_address):
        diffs.append("收货资料")
    if p.cooperation_mode and p.cooperation_mode != d["mode"]:
        diffs.append("合作模式")
    if (d.get("shipping") == "已发货" and p.ship_status != "已发货") or (
        d.get("shipping") == "待发货" and p.ship_status == "已发货"
    ):
        diffs.append("发货")
    if r.freight is not None and p.return_shipping_fee != r.freight:
        diffs.append("寄回运费")
    pairs = [
        ("remark", d.get("note")),
        ("publish_url", d.get("url")),
        ("actual_publish_date", day(d.get("published"))),
    ]
    for key, val in [
        *pairs,
        ("ship_waybill", d.get("waybill")),
        ("return_waybill", d.get("return_waybill")),
        ("scheduled_publish_date", day(d.get("due"))),
    ]:
        old = getattr(p, key)
        if val and old and val != old:
            diffs.append(
                {
                    "remark": "备注",
                    "publish_url": "发文链接",
                    "actual_publish_date": "发文日期",
                    "ship_waybill": "运单",
                    "return_waybill": "寄回单号",
                    "scheduled_publish_date": "约定日期",
                }[key]
            )
    if r.row.accounts or (p.account_snapshot and len(p.account_snapshot.get("accounts", [])) > 1):
        diffs.append("多账号发布记录需逐项比对")
    if diffs:
        return "conflict", "与手录单不同：" + "、".join(diffs), {}
    fill = {key: val for key, val in pairs if val and not getattr(p, key)}
    return (
        ("fill", "可补手录单空缺的备注或发文信息", fill)
        if fill
        else ("duplicate", "已手录，保留现有记录", {})
    )


def decide(rows: list[HistoryRow], c: Catalog) -> list[Decision]:
    decisions = []
    signatures: dict[tuple, list[Decision]] = {}
    active_signatures: dict[tuple, list[Decision]] = {}
    for row in rows:
        d = row.data
        result = PreviewRow(
            row_number=row.number,
            source_id=d.get("source_id", ""),
            disposition="review",
            reason="",
            existing_codes=[],
            blogger_name=d.get("nickname") or d.get("account", ""),
            product_name=d.get("product_name") or d.get("goods", ""),
            pr=d.get("pr", ""),
            action=d.get("action", ""),
            cooperation_date=d.get("date", ""),
            quote=d.get("quote", ""),
            paid=d.get("paid", ""),
        )
        decision = Decision(result)
        decisions.append(decision)
        if row.issue:
            result.reason = row.issue
            continue
        old = c.source.get(result.source_id)
        if old:
            result.existing_codes = [old.internal_code]
            if old.history_import and old.history_import.get("digest") == row.fingerprint():
                result.disposition, result.reason = "duplicate", "同一来源记录已导入"
            else:
                result.disposition, result.reason = (
                    "conflict",
                    "已导入的来源记录内容发生变化，需核对原单",
                )
            continue
        if d.get("action") == "排除重复":
            result.disposition, result.reason = "excluded", "原表标为排除重复"
            continue
        links = [link_key(a["url"]) for a in (d, *row.accounts) if a.get("url")]
        for link in links:
            signatures.setdefault(("link", link), []).append(decision)
        linked_codes = {code for link in links for code in c.links.get(link, set())}
        if linked_codes - {d.get("existing")}:
            result.disposition = "conflict"
            result.reason = "发文链接与已有推广单重合，请核实主次账号及合作归属"
            result.existing_codes = sorted(linked_codes)
            continue
        try:
            r = resolve(row, c, get_today())
        except ValueError as exc:
            result.reason = str(exc)
            continue
        decision.match = r
        result.blogger_name = r.bloggers[0].nickname
        result.product_name = r.product.goods.short_name or r.product.goods.goods_title
        key = c.key(r.pr, r.bloggers[0].id, r.product.style.id, r.product.goods.id)
        if d.get("existing"):
            existing = c.codes.get(d["existing"], [])
            if len(existing) != 1:
                result.disposition, result.reason = "conflict", "已手录单号不存在或不唯一"
                continue
            p = existing[0]
            decision.existing = p
            result.existing_codes = [p.internal_code]
            result.disposition, result.reason, decision.fill = _explicit(r, p, c)
            signatures.setdefault(("manual", p.id), []).append(decision)
            continue
        hits = [
            p
            for p in c.promotions.get(key, [])
            if p.cooperation_date == r.cooperation
            or (
                not r.concluded
                and p.is_active
                and p.completed_at is None
                and p.publish_status not in {"已取消", "已删除"}
            )
        ]
        negotiations = (
            c.negotiations.get(key, [])
            if not r.concluded
            else [
                n
                for n in c.negotiations.get(key, [])
                if day(d.get("due")) is not None and n.scheduled_publish_date == day(d.get("due"))
            ]
        )
        if hits or negotiations:
            result.disposition = "conflict"
            result.existing_codes = sorted(
                {p.internal_code for p in hits}
                | {f"谈款 {n.id}" for n in negotiations if n.status != "草稿"}
            )
            result.reason = "与已有谈款或推广重合，请核对原单；确定已手录时填推广单号"
        else:
            result.disposition, result.reason = "ready", "可新增"
        signatures.setdefault((*key, r.cooperation), []).append(decision)
        if not r.concluded:
            active_signatures.setdefault(key, []).append(decision)
    for signature, group in [*signatures.items(), *active_signatures.items()]:
        if len(group) > 1:
            for item in group:
                item.output.disposition = "conflict"
                item.output.reason = (
                    "本批多个账号或合作使用相同发文链接，请核对"
                    if signature[0] == "link"
                    else "本批存在疑似同一合作或并行在途同款单，请先核对"
                )
    return decisions


def token(raw: bytes, decisions: list[Decision], user: User) -> str:
    # 文件内容、租户、人员和匹配结果一起签名；修改资料后必须重新预览。
    h = hmac.new(settings.JWT_SECRET.get_secret_value().encode(), digestmod="sha256")
    h.update(
        f"history-cooperation:v1:{user.tenant_id}:{user.id}:".encode()
        + hashlib.sha256(raw).digest()
    )
    for item in decisions:
        r = item.match
        h.update(
            json.dumps(
                [
                    item.output.model_dump(),
                    str(r.pr) if r else None,
                    [str(b.id) for b in r.bloggers] if r else None,
                    str(r.product.goods.id) if r else None,
                    [str(m.id) for m in r.product.members] if r else None,
                    [r.product.goods.goods_title, r.product.goods.short_name] if r else None,
                    str(r.product.goods.default_sales_platform_product_id) if r else None,
                    str(item.existing.id) if item.existing else None,
                    item.fill,
                ],
                default=str,
                sort_keys=True,
            ).encode()
        )
    return h.hexdigest()


async def preview(session: AsyncSession, user: User, raw: bytes) -> Preview:
    decisions = decide(parse_history(raw), await catalog(session, user.tenant_id))
    rows = [i.output for i in decisions]
    return Preview(
        preview_token=token(raw, decisions, user),
        rows=rows,
        counts=dict(Counter(r.disposition for r in rows)),
    )


async def new_record(
    session: AsyncSession, user: User, r: Resolved, c: Catalog, tenant_code: str
) -> Promotion:
    d = r.row.data
    sequence = await PromotionRepository(session).next_internal_sequence(
        tenant_id=user.tenant_id, date_key=r.cooperation
    )
    code = format_internal_code(
        tenant_code=tenant_code, cooperation_date=r.cooperation, sequence=sequence
    )
    primary = r.bloggers[0]
    snapshot = AccountSnapshot(
        primary_account_id=primary.id,
        group_id=c.groups.get(primary.id),
        accounts=[
            AccountIdentity(
                account_id=b.id, platform=b.platform, account=b.xiaohongshu_id, nickname=b.nickname
            )
            for b in r.bloggers
        ],
        price_source="manual",
    )
    info = {
        "source_id": d["source_id"],
        "digest": r.row.fingerprint(),
        "actor": str(user.id),
        "data": {k: v for k, v in d.items() if k != "receiver"},
        "accounts": r.row.accounts,
        "closed_at_import": r.concluded,
        "quote_source": "约定服务费"
        if "quote" in d
        else ("历史实付" if "paid" in d else "无需付款"),
    }
    name, phone, address = r.receiver or (None, None, None)
    p = Promotion(
        receiver_name=name,
        receiver_phone=phone,
        receiver_address=address,
        tenant_id=user.tenant_id,
        pr_id=r.pr,
        blogger_id=primary.id,
        style_id=r.product.style.id,
        goods_main_id=r.product.goods.id,
        sales_platform_product_id=r.product.goods.default_sales_platform_product_id,
        style_code_snapshot=r.product.style.style_code,
        style_short_name_snapshot=r.product.style.short_name or r.product.style.style_code,
        internal_code=code,
        cooperation_mode=d["mode"],
        platform=primary.platform,
        cooperation_date=r.cooperation,
        account_snapshot=snapshot.model_dump(mode="json"),
        quote_amount=r.quote,
        cost_snapshot=Decimal(0)
        if d["mode"] == "寄拍"
        else await PromotionRepository(session).sum_goods_sample_cost(r.product.goods.id),
        return_shipping_fee=r.freight,
        return_waybill=d.get("return_waybill"),
        publish_status="已取消"
        if r.cancelled and not r.recalling
        else "已发布"
        if r.published
        else "未发布",
        recall_status="召回中"
        if r.recalling
        else "召回成功"
        if r.cancelled and d.get("old_status") in {"已召回", "召回成功"}
        else "未召回",
        settlement_status="已结款" if r.settled else "待核查" if r.published else "未核查",
        retro_status="待复盘" if r.published and not r.concluded else "未开始",
        scheduled_publish_date=day(d.get("due")),
        actual_publish_date=day(d.get("published")),
        publish_url=d.get("url"),
        settled_at=as_stamp(d.get("paid_date")) if r.settled else None,
        completed_at=datetime.now(UTC)
        if r.concluded and not (r.cancelled and d.get("old_status") == "已取消")
        else None,
        ship_status={"待发货": "待发货", "已发货": "已发货"}.get(d.get("shipping", ""))
        if not r.concluded
        else ("已发货" if d.get("shipping") == "已发货" else None),
        shipped_at=as_stamp(d.get("ship_date")),
        ship_waybill=d.get("waybill"),
        remark=d.get("note"),
        history_import=info,
        source_extra={"颜色及规格": d["spec"]} if d.get("spec") else {},
    )
    session.add(p)
    await session.flush()
    for i, (account, fact) in enumerate(zip(r.bloggers, [d, *r.row.accounts], strict=True)):
        session.add(
            PromotionPlatformPost(
                tenant_id=user.tenant_id,
                promotion_id=p.id,
                account_id=account.id,
                platform=account.platform,
                account=account.xiaohongshu_id,
                nickname=account.nickname,
                is_primary=i == 0,
                sort_order=i,
                created_by=user.id,
                publish_url=fact.get("url"),
                actual_publish_date=day(fact.get("published")),
            )
        )
    return p


async def commit(
    session: AsyncSession, user: User, raw: bytes, preview_token: str, selected: list[str]
) -> ImportResult:
    rows = parse_history(raw)
    ids = set(selected)
    if (
        not ids
        or len(ids) != len(selected)
        or not ids.issubset({r.data.get("source_id") for r in rows})
    ):
        raise ValueError("请勾选本次预览中的有效来源编号")
    tid = user.tenant_id
    # 与其他批次及常规建单共享 PR 锁。明确已手录的补空还需要对原单加行锁。
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"history-import:{tid}"},
    )
    c = await catalog(session, tid)
    initial = decide(rows, c)
    prs = sorted({i.match.pr for i in initial if i.match and i.output.source_id in ids})
    for pr in prs:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"cooperation:{tid}:{pr}"},
        )
    targets = sorted({i.existing.id for i in initial if i.existing and i.output.source_id in ids})
    if targets:
        await session.execute(
            select(Promotion.id)
            .where(Promotion.tenant_id == tid, Promotion.id.in_(targets))
            .order_by(Promotion.id)
            .with_for_update()
        )
    # 第一次查询的 ORM identity map 不能掩盖锁等待期间的变化。
    c = await catalog(session, tid)
    decisions = decide(rows, c)
    chosen = [i for i in decisions if i.output.source_id in ids]
    result = ImportResult()
    if all(i.output.disposition == "duplicate" and i.output.source_id in c.source for i in chosen):
        result.skipped = len(chosen)
        return result
    if not hmac.compare_digest(token(raw, decisions, user), preview_token):
        raise AppException(
            "文件或匹配结果已变化，请刷新预览后再提交",
            code="HISTORY_PREVIEW_CHANGED",
            status_code=409,
        )
    if any(i.output.disposition not in {"ready", "fill", "duplicate"} for i in chosen):
        raise ValueError("所选记录仍有冲突或待核实项，请先解决")
    tenant_code = (await session.scalars(select(Tenant.code).where(Tenant.id == tid))).one()
    for i in chosen:
        if i.output.disposition == "duplicate":
            result.skipped += 1
            continue
        assert i.match is not None
        if i.output.disposition == "ready":
            created = await new_record(session, user, i.match, c, tenant_code)
            result.codes.append(created.internal_code)
            result.created += 1
            p = created
        else:
            assert i.existing and i.fill
            p = i.existing
            for key, value in i.fill.items():
                setattr(p, key, value)
            p.history_import = {
                "source_id": i.output.source_id,
                "digest": i.match.row.fingerprint(),
                "actor": str(user.id),
                "action": "fill",
            }
            if "publish_url" in i.fill or "actual_publish_date" in i.fill:
                post = await session.scalar(
                    select(PromotionPlatformPost).where(
                        PromotionPlatformPost.tenant_id == tid,
                        PromotionPlatformPost.promotion_id == p.id,
                        PromotionPlatformPost.is_primary.is_(True),
                    )
                )
                if post:
                    if "publish_url" in i.fill and not post.publish_url:
                        post.publish_url = p.publish_url
                    if "actual_publish_date" in i.fill and not post.actual_publish_date:
                        post.actual_publish_date = p.actual_publish_date
            result.filled += 1
            result.codes.append(p.internal_code)
        await LineEventRepository(session).append(
            tenant_id=tid,
            line_id=p.line_id,
            promotion_id=p.id,
            actor_id=user.id,
            event_type=LineEventType.PROMOTION_IMPORTED,
            payload={
                "source": "历史合作导入" if i.output.disposition == "ready" else "历史合作补空",
                "row_number": i.output.row_number,
            },
        )
    await session.flush()
    if result.created or result.filled:
        await AuditService(session).log(
            action="promotion.history_import",
            resource="promotion",
            user_id=user.id,
            tenant_id=tid,
            after={
                "created": result.created,
                "filled": result.filled,
                "skipped": result.skipped,
                "sha256": hashlib.sha256(raw).hexdigest(),
            },
        )
        await invalidate_summary_coverage(
            session, tenant_id=tid, reason="history_cooperation_import"
        )
    return result
