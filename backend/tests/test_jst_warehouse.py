"""合成样本验证聚水潭 39 列文件往返与批量推仓；不包含客户原始表。"""
# ruff: noqa: F811 -- pytest uses the imported bundle fixture through a parameter of the same name.

import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
import xlrd
from openpyxl import Workbook
from sqlalchemy import func, select, text, update

from app.core.exceptions import AppException
from app.core.tenancy import tenant_id_ctx
from app.modules.promotion.jst_files import JST_ORDER_HEADERS, parse_jst_result
from app.modules.promotion.jst_models import JstShipmentExport, JstWarehouseSettings
from app.modules.promotion.jst_schemas import (
    JstExportRequest,
    JstImportOptions,
    JstImportRow,
    ShipmentBatchRequest,
)
from app.modules.promotion.jst_service import JstWarehouseService
from app.modules.promotion.models import Promotion
from app.modules.promotion.service import PromotionService
from tests.api.test_warehouse_api import _call, _goods
from tests.integration.test_bundle_components import (
    bundle,  # noqa: F401 -- shared synthetic fixture
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
def tenant_ctx(tenant_a: Any) -> Any:
    token = tenant_id_ctx.set(tenant_a.id)
    yield
    tenant_id_ctx.reset(token)


@pytest_asyncio.fixture
async def sample(
    session, tenant_a, flow_users, product_factory, blogger_factory, promotion_factory, tenant_ctx
):
    async def create(*, two=False, **kw):
        style = await product_factory.style()
        sku = await product_factory.sku(
            style, sku_code=f"001-{uuid4().hex[:6]}", base_price=Decimal("527")
        )
        items = [(style, sku)]
        if two:
            second = await product_factory.style()
            second_sku = await product_factory.sku(second, base_price=Decimal("123"))
            items.append((second, second_sku))
        goods = await _goods(session, tenant_a, *(i[0] for i in items), is_suit=two)
        props = {
            "ship_status": "待打单",
            "receiver_name": "合成收件人",
            "receiver_phone": "13800000000",
            "receiver_address": "浙江省杭州市西湖区合成地址 1 号",
            "ship_pushed_at": datetime.now(UTC) - timedelta(hours=1),
        }
        props.update(kw)
        p = await promotion_factory.promotion(
            style=style,
            blogger=await blogger_factory.blogger(),
            pr=flow_users.pr,
            sku_id=sku.id,
            goods_main_id=goods.id,
            items=items,
            **props,
        )
        await session.commit()
        return p, items

    return create


def options(*ids, **kw):
    return JstExportRequest(
        promotion_ids=list(ids),
        shop_name="合成线下店",
        buyer_prefix="寄样",
        price_mode=kw.pop("price_mode", "sku_base_price"),
        payment_state=kw.pop("payment_state", "unpaid"),
        **kw,
    )


async def mapping(session, pid):
    return await session.scalar(
        select(JstShipmentExport).where(JstShipmentExport.promotion_id == pid)
    )


def returned(export, items, **kw):
    props = {
        "shop_name": export.shop_name,
        "online_order_id": export.online_order_id,
        "quantity": 1,
        "waybill": "SF000012345678901234",
        "courier": None,
        "shipped_at": None,
    }
    props.update(kw)
    return [
        JstImportRow(excel_row=n + 2, sku_code=sku.sku_code, **props)
        for n, (_, sku) in enumerate(items)
    ]


async def test_native_xls_has_39_columns_and_all_members(session, sample, flow_users):
    p, items = await sample(two=True)
    service = JstWarehouseService(PromotionService(session))
    content = await service.export(options(p.id), flow_users.warehouse)
    assert content[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
    book = xlrd.open_workbook(file_contents=content)
    sheet = book.sheet_by_index(0)
    assert sheet.ncols == 39 and sheet.nrows == 3
    assert tuple(sheet.row_values(0)) == JST_ORDER_HEADERS
    assert [sheet.cell_value(i, 20) for i in (1, 2)] == [s.sku_code for _, s in items]
    assert sheet.cell_value(1, 10) == 650 and sheet.cell_value(1, 24) == 527
    assert sheet.cell_value(2, 0) == ""  # 模板的连续多商品行
    assert sheet.cell_value(1, 6) == "" and sheet.cell_value(1, 32) == "待付款"
    assert sheet.cell_value(1, 12) == "13800000000"
    first_id = sheet.cell_value(1, 0)
    again = xlrd.open_workbook(
        file_contents=await service.export(options(p.id), flow_users.warehouse)
    )
    assert again.sheet_by_index(0).cell_value(1, 0) == first_id
    assert (await service.settings(flow_users.warehouse)).price_mode == "sku_base_price"


async def test_zero_sample_explicit_no_fake_payment(session, sample, flow_users):
    p, _ = await sample()
    content = await JstWarehouseService(PromotionService(session)).export(
        options(p.id, price_mode="sample_zero"), flow_users.warehouse
    )
    sheet = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
    assert sheet.cell_value(1, 10) == sheet.cell_value(1, 24) == 0
    assert sheet.cell_value(1, 6) == ""
    with pytest.raises(ValueError, match="实际付款时间"):
        options(p.id, payment_state="paid")


async def test_changed_address_requires_explicit_new_order(session, sample, flow_users):
    p, _ = await sample()
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(p.id), flow_users.warehouse)
    old = (await mapping(session, p.id)).online_order_id
    p.receiver_address = "浙江省杭州市西湖区新的合成地址"
    await session.commit()
    with pytest.raises(AppException) as exc:
        await service.export(options(p.id), flow_users.warehouse)
    assert exc.value.code == "JST_EXPORT_CHANGED"
    await service.export(options(p.id, replace_changed=True), flow_users.warehouse)
    assert (await mapping(session, p.id)).online_order_id != old


async def test_changed_amount_options_requires_new_order(session, sample, flow_users):
    p, _ = await sample()
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(p.id), flow_users.warehouse)
    with pytest.raises(AppException) as exc:
        await service.export(options(p.id, price_mode="sample_zero"), flow_users.warehouse)
    assert exc.value.code == "JST_EXPORT_CHANGED"


