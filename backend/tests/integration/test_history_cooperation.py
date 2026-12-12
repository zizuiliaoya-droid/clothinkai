"""历史合作走真实 PostgreSQL，测试数据只在事务中存在。"""

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import UploadFile
from openpyxl import Workbook
from sqlalchemy import select

from app.core.exceptions import AppException, PermissionDeniedError
from app.modules.blogger.account_models import BloggerAccountGroup, BloggerAccountMember
from app.modules.blogger.claim_models import BloggerClaim
from app.modules.finance.models import Settlement
from app.modules.product.dict_models import DictItem
from app.modules.product.goods_models import GoodsMain, GoodsStyleItem
from app.modules.promotion.flow_doc import build_promotion_doc
from app.modules.promotion.flow_matrix import settlement_return_freight
from app.modules.promotion.history_api import commit_history, preview_history
from app.modules.promotion.history_service import commit, preview
from app.modules.promotion.history_workbook import ACCOUNT_HEADER, HEADER, parse_history
from app.modules.promotion.models import Promotion, PromotionPlatformPost

pytestmark = pytest.mark.integration


def workbook(*rows, extras=()):
    w = Workbook()
    w.remove(w.active)
    for name, fields, records in (
        ("合作清单", HEADER, rows),
        ("其他约定账号", ACCOUNT_HEADER, extras),
    ):
        sheet = w.create_sheet(name)
        sheet.cell(1, 2, "测试说明")
        sheet.cell(4, 2, "表头在下一行")
        sheet.append([None, *fields])
        for row in records:
            sheet.append([None, *(row.get(key) for key in fields.values())])
    buf = BytesIO()
    w.save(buf)
    return buf.getvalue()


def record(**kw):
    return {
        "source_id": "00001",
        "action": "已结清归档",
        "pr": "prX",
        "platform": "小红书",
        "account": "008",
        "goods": "B01",
        "mode": "送拍",
        "date": "2024-02-03",
        "publication": "已发布",
        "quote": 120,
        "paid": 120,
        "payment": "已结清",
    } | kw


def upload(raw):
    return UploadFile(file=BytesIO(raw), filename="历史录入.xlsx")


@pytest_asyncio.fixture
async def prepared(
    session, factory, tenant_a, admin_role, pr_role, product_factory, blogger_factory
):
    admin = await factory.user(tenant_a, roles=[admin_role])
    pr = await factory.user(tenant_a, roles=[pr_role], username="prX", display_name="对接同事")
    style = await product_factory.style(style_code="S1")
    blogger = await blogger_factory.blogger(xiaohongshu_id="008")
    item = GoodsMain(tenant_id=tenant_a.id, goods_code="B01", goods_title="外套", is_suit=False)
    work = DictItem(tenant_id=tenant_a.id, dict_type="blogger_work_wechat", value="WX01")
    session.add_all([item, work])
    await session.flush()
    claim = BloggerClaim(
        tenant_id=tenant_a.id,
        blogger_id=blogger.id,
        pr_id=pr.id,
        work_wechat_id=work.id,
        operated_by=admin.id,
        method="manual",
    )
    session.add_all(
        [
            GoodsStyleItem(
                tenant_id=tenant_a.id,
                goods_main_id=item.id,
                style_id=style.id,
                single_goods_cost=Decimal("22.10"),
            ),
            claim,
        ]
    )
    await session.flush()
    return SimpleNamespace(
        admin=admin, pr=pr, blogger=blogger, style=style, goods=item, claim=claim
    )


async def test_perms_preview_archive_select_replay(session, prepared):
    u = prepared.admin
    raw = workbook(record(), record(source_id="00002", action="待核实"))
    with pytest.raises(PermissionDeniedError):
        await preview_history(session, prepared.pr, upload(raw))
    before = await preview_history(session, u, upload(raw))
    assert before.counts == {"ready": 1, "review": 1}, before
    assert before.rows[0].row_number == 6
    assert before.rows[0].source_id == "00001"
    assert before.rows[0].cooperation_date == "2024-02-03"
    assert before.rows[0].paid == "120"
    assert not (
        await session.scalars(select(Promotion).where(Promotion.tenant_id == u.tenant_id))
    ).all()
    result = await commit_history(session, u, upload(raw), before.preview_token, '["00001"]')
    assert (result.created, result.skipped, result.filled) == (1, 0, 0)
    again = await commit(session, u, raw, before.preview_token, ["00001"])
    assert (again.created, again.skipped) == (0, 1)
    p = (await session.scalars(select(Promotion).where(Promotion.tenant_id == u.tenant_id))).one()
    assert p.pr_id == prepared.pr.id and p.completed_at
    assert p.ship_status is None and p.settlement_status == "已结款"
    assert p.quote_amount == 120 and p.cost_snapshot == Decimal("22.10")
    assert not await session.scalar(
        select(Settlement.id).where(Settlement.tenant_id == u.tenant_id)
    )
    assert (await preview(session, u, raw)).counts == {"duplicate": 1, "review": 1}
    changed = await preview(session, u, workbook(record(paid=88)))
    assert changed.counts == {"conflict": 1}
    doc = build_promotion_doc(
        p,
        stage="已完结",
        negotiator_id=None,
        items_complete=False,
        settlement_status=None,
        freight_status=None,
    )
    assert doc.allowed_actions() == {"comment"}


