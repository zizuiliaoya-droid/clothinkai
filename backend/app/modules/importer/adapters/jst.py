"""聚水潭原生商品资料：固定列白名单，不读取字体或红列。"""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.importer.outcome import BatchSeen

JST_COLUMNS = {
    "品牌": "brand_code",
    "图片": "external_image_url",
    "款式编码": "style_code",
    "商品编码": "sku_code",
    "商品简称": "goods_short_name",
    "颜色及规格": "color_size",
    "成本价": "cost_price",
    "基本售价": "base_price",
    "其它属性1": "other_attribute_1",
    "其它属性2": "other_attribute_2",
    "其它属性3": "other_attribute_3",
    "供应商名称": "supplier_name",
}
JST_TEXT_FIELDS = ("other_attribute_1", "other_attribute_2", "other_attribute_3", "supplier_name")

JST_EXPORT_HEADERS = (
    "品牌",
    "图片",
    "款式编码",
    "商品编码",
    "商品名称",
    "商品简称",
    "颜色及规格",
    "颜色",
    "规格",
    "成本价",
    "采购价",
    "基本售价",
    "市场|吊牌价",
    "国标码",
    "其它属性1",
    "其它属性2",
    "其它属性3",
    "分类",
    "虚拟分类",
    "商品标签",
    "供应商名称",
    "重量",
    "长",
    "宽",
    "高",
    "体积",
    "单位",
    "商品状态",
    "库存同步",
    "备注",
    "库容下限",
    "库容上限",
    "溢出数量",
    "标准装箱数量",
    "标准装箱体积",
    "主仓位",
    "其它价格1",
    "其它价格2",
    "其它价格3",
    "修改时间",
    "创建时间",
    "创建人",
)


def build_jst_template() -> bytes:
    """原生42列空模板；红列仅作阅读提示，解析仍只按固定名单。"""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "商品资料"
    ws.append(JST_EXPORT_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="000000" if cell.value in JST_COLUMNS else "FF0000")
    ws.freeze_panes = "A2"
    notes = wb.create_sheet("说明")
    notes.append(
        ["原生聚水潭带链接文件可直接上传，不必复制到模板。首个工作表只保留表头，没有示例商品。"]
    )
    notes.append(["固定读取12列：" + "、".join(JST_COLUMNS)])
    notes.append(["颜色及规格填写真实颜色;尺码。缺失可在导入结果补齐；非实物行可明确跳过。"])
    notes.append(
        ["有值覆盖、空值保留；商品简称空时旧名称保留，新建暂用款号。图片每款取首条有效链接。"]
    )
    notes.append(["红色30列不参与解析，删除字体颜色不会改变规则。旧手工模板继续兼容。"])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def is_jst_row(row: dict[str, Any]) -> bool:
    # 原导出独有列组合；下载的精简/manual 模板不走此分支。自定义映射不能重新启用红列。
    return set(JST_COLUMNS).issubset(row)


def parse_jst_row(row: dict[str, Any]) -> dict[str, Any]:
    from app.modules.importer.adapters.style_sku import _to_decimal
    from app.modules.importer.compare import is_placeholder

    parsed: dict[str, Any] = {"_jst": True}
    for col, target in JST_COLUMNS.items():
        value = row.get(col)
        parsed[target] = (
            None
            if is_placeholder(value)
            else (
                _to_decimal(value) if target in ("cost_price", "base_price") else str(value).strip()
            )
        )
    parsed["_jst_name"] = parsed.get("goods_short_name")
    parsed["style_name"] = parsed.get("goods_short_name") or parsed.get("style_code")
    # 保留空段：';L' 不能误认成颜色 L，更不能猜均码。
    color_size = str(parsed.get("color_size") or "").replace("；", ";")
    parts = color_size.split(";", 1)
    parsed["color"] = parts[0].strip() or None
    parsed["size"] = (parts[1].strip() or None) if len(parts) == 2 else None
    return parsed


async def seed_images(session: AsyncSession, batch_id: UUID, seen: BatchSeen) -> None:
    """失败重试/补录沿用本批已提交主图，不能让后补行盖掉代表图。"""
    from sqlalchemy import select

    from app.modules.importer.models import ImportJob
    from app.modules.product.images import normalize_external_image_url
    from app.modules.product.models import Sku

    rows = (
        await session.execute(
            select(ImportJob, Sku.style_id)
            .join(Sku, Sku.id == ImportJob.target_resource_id)
            .where(
                ImportJob.batch_id == batch_id,
                ImportJob.status.in_(["success", "filled", "skipped"]),
            )
            .order_by(ImportJob.row_number)
        )
    ).all()
    for job, style_id in rows:
        if not is_jst_row(job.raw_data):
            continue
        url = normalize_external_image_url(job.raw_data.get("图片"))
        if url:
            seen.committed.setdefault(
                ("style", style_id, "external_image_url"), (job.row_number, url)
            )
