"""U02 product 模块 Pydantic Schemas。

按 functional-design/business-rules.md §2 / §6 + nfr-design/logical-components.md §1.1。

字段命名约定：
- 请求 schema 字段尽量映射到 ORM 同名字段
- 响应 schema 由 service 层调 ``to_response`` 时按角色过滤敏感字段（``cost_price`` / ``purchase_price``）

字段写权限（与角色硬编码绑定，详见 ``legacy_field_permissions.py``）：
- ``cost_price`` / ``purchase_price``：仅 admin / 跟单 / 财务 可写
- 其他字段：默认按 ``product:write`` 权限统一控制
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.product.enums import (
    Category,
    DesignStatus,
    Gender,
    Season,
    SourcingType,
)

# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------


_PriceField = Annotated[
    Decimal,
    Field(ge=Decimal("0"), max_digits=10, decimal_places=2),
]

# 枚举字段：模型整体 strict=True，但 JSON 客户端传的是枚举「值」字符串
# （如 "连衣裙"），strict 模式不会自动转成枚举实例，故对枚举字段单独放开 strict。
_CategoryField = Annotated[Category, Field(strict=False)]
_SeasonField = Annotated[Season, Field(strict=False)]
_GenderField = Annotated[Gender, Field(strict=False)]
_DesignStatusField = Annotated[DesignStatus, Field(strict=False)]
_SourcingTypeField = Annotated[SourcingType, Field(strict=False)]


def _strip_or_none(v: str | None) -> str | None:
    if v is None:
        return None
    s = v.strip()
    return s or None


# ---------------------------------------------------------------------------
# Style
# ---------------------------------------------------------------------------


class StyleBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    style_name: str = Field(min_length=1, max_length=255)
    # 8a 起简称、季节、品牌归商品层，类目下线：款式表单不再接收这四项
    # （旧客户端传了被忽略——模型没有 extra="forbid"），列与存量值保留、响应照常返回。
    qianniu_product_id: str | None = Field(default=None, max_length=64)
    gender: _GenderField | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    tag_color: list[str] = Field(default_factory=list, max_length=20)
    main_image_key: str | None = Field(default=None, max_length=512)
    remark: str | None = None
    owner_id: UUID | None = None
    design_status: _DesignStatusField = DesignStatus.BULK


def _normalize_platform_id(v: str | None) -> str | None:
    """规范化平台商品ID（千牛ID）。

    从 Excel 复制粘贴时常带上文本标记前导单引号（如 ``'1074568657697``），
    肉眼看不出来，却会让它匹配不上千牛日报里的 ID —— 表现为投产报表读不到数据、
    按千牛ID 分组也分不到一起。这里统一剥掉前导 ``'`` 与两端空白，空串归一为 None。
    """
    if v is None:
        return None
    cleaned = v.strip().lstrip("'").strip()
    return cleaned or None


def _normalize_tag_items(v: list[str] | None) -> list[str] | None:
    """规范化 tags / tag_color 列表项：去空白、拒空串与超长项、按序去重。

    颜色明细（``tag_color``）会进入列表展示与套装汇总，重复项只会让展示变脏，
    这里顺手去重并保持录入顺序。
    """
    if v is None:
        return None
    if any(len(t) > 32 or not t.strip() for t in v):
        raise ValueError("每个 tag 长度需 1-32")
    seen: set[str] = set()
    out: list[str] = []
    for raw in v:
        item = raw.strip()
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class StyleCreate(StyleBase):
    style_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")

    @field_validator("tags", "tag_color")
    @classmethod
    def _validate_tag_items(cls, v: list[str]) -> list[str]:
        normalized = _normalize_tag_items(v)
        return normalized if normalized is not None else []

    @field_validator("qianniu_product_id")
    @classmethod
    def _clean_qianniu_id(cls, v: str | None) -> str | None:
        return _normalize_platform_id(v)


class StyleUpdate(BaseModel):
    """部分更新；style_code 建档后不可改，传了不同的值会被拒（422 STYLE_CODE_IMMUTABLE）。

    简称、品牌、类目、季节不再接收（同 ``StyleBase``，旧客户端传了被忽略）。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    style_code: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$"
    )
    style_name: str | None = Field(default=None, min_length=1, max_length=255)
    qianniu_product_id: str | None = Field(default=None, max_length=64)
    gender: _GenderField | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    tag_color: list[str] | None = Field(default=None, max_length=20)
    main_image_key: str | None = Field(default=None, max_length=512)
    remark: str | None = None
    owner_id: UUID | None = None
    design_status: _DesignStatusField | None = None
    is_active: bool | None = None

    @field_validator("tags", "tag_color")
    @classmethod
    def _validate_tag_items(cls, v: list[str] | None) -> list[str] | None:
        return _normalize_tag_items(v)

    @field_validator("qianniu_product_id")
    @classmethod
    def _clean_qianniu_id(cls, v: str | None) -> str | None:
        return _normalize_platform_id(v)


class StyleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    style_code: str
    style_name: str
    short_name: str | None = None
    qianniu_product_id: str | None = None
    """千牛商品ID —— 属于平台链接层，只在运维视图维护，业务页面不展示。"""
    goods_code: str | None = None
    goods_title: str | None = None
    goods_short_name: str | None = None
    goods_is_suit: bool = False
    """所属商品（派生，非存储字段）：主商品为非套装优先、货号次之。"""
    suite_name: str | None = None
    """所属套装的显示名（派生，非存储字段；有简称用简称）；不在任何套装里则为 None。

    款式可以既单卖又进套装，那时 ``goods_code`` 是单品、``suite_name`` 另外给出。
    """
    brand_id: UUID | None = None
    category: str | None = None
    """类目已下线（8a）：只读返回存量值，新建的款式为 None。"""
    season: str | None = None
    gender: str | None = None
    tags: list[str] = Field(default_factory=list)
    tag_color: list[str] = Field(default_factory=list)
    main_image_key: str | None = None
    main_image_url: str | None = None
    """已上传主图的签名 URL（保留给旧调用方）；展示请用 ``image_url``。"""
    external_image_url: str | None = None
    """聚水潭「图片」列导入的外部链接：只存不取，只经导入与冲突裁决写入（8a-4）。"""
    image_fallback_url: str | None = None
    image_url: str | None = None
    """款式图（8a-2，``resolve_style_image``）：已上传主图签名 URL > 外部链接 > None。"""
    image_source: Literal["upload", "external"] | None = None
    remark: str | None = None
    owner_id: UUID | None = None
    design_status: str
    is_active: bool
    is_deleted: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# 款式主图批量上传（8a-2，设计 §7.3 第 8 步）
# ---------------------------------------------------------------------------


class StyleImageBatchItem(BaseModel):
    filename: str
    stem: str
    status: Literal["created", "replaced", "unmatched", "rejected", "failed"]
    style_id: UUID | None = None
    style_code: str | None = None
    reason: str | None = None


class StyleImageBatchSummary(BaseModel):
    created: int = 0
    replaced: int = 0
    unmatched: int = 0
    rejected: int = 0
    failed: int = 0


class StyleImageBatchResponse(BaseModel):
    results: list[StyleImageBatchItem]
    summary: StyleImageBatchSummary


# ---------------------------------------------------------------------------
# Sku
# ---------------------------------------------------------------------------


class SkuBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    color: str = Field(min_length=1, max_length=64)
    size: str = Field(min_length=1, max_length=32)
    cost_price: _PriceField | None = None
    purchase_price: _PriceField | None = None
    base_price: _PriceField | None = None
    tag_price: _PriceField | None = None
    """市场吊牌价。成本表导入模板本来就带这一列，手动维护也走同一个字段。"""
    sourcing_type: _SourcingTypeField = SourcingType.SELF_PRODUCED


class SkuCreate(SkuBase):
    style_id: UUID
    sku_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class SkuUpdate(BaseModel):
    """部分更新。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    sku_code: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$"
    )
    color: str | None = Field(default=None, min_length=1, max_length=64)
    size: str | None = Field(default=None, min_length=1, max_length=32)
    cost_price: _PriceField | None = None
    purchase_price: _PriceField | None = None
    base_price: _PriceField | None = None
    tag_price: _PriceField | None = None
    sourcing_type: _SourcingTypeField | None = None
    is_active: bool | None = None


class SkuResponse(BaseModel):
    other_attribute_1: str | None = None
    other_attribute_2: str | None = None
    other_attribute_3: str | None = None
    supplier_name: str | None = None

    """SKU 响应。

    敏感字段（``cost_price`` / ``purchase_price``）按角色硬编码过滤
    （详见 ``service.SkuService.to_response``）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    style_id: UUID
    sku_code: str
    color: str
    size: str
    # 价格字段：service 层按 PRICE_VISIBLE_ROLES 过滤后传入
    cost_price: Decimal | None = None
    purchase_price: Decimal | None = None
    base_price: Decimal | None = None
    tag_price: Decimal | None = None
    sourcing_type: str
    is_active: bool
    is_deleted: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Match（款号 ↔ 商品简称双向关联）
# ---------------------------------------------------------------------------


class MatchCandidate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    style_code: str
    style_name: str
    short_name: str | None = None
    display_short_name: str
    """业务显示用：``short_name`` 优先，否则回退 ``style_name``。"""


class MatchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    matched: bool
    """是否匹配到至少一个候选。业务未匹配 -> False；不代表系统错误。"""
    candidates: list[MatchCandidate] = Field(default_factory=list)
    total: int = 0


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


class StylePage(BaseModel):
    items: list[StyleResponse]
    total: int
    page: int
    page_size: int


__all__ = [
    "MatchCandidate",
    "MatchResponse",
    "SkuCreate",
    "SkuResponse",
    "SkuUpdate",
    "StyleCreate",
    "StyleImageBatchItem",
    "StyleImageBatchResponse",
    "StyleImageBatchSummary",
    "StylePage",
    "StyleResponse",
    "StyleUpdate",
]


# ---------------------------------------------------------------------------
# 商品成本表（SKU 级，join Style + Brand）— 对齐 final.xlsx 13 列
# ---------------------------------------------------------------------------


class CostTableRow(BaseModel):
    other_attribute_1: str | None = None
    other_attribute_2: str | None = None
    other_attribute_3: str | None = None
    supplier_name: str | None = None

    """商品成本表行。列严格对齐 final.xlsx「商品成本表」Sheet。"""

    model_config = ConfigDict(from_attributes=True)

    sku_id: UUID
    style_id: UUID
    image_key: str | None = None
    """款式主图的 R2 key（保留给旧调用方）；展示请用 ``image_url``（修 S8）。"""
    image_fallback_url: str | None = None
    image_url: str | None = None
    """款式图（8a-2）：已上传主图签名 URL > 外部链接 > None。"""
    image_source: Literal["upload", "external"] | None = None
    style_code: str
    sku_code: str
    style_name: str
    short_name: str | None = None
    color_size: str
    color: str
    size: str
    base_price: Decimal | None = None
    cost_price: Decimal | None = None
    purchase_price: Decimal | None = None
    tag_price: Decimal | None = None
    brand_name: str | None = None
    sourcing_type: str
    """采购方式。前端编辑时要据此决定成本价/采购价哪个必填（BR-U02-13）。"""
    is_active: bool


class CostTablePage(BaseModel):
    model_config = ConfigDict()

    items: list[CostTableRow]
    total: int
    page: int
    page_size: int