async def test_live_partial_outstanding_and_shipping(session, prepared):
    raw = workbook(
        record(
            action="继续跟进",
            mode="寄拍",
            publication="已发布",
            url="https://example.com/video/2",
            published="2024-02-06",
            shipping="已发货",
            payment="部分付款",
            paid=20,
            freight=15,
            return_waybill="00125",
        )
    )
    u = prepared.admin
    before = await preview(session, u, raw)
    assert before.counts == {"ready": 1}, before
    await commit(session, u, raw, before.preview_token, ["00001"])
    p = (await session.scalars(select(Promotion).where(Promotion.tenant_id == u.tenant_id))).one()
    assert (
        p.settlement_status == "待核查"
        and p.publish_status == "已发布"
        and p.ship_status == "已发货"
    )
    assert p.completed_at is None and p.quote_amount == 120
    doc = build_promotion_doc(
        p,
        stage="待主管审核",
        negotiator_id=None,
        items_complete=False,
        settlement_status=None,
        freight_status=None,
    )
    assert doc.quote_amount == 100
    p.return_shipping_payer = "博主垫付"
    doc = build_promotion_doc(
        p,
        stage="待主管审核",
        negotiator_id=None,
        items_complete=False,
        settlement_status=None,
        freight_status=None,
    )
    assert settlement_return_freight(doc) == 0


async def test_in_flight_needs_claim_and_no_auto_ship(session, prepared):
    u = prepared.admin
    row = record(
        action="继续跟进",
        payment="未付款",
        paid=None,
        publication="未发布",
        shipping="待发货",
        due="2024-02-10",
        receiver="示例|13800000001|示例街道",
    )
    raw = workbook(row)
    invalid = await preview(session, u, workbook(row | {"wechat": "其它微信"}))
    assert invalid.counts == {"review": 1}
    before = await preview(session, u, raw)
    assert before.counts == {"ready": 1}, before
    await commit(session, u, raw, before.preview_token, ["00001"])
    p = (await session.scalars(select(Promotion).where(Promotion.tenant_id == u.tenant_id))).one()
    assert (p.ship_status, p.receiver_name, p.receiver_phone, p.receiver_address) == (
        "待发货",
        "示例",
        "13800000001",
        "示例街道",
    )
    assert not p.ship_pushed_at and "打单地址" not in p.source_extra
    assert "receiver" not in p.history_import["data"]


async def test_token_and_current_scope(session, prepared, tenant_b, factory, admin_role):
    u = prepared.admin
    raw = workbook(record())
    before = await preview(session, u, raw)
    other = await factory.user(tenant_b, roles=[admin_role])
    assert (await preview(session, other, raw)).counts == {"review": 1}
    with pytest.raises(AppException, match="变化"):
        await commit(session, other, raw, before.preview_token, ["00001"])
    with pytest.raises(AppException, match="变化"):
        await commit(
            session, u, workbook(record(note="另一个文件")), before.preview_token, ["00001"]
        )
    with pytest.raises(ValueError, match="勾选"):
        await commit(session, u, raw, before.preview_token, ["不在本批"])
    assert not await session.scalar(
        select(Promotion.id).where(Promotion.tenant_id.in_([u.tenant_id, other.tenant_id]))
    )


async def test_manual_explicit_fill_avoids_payment_difference(
    session, prepared, promotion_factory, settlement_factory
):
    u = prepared.admin
    p = await promotion_factory.promotion(
        style=prepared.style,
        blogger=prepared.blogger,
        pr=prepared.pr,
        quote_amount=120,
        cooperation_date=date(2024, 2, 3),
        publish_status="已发布",
        settlement_status="已结款",
        completed_at=datetime.now(UTC),
    )
    settlement = await settlement_factory.settlement(
        style=prepared.style,
        blogger=prepared.blogger,
        promotion=p,
        amount=120,
        total_amount=120,
        payment_amount=80,
        settlement_status="已付款",
    )
    raw = workbook(record(existing=p.internal_code, note="旧表备注"))
    preview1 = await preview(session, u, raw)
    assert preview1.counts == {"conflict": 1}, preview1
    assert "实付" in preview1.rows[0].reason
    settlement.payment_amount = Decimal(120)
    await session.flush()
    preview2 = await preview(session, u, raw)
    assert preview2.counts == {"fill": 1}, preview2
    result = await commit(session, u, raw, preview2.preview_token, ["00001"])
    assert result.filled == 1 and result.created == 0
    updated = await session.get(Promotion, p.id)
    assert updated.remark == "旧表备注" and updated.quote_amount == 120
    assert updated.completed_at == p.completed_at


