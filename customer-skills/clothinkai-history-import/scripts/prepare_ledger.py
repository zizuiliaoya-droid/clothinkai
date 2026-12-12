"""Convert one local Excel sheet to draft records. No network, macros or uploads."""
import argparse
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
from pathlib import Path
from posixpath import dirname, join, normpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, range_boundaries
from openpyxl.utils.datetime import from_excel

from build_workbook import MAIN, SOURCE, export


def links(source, sheet, columns):
    """Read only hyperlink targets, also for WPS files with embedded images."""
    def relations(z, name):
        if name not in z.namelist():
            return {}
        return {r.get("Id"): r.get("Target", "") for r in ET.fromstring(z.read(name))}

    def target(node, rel):
        return next((rel.get(v, "") for k, v in node.attrib.items() if k.endswith("}id")), "")

    out = {}
    if not columns:
        return out
    with ZipFile(source) as z:
        sheets = ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet")
        tab = next(s for s in sheets if s.get("name") == sheet)
        p = normpath(join("xl", target(tab, relations(z, "xl/_rels/workbook.xml.rels")))).lstrip("/")
        rel = relations(z, join(dirname(p), "_rels", p.split("/")[-1] + ".rels"))
        with z.open(p) as stream:
            for _, node in ET.iterparse(stream):
                if node.tag.endswith("}hyperlink"):
                    url = target(node, rel)
                    a, lo, b, hi = range_boundaries(node.get("ref"))
                    if a == b and a in columns and url.startswith(("http://", "https://")):
                        if not lo or not hi or hi - lo > 12000:
                            raise ValueError("请核对跨行超链接范围")
                        for row in range(lo, hi + 1):
                            out[row, a] = url
                node.clear()
    return out


def clean(field, value, epoch):
    text = str(value).strip()
    if field.endswith("日期"):
        if isinstance(value, (int, float)) and 1 <= value <= 100000:
            value = from_excel(value, epoch)
        if isinstance(value, (date, datetime)):
            return value.isoformat()[:10]
        return datetime.strptime(text.replace("/", "-").replace(".", "-"), "%Y-%m-%d").date().isoformat()
    if field.endswith("（元）"):
        if not re.fullmatch(r"[¥￥]?\s*(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", text):
            raise ValueError("请核实金额")
        return str(Decimal(text.strip("¥￥").strip().replace(",", "")))
    if isinstance(value, (int, float)) and len(text) > 15:
        raise ValueError("长编号需核对原始文本")
    return text


def data_book(source):
    # WPS validation tags can carry an id that openpyxl rejects even in read-only
    # mode. Build a values-only view in memory, without copying media or macros.
    buf = BytesIO()
    keep = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels", "xl/styles.xml", "xl/sharedStrings.xml"}
    with ZipFile(source) as original, ZipFile(buf, "w") as slim:
        for name in original.namelist():
            if name in keep:
                slim.writestr(name, original.read(name))
            elif re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                data = original.read(name)
                end = re.search(rb"</(?:[\w.-]+:)?sheetData\s*>", data)
                root = re.search(rb"<((?:[\w.-]+:)?worksheet)\b", data)
                if end and root:
                    data = data[:end.end()] + b"</" + root[1] + b">"
                slim.writestr(name, data)
    buf.seek(0)
    return load_workbook(buf, read_only=True, data_only=True, keep_links=False)


def prepare(source, mapping, dest):
    name = mapping["工作表"]
    header = int(mapping["表头行"])
    prefix = mapping.get("首次编号前缀")
    fields = {k: column_index_from_string(v) for k, v in mapping["字段"].items()}
    url_fields = {k: column_index_from_string(v) for k, v in mapping.get("超链接", {}).items()}
    fixed = mapping.get("固定值", {})
    lookup = mapping.get("值对照", {})
    template = load_workbook(Path(__file__).resolve().parents[1] / "assets" / "历史合作接入模板.xlsx")
    columns = {c.column: c.value for c in template[MAIN][5] if c.value}
    enums = {columns[area.min_col]: set(d.formula1.strip('"').split(","))
             for d in template[MAIN].data_validations.dataValidation for area in d.sqref.ranges}
    if not fields or (set(fields) | set(url_fields) | set(fixed) | set(lookup)) - set(columns.values()):
        raise ValueError("请按标准模板列名配置字段")
    if set(fields) & set(fixed) or SOURCE in fixed or not (prefix or SOURCE in fields):
        raise ValueError("固定值不可覆盖原列。必须指定原始编号列或首次编号前缀")
    if any(k not in {"主账号主页", "主账号发文链接"} for k in url_fields):
        raise ValueError("超链接仅用于主页或发文列")
    ids = set()
    results, issues = [], []
    book = data_book(source)
    try:
        sheet = book[name]
        sheet.reset_dimensions()
        urls = links(source, name, set(url_fields.values()))
        rows = sheet.iter_rows(min_row=header, max_col=max([*fields.values(), *url_fields.values()]))
        titles = next(rows)
        for number, cells in enumerate(rows, header + 1):
            values = {k: cells[c - 1] for k, c in fields.items() if cells[c-1].value not in ("", None)}
            if not values or all(cell.value == titles[fields[k]-1].value for k, cell in values.items()):
                continue
            row = dict(fixed)
            flags = []
            for key, cell in values.items():
                v = cell.value
                val = lookup.get(key, {}).get(str(v).strip(), v)
                try:
                    if cell.data_type == "e":
                        raise ValueError("公式错误")
                    text = clean(key, val, book.epoch)
                    if key in enums and text not in enums[key]:
                        raise ValueError("未知状态")
                    if key in url_fields and urls.get((number, url_fields[key])):
                        continue
                    row[key] = text
                except (ValueError, InvalidOperation, OverflowError):
                    flags.append(key)
            for key, col in url_fields.items():
                if (number, col) in urls:
                    row[key] = urls[number, col]
                if row.get(key) and not row[key].startswith(("http://", "https://")):
                    flags.append(key)
                    row.pop(key)
            if not row.get(SOURCE):
                if not prefix:
                    raise ValueError(f"原表第 {number} 行缺少稳定编号")
                row[SOURCE] = f"{prefix}{number:05d}"
            if row[SOURCE] in ids:
                raise ValueError(f"原表第 {number} 行重复编号，请核对同单多账号或多份合作")
            ids.add(row[SOURCE])
            row["原表位置"] = f"{name} 第 {number} 行"
            if row.get("发货情况") != "待发货":
                row.pop("原始收货资料", None)
            if flags or not row.get("处理方式"):
                row["处理方式"] = "待核实"
            if flags or row["处理方式"] == "待核实":
                issues.append([row[SOURCE], number, flags or ["处理方式"]])
            results.append(row)
    finally:
        book.close()
    if not results:
        raise ValueError("未识别业务行，请核对工作表和列号")
    dest.mkdir(parents=True, exist_ok=False)
    draft = dest / "标准记录.json"
    draft.write_text(json.dumps({MAIN: results}, ensure_ascii=False, indent=2), encoding="utf-8")
    (dest / "待核对.json").write_text(json.dumps(issues, ensure_ascii=False, indent=2), encoding="utf-8")
    export(draft, dest / "历史合作初稿.xlsx")
    print("识别", len(results), "行", dict(Counter(r["处理方式"] for r in results)), "待核对", len(issues))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    prepare(args.source, json.loads(args.mapping.read_text(encoding="utf-8-sig")), args.destination)
