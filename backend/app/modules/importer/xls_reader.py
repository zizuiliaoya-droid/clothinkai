"""读取真正的 BIFF XLS；不把 HTML/XML 伪装文件当成工作簿。"""

from typing import Any

from app.modules.importer.file_layout import (
    HEADER_SCAN_ROWS,
    LayoutNotFoundError,
    XlsxLayout,
    rename_duplicate_headers,
)


class XlsFormatError(ValueError):
    """给导入批次返回可操作的格式提示，不回显文件内容。"""


def parse_xls(
    raw: bytes, layout: XlsxLayout | None = None, *, percent_formats: bool = False
) -> list[tuple[int, dict[str, Any]]]:
    import struct

    import xlrd
    from xlrd.compdoc import CompDocError

    if not raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        raise XlsFormatError("XLS 内容不是 Excel 二进制工作簿；不支持改名的 HTML/XML 文件")
    book = None
    try:
        book = xlrd.open_workbook(
            file_contents=raw, on_demand=True, formatting_info=percent_formats
        )
        if layout is not None and layout.sheet and layout.sheet in book.sheet_names():
            sheet = book.sheet_by_name(layout.sheet)
        elif layout is not None and layout.sheet and layout.required:
            raise LayoutNotFoundError(layout.not_found_message())
        else:
            sheet = book.sheet_by_index(0)

        def row_values(row_index: int) -> list[str]:
            result: list[str] = []
            for cell in sheet.row(row_index):
                value = cell.value
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    value = ""
                elif cell.ctype == xlrd.XL_CELL_DATE:
                    # 按工作簿纪元解码；不能将日期序号或导出文件名当作业务日期。
                    value = xlrd.xldate_as_datetime(value, book.datemode).date().isoformat()
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    # xlrd 把所有数值读为 float；计数不能变成 "123.0"，金额不能取整。
                    value = int(value) if value.is_integer() else value
                    if percent_formats:
                        from app.modules.importer.adapters.blogger_audience import (
                            excel_percent_value,
                        )

                        fmt = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
                        value = excel_percent_value(value, fmt)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    raise XlsFormatError("XLS 含 Excel 错误单元格，请检查原表后重新导出")
                result.append(str(value))
            return result

        first_nonempty: int | None = None
        header_index: int | None = None
        nonempty = 0
        marker = layout.header_marker if layout else None
        for index in range(sheet.nrows):
            cells = [v.strip() for v in row_values(index)]
            if not any(cells):
                continue
            nonempty += 1
            if first_nonempty is None:
                first_nonempty = index
            if marker is None or marker in cells:
                header_index = index
                break
            if nonempty >= HEADER_SCAN_ROWS:
                break
        if header_index is None:
            if layout is not None and marker and layout.required:
                raise LayoutNotFoundError(layout.not_found_message())
            header_index = first_nonempty
        if header_index is None:
            return []
        headers = [v.strip() for v in row_values(header_index)]
        if layout is not None and layout.group_prefix_duplicates:
            above = row_values(header_index - 1) if header_index else []
            headers = rename_duplicate_headers(headers, above if any(above) else None)
        return [
            (
                index - header_index,
                {headers[c] or f"col_{c}": value for c, value in enumerate(row_values(index))},
            )
            for index in range(header_index + 1, sheet.nrows)
        ]
    except (xlrd.XLRDError, CompDocError, struct.error, IndexError, OverflowError) as exc:
        raise XlsFormatError("无法读取 XLS 工作簿，请检查文件是否损坏、加密或重新导出") from exc
    finally:
        if book is not None:
            book.release_resources()
