"""通用合作模板。仅解析数据，不访问外部链接或提取客户图片。"""

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook

MAX_BYTES = 12 * 1024 * 1024
MAX_ROWS = 12000
HEADER = {
    "来源记录编号": "source_id",
    "处理方式": "action",
    "对接 PR": "pr",
    "主平台": "platform",
    "博主平台账号": "account",
    "博主昵称": "nickname",
    "主账号主页": "homepage",
    "合作商品款号或套装编码": "goods",
    "旧表款名": "product_name",
    "原始规格备注": "spec",
    "合作模式": "mode",
    "合作日期": "date",
    "约定发布日期": "due",
    "主账号发文情况": "publication",
    "主账号实际发布日期": "published",
    "主账号发文链接": "url",
    "约定服务费（元）": "quote",
    "历史实付服务费（元）": "paid",
    "历史付款日期": "paid_date",
    "付款情况": "payment",
    "实付寄回运费（元）": "freight",
    "工作微信账号": "wechat",
    "发货情况": "shipping",
    "原始收货资料": "receiver",
    "实际发货日期": "ship_date",
    "发出快递单号": "waybill",
    "寄回情况": "returned",
    "寄回快递单号": "return_waybill",
    "已手录推广单号": "existing",
    "旧表原始状态": "old_status",
    "原表位置": "location",
    "备注": "note",
}
ACCOUNT_HEADER = {
    "来源记录编号": "source_id",
    "合作平台": "platform",
    "博主平台账号": "account",
    "博主昵称": "nickname",
    "发文情况": "publication",
    "实际发布日期": "published",
    "发文链接": "url",
    "备注": "note",
}


@dataclass
class HistoryRow:
    number: int
    data: dict[str, str]
    accounts: list[dict[str, str]]
    issue: str = ""

    def fingerprint(self) -> str:
        payload = json.dumps([self.data, self.accounts], ensure_ascii=False, sort_keys=True)
        return sha256(payload.encode()).hexdigest()


def _string(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    return "" if value is None else str(value).strip()


def _read(sheet: Any, headers: dict[str, str]) -> list[tuple[int, dict[str, str]]]:
    columns: dict[int, str] = {}
    result = []
    # artifact-tool 和其他生成器可能不写 dimension。忽略已缓存的错误/过大维度。
    sheet.reset_dimensions()
    for index, cells in enumerate(sheet.iter_rows(max_col=64), 1):
        if index > MAX_ROWS + 15:
            raise ValueError("单张工作表超过 12000 行，请分成多个批次")
        values = [_string(cell.value) for cell in cells]
        if not any(values):
            continue
        if not columns:
            if "来源记录编号" not in values:
                if index > 15:
                    raise ValueError(f"{sheet.title} 找不到标准模板表头")
                continue
            if any(values.count(k) > 1 for k in headers):
                raise ValueError(f"{sheet.title} 存在重复表头")
            columns = {i: headers[v] for i, v in enumerate(values) if v in headers}
            if set(headers.values()) - set(columns.values()):
                raise ValueError(f"{sheet.title} 的表头与标准模板不一致，请保持列名")
            continue
        if any(getattr(cells[i], "data_type", "") in {"f", "e"} for i in columns):
            raise ValueError(f"{sheet.title} 第 {index} 行有公式或错误值，请先粘贴为值")
        data = {key: values[i] for i, key in columns.items() if values[i]}
        if data:
            result.append((index, data))
    if not columns:
        raise ValueError(f"{sheet.title} 找不到标准模板表头")
    return result


def parse_history(raw: bytes) -> list[HistoryRow]:
    if len(raw) > MAX_BYTES:
        raise ValueError("标准文件最大 12 MB，请移除图片并分批整理")
    try:
        with ZipFile(BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > 80 * 1024 * 1024:
                raise ValueError("工作簿解压后过大，请使用空白模板，仅粘贴值")
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, KeyError, OSError) as exc:
        raise ValueError("请选择标准 XLSX 工作簿") from exc
    try:
        if "合作清单" not in book.sheetnames:
            raise ValueError("缺少工作表“合作清单”，请按标准模板整理")
        main = _read(book["合作清单"], HEADER)
        extras = (
            _read(book["其他约定账号"], ACCOUNT_HEADER) if "其他约定账号" in book.sheetnames else []
        )
    finally:
        book.close()
    if not main:
        raise ValueError("工作簿没有合作记录")
    ids = Counter(row.get("source_id", "") for _, row in main)
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for number, extra in extras:
        key = extra.get("source_id", "")
        if not key or key not in ids:
            raise ValueError(f"其他约定账号第 {number} 行找不到对应的来源记录编号")
        groups[key].append(extra)
    results = []
    for number, data in main:
        key = data.get("source_id", "")
        issue = ""
        if not key or len(key) > 128:
            issue = "来源记录编号必填，最多128字"
        elif ids[key] > 1:
            issue = "合作清单内来源记录编号重复"
        elif len(groups[key]) > 9:
            issue = "每份合作最多约定10个账号"
        results.append(HistoryRow(number, data, groups[key], issue))
    return results


def money(value: str | None) -> Decimal | None:
    if not value:
        return None
    try:
        n = Decimal(value)
        if (
            not n.is_finite()
            or n < 0
            or n > Decimal("99999999.99")
            or n != n.quantize(Decimal(".01"))
        ):
            raise ValueError
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("金额须为不小于零且不超过两位小数的金额") from exc
    return n


def day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("日期须使用 Excel 日期或 YYYY-MM-DD") from exc
