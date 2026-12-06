from io import BytesIO

from openpyxl import load_workbook

from app.modules.importer.adapters.jst import JST_COLUMNS, JST_EXPORT_HEADERS, build_jst_template
from app.modules.importer.adapters.style_sku import StyleSkuImportAdapter


def test_original_42_column_empty_template_and_fixed_whitelist():
    workbook = load_workbook(BytesIO(build_jst_template()))
    sheet = workbook.worksheets[0]
    assert sheet.max_row == 1 and sheet.max_column == 42
    assert tuple(cell.value for cell in sheet[1]) == JST_EXPORT_HEADERS
    assert sum(cell.font.color.rgb == "00FF0000" for cell in sheet[1]) == 30

    class MustNotRead:
        def __str__(self):
            raise AssertionError("红列不得解析")

    row = {
        header: None if header in JST_COLUMNS else MustNotRead() for header in JST_EXPORT_HEADERS
    }
    row.update({"款式编码": "DEMO", "商品编码": "DEMO-SKU", "颜色及规格": "蓝;M"})
    parsed = StyleSkuImportAdapter().parse_row(row, None)
    assert parsed["style_name"] == "DEMO" and parsed["color"] == "蓝" and parsed["size"] == "M"
    assert "purchase_price" not in parsed and "tag_price" not in parsed