async def test_register_then_confirm_and_repeat_is_idempotent(session, sample, flow_users):
    p, items = await sample(two=True)
    pid = p.id
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(pid), flow_users.warehouse)
    rows = returned(await mapping(session, pid), items)
    register = JstImportOptions(courier="顺丰")
    result = await service.import_results(rows, register, flow_users.warehouse)
    assert result.items[0].status == "success"
    saved = await session.get(Promotion, pid)
    assert saved.ship_status == "待打单" and saved.shipped_at is None
    assert (await service.import_results(rows, register, flow_users.warehouse)).items[
        0
    ].status == "skipped"
    actual = datetime.now(UTC) - timedelta(minutes=10)
    for row in rows:
        row.shipped_at = actual
    confirm = JstImportOptions(courier="顺丰", confirm_shipped=True)
    assert (await service.import_results(rows, confirm, flow_users.warehouse)).items[
        0
    ].status == "success"
    assert (await service.import_results(rows, confirm, flow_users.warehouse)).items[
        0
    ].status == "skipped"
    saved = await session.get(Promotion, pid)
    assert saved.ship_status == "已发货" and saved.shipped_at == actual


@pytest.mark.parametrize(
    "bad",
    [
        "missing_sku",
        "duplicate",
        "parcel",
        "missing_courier",
        "missing_date",
        "wrong_shop",
        "future_date",
    ],
)
async def test_bad_group_preserved(session, sample, flow_users, bad):
    p, items = await sample(two=True)
    pid = p.id
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(pid), flow_users.warehouse)
    rows = returned(await mapping(session, pid), items)
    request = JstImportOptions(courier="顺丰")
    if bad == "missing_sku":
        rows.pop()
    elif bad == "duplicate":
        rows.append(rows[-1])
    elif bad == "parcel":
        rows[-1].waybill = "SFOTHER"
    elif bad == "missing_courier":
        request.courier = None
    elif bad == "missing_date":
        request.confirm_shipped = True
    elif bad == "wrong_shop":
        for row in rows:
            row.shop_name = "另一店铺"
    else:
        for row in rows:
            row.shipped_at = datetime.now(UTC) + timedelta(days=1)
    assert (await service.import_results(rows, request, flow_users.warehouse)).items[
        0
    ].status == "failed"
    saved = await session.get(Promotion, pid)
    assert saved.ship_status == "待打单" and saved.ship_waybill is None