async def test_primary_secondary_and_current_batch_link_conflict(
    session, prepared, promotion_factory
):
    u = prepared.admin
    p = await promotion_factory.promotion(
        style=prepared.style,
        blogger=prepared.blogger,
        pr=prepared.pr,
        publish_url="https://example.org/post/1?utm_source=social",
    )
    session.add(
        PromotionPlatformPost(
            tenant_id=u.tenant_id,
            promotion_id=p.id,
            platform="抖音",
            publish_url="https://example.org/post/2/",
        )
    )
    await session.flush()
    rows = [
        record(source_id="one", pr="尚未映射", url="https://example.org/post/1"),
        record(source_id="two", goods="完全不同", url="https://example.org/post/2"),
        record(source_id="three", url="https://example.org/post/3"),
        record(source_id="four", date="2024-02-04"),
    ]
    raw = workbook(
        *rows, extras=[{"source_id": "four", "url": "https://example.org/post/3?xsec_token=abc"}]
    )
    before = await preview(session, u, raw)
    assert before.counts == {"conflict": 4}, before
    assert all(
        x.existing_codes == [p.internal_code] and "链接" in x.reason for x in before.rows[:2]
    )
    assert all("本批" in x.reason for x in before.rows[2:])
    with pytest.raises(ValueError, match="核实"):
        await commit(session, u, raw, before.preview_token, ["three"])


async def test_same_identity_collision_and_edits_between_preview_and_commit(
    session, prepared, promotion_factory
):
    u = prepared.admin
    raw = workbook(record())
    pre = await preview(session, u, raw)
    existing = await promotion_factory.promotion(
        style=prepared.style,
        blogger=prepared.blogger,
        pr=prepared.pr,
        cooperation_date=date(2024, 2, 3),
    )
    with pytest.raises(AppException, match="变化"):
        await commit(session, u, raw, pre.preview_token, ["00001"])
    changed = await preview(session, u, raw)
    assert changed.rows[0].existing_codes == [existing.internal_code] and changed.counts == {
        "conflict": 1
    }


async def test_multi_account_one_cooperation(session, prepared, blogger_factory):
    admin = prepared.admin
    extra = await blogger_factory.blogger(platform="抖音", xiaohongshu_id="009")
    group = BloggerAccountGroup(tenant_id=admin.tenant_id, name="同一博主")
    session.add(group)
    await session.flush()
    session.add_all(
        [
            BloggerAccountMember(tenant_id=admin.tenant_id, group_id=group.id, blogger_id=b.id)
            for b in (prepared.blogger, extra)
        ]
    )
    await session.flush()
    raw = workbook(
        record(),
        extras=[
            {
                "source_id": "00001",
                "platform": "抖音",
                "account": "009",
                "publication": "已发布",
                "url": "https://example.org/note/1",
                "published": "2024-02-07",
            }
        ],
    )
    before = await preview(session, admin, raw)
    assert before.counts == {"ready": 1}, before
    result = await commit(session, admin, raw, before.preview_token, ["00001"])
    assert result.created == 1
    posts = (
        await session.scalars(
            select(PromotionPlatformPost)
            .where(PromotionPlatformPost.tenant_id == admin.tenant_id)
            .order_by(PromotionPlatformPost.sort_order)
        )
    ).all()
    assert len(posts) == 2 and posts[1].account_id == extra.id and posts[0].is_primary
    assert posts[1].publish_url == "https://example.org/note/1"


async def test_unresolved_rows_do_not_allow_bulk_write(session, prepared):
    admin = prepared.admin
    dirty = [
        {"payment": "待核实"},
        {"payment": "未付款"},
        {"paid": -1},
        {"paid": "1.234"},
        {"payment": "部分付款", "paid": 88},
        {"paid_date": "2024-01-01"},
        {"pr": admin.username},
        {"goods": "缺商品"},
        {"account": "错误账号"},
        {"mode": "置换"},
        {"publication": "未发布", "url": "https://example.org/some"},
        {"shipping": "已发货", "returned": "待寄回"},
        {"action": "继续跟进", "shipping": "已发货"},
        {
            "action": "继续跟进",
            "shipping": "待发货",
            "publication": "未发布",
            "due": "2024-05-01",
            "receiver": "无法拆分",
        },
    ]
    invalid = [record(source_id=str(n), **v) for n, v in enumerate(dirty)]
    raw = workbook(*invalid, record(source_id="OK"), record(source_id="SKIP", action="排除重复"))
    pre = await preview(session, admin, raw)
    assert pre.counts == {"ready": 1, "review": len(invalid), "excluded": 1}, pre
    with pytest.raises(ValueError, match="核实"):
        await commit(session, admin, raw, pre.preview_token, ["OK", "0"])
    assert not await session.scalar(
        select(Promotion.id).where(Promotion.tenant_id == admin.tenant_id)
    )


