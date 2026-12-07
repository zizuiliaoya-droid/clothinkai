"""合成 BIFF8 回归；不包含任何客户原表、商品 ID 或链接。"""

import io
from datetime import date, datetime
from decimal import Decimal

import pytest
import xlwt
from openpyxl import Workbook

from app.modules.importer.adapters.qianniu import QianniuImportAdapter
from app.modules.importer.adapters.wanxiangtai import WanxiangtaiImportAdapter
from app.modules.importer.file_layout import LayoutNotFoundError, XlsxLayout
from app.modules.importer.service import ImportService
from app.modules.importer.xls_reader import XlsFormatError
from app.tasks.import_tasks import _parse_failure_reason, _parse_rows


def xls_bytes(rows, *, date_1904=False, sheet_name="数据"):
    book = xlwt.Workbook()
    book.dates_1904 = date_1904
    sheet = book.add_sheet(sheet_name)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            style = (
                xlwt.easyxf(num_format_str="YYYY-MM-DD")
                if isinstance(value, date)
                else xlwt.Style.default_style
            )
            sheet.write(r, c, value, style)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def test_qianniu_biff8_skips_four_empty_rows_and_preserves_text_ids():
    raw = xls_bytes(
        [
            [],
            [],
            [],
            [],
            [
                "统计日期",
                "商品ID",
                "商品访客数",
                "支付金额",
                "支付件数",
                "成功退款金额",
                "商品加购件数",
            ],
            ["2026-12-06", "00012345678901234567", "1,234", "1,234.56", "7", "0.25", "9"],
        ]
    )
    ImportService._assert_format("原表.XLS", "application/vnd.ms-excel")
    rows = _parse_rows(raw, "原表.XLS")
    assert rows[0][0] == 1
    parsed = QianniuImportAdapter().parse_row(rows[0][1], None)
    assert not QianniuImportAdapter().validate(parsed)
    assert parsed["platform_id"] == "00012345678901234567"
    assert parsed["date"] == date(2026, 12, 6)
    assert parsed["visitors"] == 1234
    assert parsed["pay_amount"] == Decimal("1234.56")
    assert parsed["refund_amount"] == Decimal("0.25")
    assert parsed["add_cart_count"] == 9


@pytest.mark.parametrize("date_1904", [False, True])
def test_wanxiangtai_biff8_date_integer_decimal_and_blanks(date_1904):
    raw = xls_bytes(
        [
            [
                "日期",
                "主体ID",
                "主体类型",
                "花费",
                "展现量",
                "点击量",
                "总成交金额",
                "总购物车数",
                "点击率",
                "空值",
            ],
            [datetime(2026, 12, 6), "000123", "商品", 12.35, 105, 4, 26.75, 2, 0.125, None],
        ],
        date_1904=date_1904,
    )
    row = _parse_rows(raw, "商品报表.xls")[0][1]
    assert row["日期"] == "2026-12-06"
    assert row["展现量"] == "105" and row["空值"] == ""
    assert row["点击率"] == "0.125"
    adapter = WanxiangtaiImportAdapter()
    parsed = adapter.parse_row(row, None)
    assert not adapter.validate(parsed)
    assert parsed["platform_id"] == "000123"
    assert parsed["cost"] == Decimal("12.35")
    assert parsed["impressions"] == 105 and parsed["clicks"] == 4
    assert parsed["gmv"] == Decimal("26.75") and parsed["add_cart_count"] == 2


@pytest.mark.parametrize(
    "raw",
    [
        b"<html><table></table></html>",
        b"<?xml version='1.0'?><Workbook/>",
        b"invalid",
        bytes.fromhex("d0cf11e0a1b11ae1") + b"bad",
    ],
)
def test_xls_rejects_disguised_or_damaged_files(raw):
    with pytest.raises(XlsFormatError, match="XLS") as caught:
        _parse_rows(raw, "export.xls")
    assert _parse_failure_reason(caught.value) == str(caught.value)


def test_xls_layout_and_multiday_validation_unchanged():
    raw = xls_bytes([["说明"], ["主体ID", "日期"], ["000123", "20261205至20261206"]])
    layout = XlsxLayout(sheet="数据", header_marker="主体ID", required=True)
    row = _parse_rows(raw, "商品报表.xls", layout)[0][1]
    adapter = WanxiangtaiImportAdapter()
    assert "多天汇总" in adapter.validate(adapter.parse_row(row, None))[0]
    row["日期"] = "20261206至20261206"
    assert not adapter.validate(adapter.parse_row(row, None))
    with pytest.raises(LayoutNotFoundError):
        _parse_rows(raw, "商品报表.xls", XlsxLayout(sheet="缺失", required=True))


def test_csv_xlsx_branches_still_parse():
    expected = [(1, {"商品ID": "00123", "支付金额": "12.35"})]
    csv = "商品ID,支付金额\n00123,12.35\n".encode("utf-8-sig")
    assert _parse_rows(csv, "data.csv") == expected
    book = Workbook()
    book.active.append(["商品ID", "支付金额"])
    book.active.append(["00123", 12.35])
    output = io.BytesIO()
    book.save(output)
    assert _parse_rows(output.getvalue(), "data.xlsx") == expected