async def test_batch_preview_and_mixed_commit(session, sample, flow_users):
    good, _ = await sample(ship_status="待发货", ship_pushed_at=None)
    bad, _ = await sample(ship_status="待发货", ship_pushed_at=None, receiver_address=None)
    good_id, bad_id = good.id, bad.id
    service = JstWarehouseService(PromotionService(session))
    preview = await service.push_batch(
        ShipmentBatchRequest(promotion_ids=[good_id, bad_id], preview=True), flow_users.pr_manager
    )
    assert [r.status for r in preview.items] == ["ready", "failed"]
    assert (await session.get(Promotion, good_id)).ship_status == "待发货"
    result = await service.push_batch(
        ShipmentBatchRequest(promotion_ids=[good_id, bad_id]), flow_users.pr_manager
    )
    assert [r.status for r in result.items] == ["success", "failed"]
    assert (await session.get(Promotion, good_id)).ship_status == "待打单"
    assert (await session.get(Promotion, bad_id)).ship_status == "待发货"
    repeat = await service.push_batch(
        ShipmentBatchRequest(promotion_ids=[good_id]), flow_users.pr_manager
    )
    assert repeat.items[0].status == "skipped"


async def test_api_permissions_settings_readonly_and_export(session, sample, flow_users):
    p, _ = await sample()
    for path, method, body in [
        ("/api/warehouse/jst/settings", "GET", None),
        ("/api/warehouse/jst/export", "POST", options(p.id).model_dump(mode="json")),
        ("/api/promotions/ship/batch-push", "POST", {"promotion_ids": [str(p.id)]}),
    ]:
        denied = await _call(session, flow_users.pr, method, path, body)
        assert denied.status_code == 403, denied.text
    response = await _call(session, flow_users.warehouse, "GET", "/api/warehouse/jst/settings")
    assert response.status_code == 200 and response.json() is None
    assert await session.scalar(select(func.count()).select_from(JstWarehouseSettings)) == 0
    response = await _call(
        session,
        flow_users.warehouse,
        "POST",
        "/api/warehouse/jst/export",
        options(p.id).model_dump(mode="json"),
    )
    assert response.status_code == 200, response.text
    assert response.content[:8] == bytes.fromhex("d0cf11e0a1b11ae1")


async def test_mapping_rls_other_tenant_hidden(session, sample, flow_users, tenant_b):
    p, _ = await sample()
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(p.id), flow_users.warehouse)
    await session.execute(text("SET LOCAL ROLE clothing_app"))
    await session.execute(
        text(
            "SELECT set_config('app.tenant_id', :t, true), set_config('app.bypass_rls', 'off', true)"
        ),
        {"t": str(tenant_b.id)},
    )
    assert await session.scalar(select(func.count()).select_from(JstShipmentExport)) == 0
    assert await session.scalar(select(func.count()).select_from(JstWarehouseSettings)) == 0
    await session.execute(text("RESET ROLE"))


