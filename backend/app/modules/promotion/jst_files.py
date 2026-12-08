"""聚水潭原生建单 XLS 与发货回传解析；只处理文件，不访问业务库。"""

import io
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.promotion.jst_schemas import JstExportRequest, JstImportRow

TZ = ZoneInfo("Asia/Shanghai")
MAX_ROWS = 5000
MAX_FILE_BYTES = 10 * 1024 * 1024
JST_ORDER_HEADERS = (
    "线上订单号",
    "下单时间",
    "买家帐号（必填）",
    "收款账号",
    "支付单号",
    "付款方式",
    "付款时间（不填写订单导入后为待支付状态）",
    "卖家备注",
    "买家留言",
    "运费",
    "应付金额",
    "收货人姓名（必填）",
    "手机（必填）",
    "固话",
    "省份（必填）",
    "城市（必填）",
    "区县（必填）",
    "地址（必填）",
    "邮编",
    "线上商品编码",
    "商品编码（必填）",
    "商品名称",
    "颜色及规格",
    "数量（必填）",
    "商品单价（必填）",
    "是否赠品",
    "单位用量",
    "生产批次",
    "生产日期",
    "快递公司",
    "快递单号",
    "发货时间",
    "状态",
    "业务员",
    "便签|线下备注",
    "店铺名称",
    "最晚发货时间",
    "达人ID",
    "达人名称",
)


@dataclass(frozen=True)
class JstExportItem:
    sku_code: str
    name: str
    spec: str
    price: Decimal
    quantity: int = 1


@dataclass(frozen=True)
class JstExportOrder:
    online_order_id: str
    internal_code: str
    ordered_at: datetime
    receiver_name: str
    receiver_phone: str
    receiver_address: str
    items: tuple[JstExportItem, ...]


def build_jst_workbook(orders: Iterable[JstExportOrder], options: JstExportRequest) -> bytes:
    import xlwt

    book = xlwt.Workbook(encoding="utf-8")
    sheet = book.add_sheet("订单信息")
    for col, header in enumerate(JST_ORDER_HEADERS):
        sheet.write(0, col, header)
        sheet.col(col).width = 20 * 256
    row = 1
    for order in orders:
        total = sum((item.price * item.quantity for item in order.items), Decimal("0"))
        for index, item in enumerate(order.items):
            values: dict[int, Any] = {
                20: item.sku_code,
                21: item.name,
                22: item.spec,
                23: item.quantity,
                24: float(item.price),
                25: "是" if options.price_mode == "sample_zero" else "否",
            }
            # 与用户模板一致：一单首行写订单头，其余行只写商品，保持紧邻。
            if index == 0:
                values.update(
                    {
                        0: order.online_order_id,
                        1: order.ordered_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                        2: f"{options.buyer_prefix}-{order.online_order_id}",
                        6: options.paid_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
                        if options.paid_at
                        else "",
                        7: f"推广寄样 {order.internal_code}",
                        9: 0,
                        10: float(total),
                        11: order.receiver_name,
                        12: order.receiver_phone,
                        17: order.receiver_address,
                        32: "已付款待审核" if options.payment_state == "paid" else "待付款",
                        35: options.shop_name,
                    }
                )
            for col, value in values.items():
                # xlwt.write(str) 生成字符串，不执行以 = 开头的客户文本。
                sheet.write(row, col, value)
            row += 1
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _datetime(value: Any) -> datetime | None:
    if value is None or _text(value) in ("", "-", "—"):
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, datetime.min.time())
    else:
        raw = _text(value).replace("/", "-")
        try:
            result = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError("发货日期格式无效") from exc
    if result.year < 2000:
        raise ValueError("发货日期无效")
    return (
        result.replace(tzinfo=TZ).astimezone(UTC)
        if result.tzinfo is None
        else result.astimezone(UTC)
    )


def _read_rows(raw: bytes, filename: str) -> list[list[Any]]:
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise ValueError("请选择不超过 10 MB 的 Excel 文件")
    if filename.lower().endswith(".xls"):
        import xlrd

        if not raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
            raise ValueError("请上传真正的 XLS 文件，不要修改其他文件的扩展名")
        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        try:
            sheet = book.sheet_by_index(0)
            if sheet.nrows > MAX_ROWS + 20:
                raise ValueError("一次最多导入 5,000 行，请分批上传")
            return [
                [
                    xlrd.xldate_as_datetime(cell.value, book.datemode)
                    if cell.ctype == xlrd.XL_CELL_DATE
                    else cell.value
                    for cell in sheet.row(r)
                ]
                for r in range(sheet.nrows)
            ]
        finally:
            book.release_resources()
    if filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        try:
            result = []
            for row in book.worksheets[0].iter_rows(values_only=True):
                result.append(list(row))
                if len(result) > MAX_ROWS + 20:
                    raise ValueError("一次最多导入 5,000 行，请分批上传")
            return result
        finally:
            book.close()
    raise ValueError("仅支持 XLS / XLSX 发货结果文件")


def parse_jst_result(raw: bytes, filename: str) -> list[JstImportRow]:
    try:
        data = _read_rows(raw, filename)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法读取 Excel，请检查文件是否损坏或加密") from exc
    header_index = next(
        (i for i, row in enumerate(data[:20]) if "线上订单号" in [_text(v) for v in row]), None
    )
    if header_index is None:
        raise ValueError("未找到聚水潭表头：线上订单号")
    headers = [_text(v) for v in data[header_index]]
    required = {"线上订单号", "店铺名称", "商品编码", "数量", "快递单号"}
    missing = required - set(headers)
    if missing:
        raise ValueError("缺少列：" + "、".join(sorted(missing)))
    if any(n > 1 for h, n in Counter(headers).items() if h in required | {"发货日期", "快递公司"}):
        raise ValueError("关键列重复，请使用原始聚水潭导出表")
    rows = []
    for i, cells in enumerate(data[header_index + 1 :], start=header_index + 2):
        if not any(_text(v) for v in cells):
            continue
        values = dict(zip(headers, cells, strict=False))
        error = None
        quantity = 0
        shipped_at = None
        try:
            quantity_value = Decimal(_text(values.get("数量")))
            if (
                not quantity_value.is_finite()
                or quantity_value <= 0
                or quantity_value != quantity_value.to_integral_value()
            ):
                raise ValueError("数量必须为正整数")
            quantity = int(quantity_value)
            shipped_at = _datetime(values.get("发货日期"))
        except (ValueError, InvalidOperation) as exc:
            error = str(exc) if isinstance(exc, ValueError) else "数量格式无效"
        for field in ("线上订单号", "店铺名称", "商品编码", "快递单号"):
            if not _text(values.get(field)):
                error = f"缺少{field}"
            if field != "店铺名称" and isinstance(values.get(field), int | float):
                if len(_text(values[field])) > 15:
                    error = (
                        f"{field}超过15位且为数字单元格，可能已丢失精度，请从原始数据按文本重新导出"
                    )
        rows.append(
            JstImportRow(
                excel_row=i,
                online_order_id=_text(values.get("线上订单号")),
                shop_name=_text(values.get("店铺名称")),
                sku_code=_text(values.get("商品编码")),
                quantity=quantity,
                waybill=_text(values.get("快递单号")),
                courier=_text(values.get("快递公司")) or None,
                shipped_at=shipped_at,
                error=error,
            )
        )
    if not rows:
        raise ValueError("文件中没有发货结果")
    if len(rows) > MAX_ROWS:
        raise ValueError("一次最多导入 5,000 行，请分批上传")
    return rows