async def test_partial_payment_real_finance_remaining(
    session, prepared, attachment_factory, cross_unit_event_bus
):
    from app.core.tenancy import tenant_id_ctx
    from app.modules.promotion.enums import ReviewAction
    from app.modules.promotion.schemas import PromotionReviewRequest
    from app.modules.promotion.service import PromotionService

    u = prepared.admin
    raw = workbook(
        record(
            action="继续跟进",
            mode="寄拍",
            publication="已发布",
            url="https://example.com/video/2",
            published="2024-02-06",
            shipping="已发货",
            payment="部分付款",
            paid=20,
            freight=15,
            return_waybill="00125",
        )
    )
    token = tenant_id_ctx.set(u.tenant_id)
    try:
        pre = await preview(session, u, raw)
        await commit(session, u, raw, pre.preview_token, ["00001"])
        p = (
            await session.scalars(select(Promotion).where(Promotion.tenant_id == u.tenant_id))
        ).one()
        assert not await session.scalar(
            select(Settlement.id).where(Settlement.promotion_id == p.id)
        )
        qr = await attachment_factory.attachment(
            purpose="promotion_payment_qr", created_by=prepared.pr.id
        )
        p.payment_qr_attachment_id = qr.id
        await session.flush()
        await PromotionService(session).review(
            p.id, PromotionReviewRequest(action=ReviewAction.APPROVE), u
        )
        settlement = (
            await session.scalars(select(Settlement).where(Settlement.promotion_id == p.id))
        ).one()
        assert settlement.amount == 100 and settlement.total_amount == 100
    finally:
        tenant_id_ctx.reset(token)


def test_invalid_workbook_rejections():
    with pytest.raises(ValueError, match="公式"):
        parse_history(workbook(record(note="=A1")))
    with pytest.raises(ValueError, match="编号"):
        parse_history(workbook(record(), extras=[{"source_id": "别的"}]))
    with pytest.raises(ValueError, match="XLSX"):
        parse_history(b"not-an-excel")
    rows = parse_history(workbook(record(), record()))
    assert all("重复" in row.issue for row in rows)


async def test_archive_and_recall_do_not_trigger_reminders(session, prepared):
    from app.modules.promotion.repository import PromotionRepository
    from app.modules.urge.repository import UrgeTaskRepository

    u = prepared.admin
    raw = workbook(
        record(publication="未发布", due="2024-02-04"),
        record(
            source_id="00002",
            action="取消或召回",
            old_status="召回中",
            publication="未发布",
            date="2024-02-02",
            due="2024-02-04",
            shipping="已发货",
        ),
    )
    before = await preview(session, u, raw)
    assert before.counts == {"ready": 2}, before
    await commit(session, u, raw, before.preview_token, ["00001", "00002"])
    svc = UrgeTaskRepository(session)
    assert not await svc.find_promotions_for_style(
        tenant_id=u.tenant_id, style_id=prepared.style.id
    )
    assert not await svc.find_auto_scan_candidates(
        tenant_id=u.tenant_id, today=date(2024, 2, 5), no_publish_days=7, max_overdue_days=7
    )
    existing = await PromotionRepository(session).find_urge_candidates(today=date(2024, 2, 5))
    assert not any(row["pr_id"] == prepared.pr.id for row in existing)


async def test_archive_preserves_agreed_vs_paid(session, prepared):
    u = prepared.admin
    raw = workbook(
        record(paid=87), record(source_id="00002", date="2024-02-04", quote=None, paid=72)
    )
    before = await preview(session, u, raw)
    await commit(session, u, raw, before.preview_token, ["00001", "00002"])
    records = (
        await session.scalars(
            select(Promotion)
            .where(Promotion.tenant_id == u.tenant_id)
            .order_by(Promotion.cooperation_date)
        )
    ).all()
    assert records[0].quote_amount == 120 and records[0].history_import["data"]["paid"] == "87"
    assert records[0].total_promo_cost == Decimal("142.10")
    assert records[1].quote_amount == 72 and records[1].history_import["quote_source"] == "历史实付"
    assert not await session.scalar(
        select(Settlement.id).where(Settlement.tenant_id == u.tenant_id)
    )