@pytest.mark.parametrize("extension", ["xls", "xlsx"])
async def test_native_result_parser(extension):
    headers = ["线上订单号", "店铺名称", "商品编码", "数量", "快递单号", "发货日期"]
    values = ["CK001", "合成店铺", "000123-M", 1, "000123456789012345678", "2026-12-01 09:30:00"]
    stream = io.BytesIO()
    if extension == "xlsx":
        book = Workbook()
        sheet = book.active
        sheet.append(headers)
        sheet.append(values)
        book.save(stream)
    else:
        import xlwt

        book = xlwt.Workbook()
        sheet = book.add_sheet("结果")
        for row, fields in enumerate((headers, values)):
            for column, value in enumerate(fields):
                sheet.write(row, column, value)
        book.save(stream)
    rows = parse_jst_result(stream.getvalue(), "合成结果." + extension)
    assert rows[0].error is None
    assert rows[0].sku_code == "000123-M" and rows[0].waybill == values[4]
    assert rows[0].courier is None
    assert rows[0].shipped_at == datetime(2026, 12, 1, 1, 30, tzinfo=UTC)


async def test_reject_renamed_file_and_invalid_headers():
    with pytest.raises(ValueError, match="真正的 XLS"):
        parse_jst_result(b"<html>not xls</html>", "伪.xls")
    book = Workbook()
    book.active.append(["线上订单号", "商品编码"])
    stream = io.BytesIO()
    book.save(stream)
    with pytest.raises(ValueError, match="缺少列"):
        parse_jst_result(stream.getvalue(), "不完整.xlsx")


async def test_multipart_result_route_and_role_gate(session, sample, flow_users):
    from httpx import ASGITransport, AsyncClient

    from app.core.db import get_session
    from app.main import app
    from app.modules.auth.deps import get_current_perms, get_current_user_active
    from app.modules.auth.service import AuthService

    p, items = await sample()
    pid = p.id
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(pid), flow_users.warehouse)
    exported = await mapping(session, pid)
    book = Workbook()
    book.active.append(["线上订单号", "店铺名称", "商品编码", "数量", "快递单号", "发货日期"])
    book.active.append(
        [
            exported.online_order_id,
            exported.shop_name,
            items[0][1].sku_code,
            1,
            "SF0099",
            "2026-12-01 08:30:00",
        ]
    )
    stream = io.BytesIO()
    book.save(stream)

    async def override_session():
        yield session

    def fixed(value):
        return lambda: value

    try:
        app.dependency_overrides[get_session] = override_session
        for user, status in [(flow_users.pr, 403), (flow_users.warehouse, 200)]:
            perms = await AuthService(session).load_effective_permissions(user.id)
            app.dependency_overrides[get_current_user_active] = fixed(user)
            app.dependency_overrides[get_current_perms] = fixed(perms)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/warehouse/jst/import",
                    files={"file": ("合成回传.xlsx", stream.getvalue())},
                    data={"courier": "顺丰", "confirm_shipped": "false"},
                )
            assert response.status_code == status, response.text
            if status == 200:
                assert response.json()["items"][0]["status"] == "success"
        saved = await session.get(Promotion, pid)
        assert saved.ship_status == "待打单" and saved.ship_waybill == "SF0099"
    finally:
        for dep in (get_session, get_current_perms, get_current_user_active):
            app.dependency_overrides.pop(dep, None)


async def test_snapshot_change_blocks_old_return(session, sample, flow_users):
    p, items = await sample()
    pid = p.id
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(pid), flow_users.warehouse)
    rows = returned(await mapping(session, pid), items)
    p.receiver_name = "另一个合成收件人"
    await session.commit()
    result = await service.import_results(
        rows, JstImportOptions(courier="顺丰"), flow_users.warehouse
    )
    assert result.items[0].status == "failed" and "已变化" in result.items[0].message
    assert (await session.get(Promotion, pid)).ship_waybill is None


