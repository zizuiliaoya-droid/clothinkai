"""Write normalized local records into the distributed ERP workbook. No network access."""
import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from openpyxl import load_workbook

MAIN, POSTS = "合作清单", "其他约定账号"
SOURCE = "来源记录编号"


def export(source, destination):
    data = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or set(data) - {MAIN, POSTS} or not data.get(MAIN):
        raise ValueError("请提供合作清单，其他约定账号可省略")
    template = Path(__file__).resolve().parents[1] / "assets" / "历史合作接入模板.xlsx"
    book = load_workbook(template)
    seen = set()
    for name in (MAIN, POSTS):
        sheet = book[name]
        headers = {c.value: c.column for c in sheet[5] if c.value}
        options = {}
        for rule in sheet.data_validations.dataValidation:
            for area in rule.sqref.ranges:
                options[area.min_col] = set(rule.formula1.strip('"').split(","))
        records = data.get(name, [])
        if not isinstance(records, list):
            raise ValueError(f"{name} 应为对象数组")
        for row, record in enumerate(records, 6):
            if not isinstance(record, dict) or set(record) - headers.keys():
                raise ValueError(f"{name} 第 {row} 行包含未知字段")
            key = record.get(SOURCE)
            if not isinstance(key, str) or not key.strip() or key != key.strip():
                raise ValueError(f"{name} 第 {row} 行需要稳定文本编号")
            if name == MAIN:
                if key in seen:
                    raise ValueError(f"{name} 第 {row} 行重复编号")
                seen.add(key)
            elif key not in seen:
                raise ValueError(f"{name} 第 {row} 行没有对应主记录")
            for header, value in record.items():
                if value is None or value == "":
                    continue
                col = headers[header]
                if col in options and value not in options[col]:
                    raise ValueError(f"{name} 第 {row} 行 {header} 不属于模板选项")
                cell = sheet.cell(row, col)
                if header.endswith("日期"):
                    cell.value = date.fromisoformat(str(value))
                    cell.number_format = "yyyy-mm-dd"
                elif header.endswith("（元）"):
                    try:
                        amount = Decimal(str(value))
                    except InvalidOperation as error:
                        raise ValueError(f"第 {row} 行 {header} 应为金额") from error
                    if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
                        raise ValueError(f"第 {row} 行 {header} 金额格式错误")
                    cell.value = amount
                    cell.number_format = "#,##0.00"
                else:
                    if not isinstance(value, str):
                        raise ValueError(f"第 {row} 行 {header} 请用文本，保留账号和编号前导零")
                    cell.value = value
                    cell.data_type = "s"
    with destination.open("xb") as stream:
        book.save(stream)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export(args.source, args.destination)