async def test_failed_group_then_valid_same_goods_clears_expired_cache(
    session, sample, flow_users, blogger_factory, promotion_factory
):
    first, items = await sample(two=True)
    second = await promotion_factory.promotion(
        style=items[0][0],
        blogger=await blogger_factory.blogger(),
        pr=flow_users.pr,
        sku_id=items[0][1].id,
        goods_main_id=first.goods_main_id,
        items=items,
        ship_status="待打单",
        receiver_name="合成收件人",
        receiver_phone="13800000000",
        receiver_address="浙江省杭州市西湖区合成地址",
        ship_pushed_at=datetime.now(UTC) - timedelta(hours=1),
    )
    await session.commit()
    first_id, second_id = first.id, second.id
    service = JstWarehouseService(PromotionService(session))
    await service.export(options(first_id, second_id), flow_users.warehouse)
    rows = returned(await mapping(session, first_id), items, courier="未知快递")
    rows += returned(await mapping(session, second_id), items)
    result = await service.import_results(
        rows, JstImportOptions(courier="顺丰"), flow_users.warehouse
    )
    assert [r.status for r in result.items] == ["failed", "success"]
    assert (await session.get(Promotion, first_id)).ship_waybill is None
    assert (await session.get(Promotion, second_id)).ship_waybill is not None


async def test_rebuilt_mapping_while_waiting_for_order_lock_is_rejected(
    session, sample, flow_users, monkeypatch
):
    p, items = await sample()
    pid = p.id
    promotion = PromotionService(session)
    service = JstWarehouseService(promotion)
    await service.export(options(pid), flow_users.warehouse)
    rows = returned(await mapping(session, pid), items)
    original = promotion._writable_promotion

    async def after_lock(*args, **kwargs):
        value = await original(*args, **kwargs)
        await session.execute(
            update(JstShipmentExport)
            .where(JstShipmentExport.promotion_id == pid)
            .values(online_order_id="CKREBUILT")
            .execution_options(synchronize_session=False)
        )
        return value

    monkeypatch.setattr(promotion, "_writable_promotion", after_lock)
    result = await service.import_results(
        rows, JstImportOptions(courier="顺丰"), flow_users.warehouse
    )
    assert result.items[0].status == "failed" and "重新生成" in result.items[0].message
    assert (await session.get(Promotion, pid)).ship_waybill is None


async def test_same_style_components_push_export_and_confirm(
    bundle, session, flow_users, blogger_factory, tenant_ctx
):
    from app.modules.promotion.enums import ShipStatus
    from app.modules.promotion.schemas import GoodsItemIn, PromotionCreate, PromotionShipPushRequest

    style, top, skirt, goods, _ = bundle
    promotion = PromotionService(session)
    p = await promotion.create_promotion(
        PromotionCreate(
            style_id=style.id,
            goods_main_id=goods.id,
            blogger_id=(await blogger_factory.blogger()).id,
            cooperation_mode="送拍",
            platform="抖音",
            quote_amount=Decimal("200"),
            scheduled_publish_date=(datetime.now(UTC) + timedelta(days=4)).date(),
            need_shipping=True,
            receiver_name="合成收件人",
            receiver_phone="13800000000",
            receiver_address="浙江省杭州市合成地址",
            items=[
                GoodsItemIn(style_id=style.id, sku_id=top.id, component_key="上衣"),
                GoodsItemIn(style_id=style.id, sku_id=skirt.id, component_key="半裙"),
            ],
        ),
        flow_users.admin,
        ship_status=ShipStatus.PENDING,
    )
    await promotion.ship_push(p.id, PromotionShipPushRequest(), flow_users.pr_manager)
    service = JstWarehouseService(promotion)
    content = await service.export(options(p.id, price_mode="sample_zero"), flow_users.warehouse)
    sheet = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
    assert [sheet.cell_value(i, 20) for i in (1, 2)] == [top.sku_code, skirt.sku_code]
    rows = returned(
        await mapping(session, p.id),
        [(style, top), (style, skirt)],
        shipped_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    result = await service.import_results(
        rows, JstImportOptions(courier="顺丰", confirm_shipped=True), flow_users.warehouse
    )
    assert result.items[0].status == "success"
    stored = await session.get(Promotion, p.id)
    assert stored.ship_status == "已发货" and stored.cost_snapshot == Decimal("115")
    assert stored.quote_amount == Decimal("200")
