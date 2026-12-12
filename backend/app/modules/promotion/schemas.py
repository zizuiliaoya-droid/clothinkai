"""U04 promotion 模块 Pydantic Schemas。

字段命名映射到 ORM；service 层 ``to_response`` 时按角色过滤敏感字段
（quote_amount / cost_snapshot / cpl）。

Schema 列表（13）：
- PromotionBase / PromotionCreate / PromotionUpdate
- PromotionPublishRequest / PromotionCancelRequest
- PromotionRecallStartRequest / PromotionRecallResultRequest
- PromotionReviewRequest
- PromotionUpdateLikeRequest
- PromotionResponse / PromotionPage
- PromotionDuplicateWarning
- PromotionListFilters
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.modules.blogger.account_schemas import AccountSnapshot, FulfillmentSummary
from app.modules.flow.schemas import CommentState, FollowUpState
from app.modules.promotion.enums import (
    CooperationMode,
    PublishStatus,
    RecallStatus,
    RejectReasonCategory,
    ReviewAction,
    SettlementStatus,
    ShipCourier,
)
from app.modules.promotion.freight_schemas import ReturnFreightPaymentBrief

_QuoteField = Annotated[
    Decimal,
    Field(ge=Decimal("0"), max_digits=10, decimal_places=2),
]

_FeeField = Annotated[
    Decimal,
    Field(ge=Decimal("0"), max_digits=10, decimal_places=2),
]


# ---------------------------------------------------------------------------
# 通用基类 / Create / Update
# ---------------------------------------------------------------------------


class PromotionBase(BaseModel):
    """共享字段（创建 + 编辑）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    style_id: UUID
    sku_id: UUID | None = None
    goods_main_id: UUID | None = None
    sales_platform_product_id: UUID | None = None
    """这次推广归属的商品（套装或单品）。

    不传就由服务端取该款式的主商品（非套装优先），保持与导入及旧客户端的兼容。
    款式既单卖又进套装时前端会要求显式选择 —— 那种情况系统猜不准。
    """
    blogger_id: UUID
    platform: str = Field(min_length=1, max_length=16)
    content_category: str | None = Field(default=None, max_length=8)
    cooperation_date: date | None = None
    """合作日期。

    主管/admin 直接补录采用传入日期，缺省今天；谈款定稿仍按建单当天。
    不修改创建/审批等审计时间，已有推广单的合作日期不可编辑。
    """

    scheduled_publish_date: date | None = None
    quote_amount: _QuoteField | None = None
    """创建时若为 None 则从 blogger.quote 快照；后续编辑可修改。

    置换模式下服务端强制为 0（PRD：置换无博主服务费），前端传什么都会被覆盖。
    """
    note_title: str | None = Field(default=None, max_length=255)
    remark: str | None = None
    # 人工源列扩展（颜色及规格/打单地址/发货单号/订单号/合作形式/负责PR/博主风格 等）
    # 注意：「合作方式」已提成 typed 字段 cooperation_mode，不再从这里走。
    # 寄回单号 / 点赞数 / 收藏数 / 评论数 已从「录入信息」删掉（7a-5，各有 typed 列），
    # JSONB 里的旧值原样留档，不迁移。
    source_extra: dict = Field(default_factory=dict)


# 收件三项（流程线 M1）。长度按列宽；电话的格式与规范化在 service 里走 receiver.normalize_receiver_phone
# （422 要报 INVALID_RECEIVER_PHONE，schema 的 ValueError 只会是通用 VALIDATION_ERROR）。
# 去空白后是空串 = 清空。
_ReceiverNameField = Annotated[str | None, Field(max_length=32)]
_ReceiverPhoneField = Annotated[str | None, Field(max_length=32)]
_ReceiverAddressField = Annotated[str | None, Field(max_length=255)]


class GoodsItemIn(BaseModel):
    """商品明细一行（颜色尺码），谈款与推广单共用（流程线 7.3）。

    ``sku_id`` 谈款草稿可空；推广单的入口（``POST /``、``PUT /{id}/items``、推送）要求每行都有，
    且 sku 属于该行款式、未删除。款式集合 = 归属商品的启用成员，都在 service 校验。
    """

    component_key: str = Field(default="", max_length=64)
    style_id: UUID
    sku_id: UUID | None = None


class PromotionCreate(PromotionBase):
    repeat_reason: str | None = Field(default=None, min_length=1, max_length=1000)
    """创建入参。"""

    cooperation_mode: CooperationMode
    """寄拍 / 送拍 / 置换。新建必填 —— 它决定成本怎么算、审核通过后走哪个出口，
    缺了它后面每一步都没法判断。历史数据允许为空，但新单不允许。"""

    return_shipping_fee: _FeeField | None = None
    """寄回运费。一般在召回时才录，建单时通常为空。"""

    receiver_name: _ReceiverNameField = None
    receiver_phone: _ReceiverPhoneField = None
    receiver_address: _ReceiverAddressField = None

    items: list[GoodsItemIn] | None = Field(default=None, max_length=10)
    """商品明细（颜色尺码）。不传 = 先不选、推送时补；传了就每行都要有 sku，款式集合 = 归属商品的启用成员
    （单品 1 行、套装每个成员 1 行），``promotion.sku_id`` 取主款式那一行。"""

    need_shipping: bool = False
    """需要仓库发货（流程线 S1，11-58）。默认不勾：直接新建是补录历史用，与导入一样 ``ship_status`` = NULL、
    不进待推送队列；勾了才写「待发货」。事后要发货走「纳入发货」。"""


class PromotionUpdate(BaseModel):
    """部分更新（PATCH 语义）。

    禁止修改：style_id / blogger_id / cooperation_date / 三个状态字段（走专门接口）。

    ``goods_main_id`` 可改：归属录错、或者套装是推广录完之后才建的，都要能修正。
    改动会即时反映到投产报表的推广费归属上。

    ``cooperation_mode`` 只能从空补一次，有值后 service 层拒绝修改（PRD：单据生成后
    不可修改合作模式）。放在这里是为了让历史数据能补齐，不是为了允许改。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    sku_id: UUID | None = None
    goods_main_id: UUID | None = None
    sales_platform_product_id: UUID | None = None
    cooperation_mode: CooperationMode | None = None
    return_shipping_fee: _FeeField | None = None
    return_shipping_payer: Literal["博主垫付", "到付"] | None = None
    platform: str | None = Field(default=None, min_length=1, max_length=16)
    content_category: str | None = Field(default=None, max_length=8)
    scheduled_publish_date: date | None = None
    quote_amount: _QuoteField | None = None
    note_title: str | None = Field(default=None, max_length=255)
    like_count: int | None = Field(default=None, ge=0)
    remark: str | None = None
    is_active: bool | None = None
    source_extra: dict[str, str | None] | None = None
    """按键合并（7a-5）：值为 null 或空串 = 删这个键；没出现的键不动。

    不再整包覆盖：整包会删掉表单上没有的键，也会让弹窗开着期间仓库回填的发货单号
    被旧快照冲掉。合并规则在 ``domain.merge_source_extra``。
    「打单地址」「发货单号」M1 起是 typed 列，带了就 422 ``SOURCE_EXTRA_KEY_RETIRED``。
    """
    receiver_name: _ReceiverNameField = None
    receiver_phone: _ReceiverPhoneField = None
    receiver_address: _ReceiverAddressField = None
    """收件三项：传了才改（``model_fields_set``），null 或去空白后是空串 = 清空。"""


class PromotionPaymentQrUploadInitRequest(BaseModel):
    """收款码上传初始化；bucket/purpose 由服务端强制指定。"""

    model_config = ConfigDict(strict=True, str_strip_whitespace=True)

    filename: str | None = Field(default=None, max_length=255)
    mime_type: str = Field(min_length=1, max_length=64)
    size_bytes: int = Field(ge=1, le=10 * 1024 * 1024)


class PromotionPaymentQrUploadInitResponse(BaseModel):
    attachment_id: UUID
    presigned_url: str
    expires_in_seconds: int = 900


class PromotionPaymentQrBindRequest(BaseModel):
    payment_qr_attachment_id: UUID


class PromotionWarehouseWaybillRequest(BaseModel):
    expected_conditions_changed_at: AwareDatetime | None = None
    """仓库回填 / 改快递信息（流程线 S5 / S6）。旧 body 只传 ``waybill`` 会 422（前后端同一个 PR 上线）。

    ``shipped_at`` 不传 = 现在；要带时区（不带的无法判断「不晚于现在」），晚于现在在 service 里 422。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    courier: ShipCourier
    waybill: str = Field(min_length=1, max_length=128)
    shipped_at: AwareDatetime | None = None


# ---------------------------------------------------------------------------
# 发货（流程线 3.3）
# ---------------------------------------------------------------------------


class PromotionShipPushRequest(BaseModel):
    """确认推送仓库（S3）。推送弹窗里补选的颜色尺码、补填的收件信息，与推送同一事务写入，写完再判 ★。

    都不传 = 只推送；``items`` 传了就整组替换（规则同 ``PUT /{id}/items``），收件三项传了才改（``model_fields_set``）。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    items: list[GoodsItemIn] | None = Field(default=None, max_length=10)
    receiver_name: _ReceiverNameField = None
    receiver_phone: _ReceiverPhoneField = None
    receiver_address: _ReceiverAddressField = None


class PromotionShipWithdrawRequest(BaseModel):
    """撤回推送（S4）：原因必填，1 ~ 500 字（7.1 文本长度），进 audit_log。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------------------
# 状态推进入参
# ---------------------------------------------------------------------------


def _check_publish_url(v: str) -> str:
    """发布链接必须是 http(s)；publish 与 resubmit 共用。"""
    if not (v.startswith("http://") or v.startswith("https://")):
        raise ValueError("publish_url 必须以 http:// 或 https:// 开头")
    return v


class PromotionPublishRequest(BaseModel):
    """publish 入参（BR-U04-20）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    publish_url: str | None = Field(default=None, min_length=1, max_length=512)
    actual_publish_date: date | None = None
    account_posts: list[PlatformPostIn] | None = Field(default=None, min_length=1, max_length=10)

    @model_validator(mode="after")
    def publication_input(self) -> PromotionPublishRequest:
        if self.account_posts is None and (
            self.publish_url is None or self.actual_publish_date is None
        ):
            raise ValueError("请填写发布链接和发布日期，或提交约定账号发布记录")
        if self.account_posts is not None and (
            self.publish_url is not None or self.actual_publish_date is not None
        ):
            raise ValueError("约定账号发布与旧版主账号发布不能混合提交")
        return self

    # 「不能晚于今天」刻意不在这里校验（7a-7 / plan D4）：schema 先于状态机执行，
    # 已发布的单再点发布会报日期错而不是状态错。放在 service 的
    # _assert_not_future_publish_date，状态机之后判，按 Asia/Shanghai 取今天。

    @field_validator("publish_url")
    @classmethod
    def _validate_url(cls, v: str | None) -> str | None:
        return _check_publish_url(v) if v is not None else None


class PromotionResubmitRequest(BaseModel):
    """驳回后重新提交入参（7a-4）。

    只允许 已驳回 → 待核查。重提说明必填（全空白 = 没填）；发布链接与实际发布日期
    可以一起改，不传就不动。日期「不晚于今天」同 publish，在 service 状态机之后判。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(min_length=1, max_length=2000)
    publish_url: str | None = Field(default=None, min_length=1, max_length=512)
    actual_publish_date: date | None = None

    @field_validator("publish_url")
    @classmethod
    def _validate_url(cls, v: str | None) -> str | None:
        return None if v is None else _check_publish_url(v)


class PromotionSettlementResubmitRequest(BaseModel):
    """结款重提入参（流程线 R7）：结款驳回 → 待付款。说明必填（全空白 = 没填），只进事件。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(min_length=1, max_length=2000)


class PromotionCancelRequest(BaseModel):
    """cancel 入参（BR-U04-20）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    cancel_reason: str = Field(min_length=1, max_length=2000)


class PromotionMarkAbnormalRequest(BaseModel):
    """mark_abnormal 入参。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    remark: str = Field(min_length=1, max_length=2000)


class PromotionRecallStartRequest(BaseModel):
    """start_recall 入参（BR-U04-21）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    recall_reason: str = Field(min_length=1, max_length=2000)


class PromotionRecallResultRequest(BaseModel):
    """recall_success / recall_failure 入参。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    remark: str | None = Field(default=None, max_length=2000)


class PromotionRecallSuccessRequest(PromotionRecallResultRequest):
    """C4：运费与承担方必填；是否需要收款码由锁内状态判断。"""

    return_shipping_fee: _FeeField
    return_shipping_payer: Literal["博主垫付", "到付"]


class PromotionReviewRequest(BaseModel):
    """审核入参（BR-U04-22 + EP05-S13）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    action: ReviewAction
    review_reason: str | None = Field(default=None, max_length=2000)
    """驳回说明，驳回时必填。审核通过时忽略：单据上保留的是最近一次驳回的说明（7a-4）。"""
    review_reason_category: RejectReasonCategory | None = None
    """驳回原因分类，驳回时必填（PRD 改动 5 三选一）。审核通过时忽略。"""

    @model_validator(mode="after")
    def _require_reason_on_reject(self) -> PromotionReviewRequest:
        if self.action == ReviewAction.REJECT:
            if not self.review_reason:
                raise ValueError("驳回时 review_reason 必填")
            if self.review_reason_category is None:
                raise ValueError("驳回时 review_reason_category 必填（三选一）")
        return self


class PromotionReturnWaybillRequest(BaseModel):
    """上传博主寄回衣服单号。

    寄拍模式审核通过后用这个接口补单号，补完才能流转到待财务付款。
    与仓库发货单号（``PromotionWarehouseWaybillRequest``）是两个方向：
    那个是寄给博主，这个是博主寄回来。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    return_waybill: str = Field(min_length=1, max_length=128)
    return_shipping_fee: _FeeField | None = None
    return_shipping_payer: Literal["博主垫付", "到付"] | None = None


class PromotionUpdateLikeRequest(BaseModel):
    """采集 Worker 调用：更新 like_count（U13 内部 API）。"""

    model_config = ConfigDict()

    like_count: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 复盘（PRD V1.4 改动 4）
# ---------------------------------------------------------------------------


class PromotionMetricsRequest(BaseModel):
    """发布满 7 天的数据录入。

    PRD 原文「发布满 7 天，PR 录入点赞/收藏/评论 + 截图」，三个指标都必填。
    截图走 multipart 端点单独传，不在这个 body 里。
    """

    model_config = ConfigDict()

    like_count: int = Field(ge=0)
    collect_count: int = Field(ge=0)
    comment_count: int = Field(ge=0)


class RetrospectiveWriteRequest(BaseModel):
    """主管写复盘文字（写完即完成）。

    PRD：自由描述（数据表现、博主配合度、是否二搭、下次合作建议），不拆结构化字段。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=5000)


class PromotionAmountLogResponse(BaseModel):
    """金额变更时间线的一条（PRD 第 10 节第 14 条）。

    读取受字段级权限门控（``field.promotion.quote_amount:read``），不是靠 scope ——
    运营持 ``promotion.*:read``，新建任何 ``promotion.xxx:read`` 都会被通配命中。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_name: str
    before_value: Decimal | None = None
    after_value: Decimal | None = None
    change_source: str
    """手动编辑 / 模式初始化 / 模式兜底 —— 回答「这个 0 是我改的还是系统压的」。"""

    changed_by: UUID | None = None
    changed_by_name: str | None = None
    created_at: datetime


class RetrospectivePublishLink(BaseModel):
    account_id: UUID | None = None
    platform: str
    account: str | None = None
    nickname: str | None = None
    is_primary: bool = False
    publish_url: str


class RetrospectiveResponse(BaseModel):
    """一条复盘记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    blogger_id: UUID
    promotion_id: UUID
    promotion_internal_code: str | None = None
    publish_links: list[RetrospectivePublishLink] = Field(default_factory=list)
    publish_links_source: Literal["snapshot", "current", "missing"] = "missing"
    style_code: str | None = None
    content: str
    created_by: UUID | None = None
    created_by_name: str | None = None
    confirmed_by: UUID | None = None
    confirmed_by_name: str | None = None
    confirmed_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# 响应 / 列表 / 重复警告
# ---------------------------------------------------------------------------


class PromotionDuplicateWarning(BaseModel):
    """同款 + 同博主存在 active 推广（EP05-S04 warning，非阻塞）。"""

    model_config = ConfigDict(from_attributes=True)

    promotion_id: UUID
    internal_code: str
    publish_status: str
    cooperation_date: date


class PromotionItemResponse(BaseModel):
    """推广单商品明细一行（流程线 7.3）。颜色尺码实时读 SKU，不做快照。"""

    component_key: str = Field(default="", max_length=64)
    style_id: UUID
    display_short_name: str
    """款式简称，没填（或全空白）回落款式名。"""
    goods_title: str
    """款式全称（悬停显示）。"""
    sku_id: UUID
    color: str
    size: str
    style_main_image_url: str | None = None
    """该行款式主图的签名 URL；没有图或签名失败为 null。"""


class GoodsMemberResponse(BaseModel):
    """明细应有的一个成员款式（口径同 ``PromotionItemRepository.members_of``）。

    推送 / 改颜色尺码弹窗按它给每个成员出一行；不带任何编码（规-1）。
    """

    component_key: str = Field(default="", max_length=64)
    allowed_sku_ids: list[UUID] = Field(default_factory=list, max_length=200)
    style_id: UUID
    display_short_name: str
    """款式简称，没填（或全空白）回落款式名。"""
    goods_title: str
    """款式全称（悬停显示）。"""
    style_main_image_url: str | None = None
    """该成员款式主图的签名 URL（推广列表主图列并排显示）；没有图或签名失败为 null。"""


ReviewOutcome = Literal["settlement_created", "settled_directly", "imported_settlement_paid"]
"""审核通过的去向（3.4 R2 / R3 / R2 ⑥）。"""


class PromotionSettlementExtraItem(BaseModel):
    item_type: str
    amount: Decimal | None = None
    """跟 ``settlement.total_amount`` 的字段规则（读不到为 None）。"""
    remark: str | None = None


class PromotionSettlementBlock(BaseModel):
    """推广详情的结款块（流程线 7.3）。金额与调整说明按 4.6：PR 可读不可写（11-17）；
    ``amount``（= 服务费）跟 ``promotion.quote_amount``，追加项金额跟 ``settlement.total_amount``。"""

    settlement_id: UUID
    status: str
    amount: Decimal | None = None
    extra_items: list[PromotionSettlementExtraItem] = Field(default_factory=list)
    total_amount: Decimal | None = None
    payment_amount: Decimal | None = None
    payment_adjust_note: str | None = None
    payment_date: date | None = None
    reject_reason: str | None = None
    """结款单最近一次驳回的原因（F5）；没驳回过为 None。"""


class PlatformPostIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    platform: str = Field(min_length=1, max_length=16)
    account_id: UUID | None = None
    publish_url: str | None = Field(default=None, max_length=512)
    actual_publish_date: date | None = None
    like_count: int | None = Field(default=None, ge=0, le=2147483647)

    @field_validator("publish_url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _check_publish_url(value) if value else None

    @field_validator("actual_publish_date")
    @classmethod
    def not_future(cls, value: date | None) -> date | None:
        from app.modules.promotion.urge_calculator import get_today

        if value is not None and value > get_today():
            raise ValueError("发布日期不能晚于今天")
        return value


class PlatformPostResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID | None = None
    account: str | None = None
    nickname: str | None = None
    is_primary: bool = False
    platform: str
    publish_url: str | None = None
    actual_publish_date: date | None = None
    like_count: int | None = None


class PromotionResponse(BaseModel):
    review_payable: Decimal | None = None
    can_adjust_conditions: bool = False
    can_confirm_conditions: bool = False
    repeat_reason: str | None = None
    approved_conditions: dict[str, Any] | None = None
    pending_conditions: dict[str, Any] | None = None
    conditions_changed_at: datetime | None = None
    account_snapshot: AccountSnapshot | None = None
    fulfillment: FulfillmentSummary | None = None
    stage: str | None = None

    """推广响应。

    敏感字段（quote_amount / cost_snapshot / cpl）按角色过滤
    （详见 ``service.PromotionService.to_response``）。
    衍生字段（urge_status / dual_platform / effective_like_count / is_hit / cpl）
    由 service 层实时计算填入。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    internal_code: str
    style_id: UUID
    sku_id: UUID | None = None
    goods_main_id: UUID | None = None
    sales_platform_product_id: UUID | None = None
    blogger_id: UUID
    blogger_nickname: str | None = None
    blogger_account: str | None = None
    blogger_platform: str | None = None
    pr_id: UUID | None = None
    line_id: UUID | None = None
    comment_state: CommentState | None = None
    follow_up: FollowUpState | None = None
    """主线号（流程线 6.2）：只由系统写，任何更新接口都不接受；前端靠它开时间线抽屉（PR-4）。"""

    # 快照字段
    style_code_snapshot: str
    style_short_name_snapshot: str
    """建单时的款式简称快照，原样返回、不回填（导出与历史核对在用）。界面的品名看
    ``display_short_name``。"""
    display_short_name: str | None = None
    """品名（7a-8）：归属商品的简称，没填（或全空白、没有归属商品）回落
    ``style_short_name_snapshot``。规则只有 ``display_name.py`` 一处。"""
    style_main_image_url: str | None = None
    # 商品归属实时取，不做快照 —— 归属可改，快照会过期
    goods_code: str | None = None
    """商品编码。接口保留（导出、对账要用），界面不再显示（业务方 10-06）。"""
    goods_is_suit: bool = False
    goods_title: str | None = None
    """归属商品全称。没有归属商品为 None。"""
    goods_short_name: str | None = None
    """归属商品简称，归一过（全空白 → None）。

    给「归属商品」列用：显示 简称，没填回落 ``goods_title``（商品全称）——与品名不同，
    品名回落的是建单快照。
    """
    quote_amount: Decimal | None = None  # 敏感
    cost_snapshot: Decimal | None = None  # 敏感

    # 合作模式与成本（PRD V1.4 模块二）
    cooperation_mode: str | None = None
    return_shipping_fee: Decimal | None = None  # 敏感
    return_shipping_payer: Literal["博主垫付", "到付"] | None = None
    recall_waybill_attachment_id: UUID | None = None
    recall_waybill_signed_url: str | None = None
    freight_payment: ReturnFreightPaymentBrief | None = None
    total_promo_cost: Decimal | None = None  # 敏感
    """站外推广成本 = 博主服务费 + 样品成本 + 寄回运费。数据库生成列，与 quote_amount
    同样受读权限门控 —— 它是三项金额之和，能看到它等于能推算出金额。"""

    return_waybill: str | None = None
    """博主寄回衣服单号。寄拍模式没有它就不能流转到待财务付款。"""

    # 业务字段
    platform: str
    content_category: str | None = None
    extra_platforms: list[str] = Field(default_factory=list)
    platform_posts: list[PlatformPostResponse] = Field(default_factory=list)
    cooperation_date: date
    scheduled_publish_date: date | None = None
    actual_publish_date: date | None = None
    publish_url: str | None = None
    cancel_reason: str | None = None
    recall_reason: str | None = None
    like_count: int | None = None
    note_title: str | None = None
    remark: str | None = None

    # 发布满 7 天的数据（PRD V1.4 改动 4）
    collect_count: int | None = None
    comment_count: int | None = None
    metrics_recorded_at: datetime | None = None
    metrics_signed_url: str | None = None
    """7 天数据截图的签名 URL，现签不落库。"""

    brand_comment_attachment_id: UUID | None = None
    brand_comment_signed_url: str | None = None
    """品牌词评论截图。PRD 改动 5：没有它 publish 会 422。

    attachment_id 也返回，这样前端不用靠 URL 是否为空来判断「传过没有」——
    签名失败（R2 抖动）时 URL 为空但截图其实在。
    """

    # 状态字段
    publish_status: str
    recall_status: str
    settlement_status: str
    completed_at: datetime | None = None
    retro_status: str = "未开始"
    """未开始 / 待复盘 / 待确认 / 已完成（PRD V1.4 改动 4，第 4 个并行状态机）。"""

    retro_confirmed_by: UUID | None = None
    retro_confirmed_at: datetime | None = None
    retro_content: str | None = None
    """当前生效的复盘文字 = 本单最新的那条。被打回重写时旧版留在子表里。"""

    # 审核
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    review_action: str | None = None
    # review_reason / review_reason_category = 最近一次驳回的说明与分类：只在驳回时写，
    # 重新提交、再审通过都不清（7a-4）
    review_reason: str | None = None
    review_reason_category: str | None = None
    resubmit_note: str | None = None
    """最近一次驳回后重新提交的说明（7a-4，只留最近一轮）。"""
    resubmitted_at: datetime | None = None
    review_outcome: ReviewOutcome | None = None
    """只在审核通过的响应里有（7.3）：``settlement_created`` 已生成结款单、``settled_directly`` 应付 0 直接结清、
    ``imported_settlement_paid`` 已有导入的已付款结款单（R2 ⑥），前端按它出成功提示。"""

    # 结款（流程线 PR-6）
    settled_at: datetime | None = None
    """记为已结款的时间（应付 0 审核通过，或上传结款聊天截图）；存量已结款不回填。"""
    metrics_available_from: date | None = None
    """7 天数据可以录的第一天（发布日 + 7）；没有发布日为 None。"""
    badges: list[str] = Field(default_factory=list)
    """行角标（3.8 / 7.3）：``stage_calculator.BADGES`` 里命中的，按那里的顺序。"""

    # 通用
    is_active: bool
    created_at: datetime
    updated_at: datetime

    # 衍生字段（service 实时填入；不持久化）
    urge_status: str | None = None
    dual_platform: bool = False
    effective_like_count: int | None = None
    is_hit: bool = False
    cpl: Decimal | None = None  # 敏感

    # 人工源列扩展（对齐 final.xlsx 站外推广源列）
    source_extra: dict = Field(default_factory=dict)

    # 收件三项（流程线 M1）：字段规则 promotion.receiver_*，读不到的（财务、运营）投影成 None
    receiver_name: str | None = None
    receiver_phone: str | None = None
    receiver_address: str | None = None

    # 发货（流程线 3.3）：NULL = 历史单（没进系统的发货流程）；推送人名字列表一页一次批量查
    ship_status: str | None = None
    ship_pushed_at: datetime | None = None
    ship_pushed_by_name: str | None = None
    ship_courier: str | None = None
    ship_waybill: str | None = None
    shipped_at: datetime | None = None

    # 商品明细（流程线 M1）：列表一页一次批量查；没有明细的旧单回落 source_extra['颜色及规格'] 原文
    items: list[PromotionItemResponse] = Field(default_factory=list)
    legacy_color_spec: str | None = None
    # 明细应有的成员款式：套装 = 启用成员按 sort_order；单品或没有归属 = [style_id]
    goods_members: list[GoodsMemberResponse] = Field(default_factory=list)

    # 结款附件（字段规则 promotion.payment_qr：PR / 主管 / 管理员 / 财务可见；运营、仓库为 null）
    payment_qr_attachment_id: UUID | None = None
    payment_qr_signed_url: str | None = None
    settlement_payment_proof_signed_url: str | None = None
    settlement_chat_signed_url: str | None = None
    """结款聊天截图（R9，流程线 7.3）：只在详情与各动作的返回里签，列表为 None；可见性同收款码。"""
    settlement: PromotionSettlementBlock | None = None
    """结款块（流程线 7.3）：只在详情与各动作的返回里有，列表为 None；还没有结款单、或矩阵「结款单」一行
    对当前用户是隐（运营）时为 None。"""
    existing_settlement_status: str | None = None
    """这张推广单已有结款单的状态（审核确认框按它写去向，R2 ⑥）：列表与详情都给，取自已批量查的结款引用；
    没有结款单、或矩阵「结款单」一行对当前用户是隐（运营）时为 None。"""

    # 重复警告（仅 create / detail 视图填入）
    duplicate_warnings: list[PromotionDuplicateWarning] = Field(default_factory=list)

    # 流程线矩阵（7.1）：列表行 = column + actions + edits，详情 / 各动作的返回 = column + actions + fields。
    # 形状由 flow.matrix.UiState.to_dict 定，键名常量见 flow/matrix.py
    ui: dict[str, Any] | None = None


class PromotionStageCounts(BaseModel):
    stages: dict[str, int]
    badges: dict[str, int]
    completed: int
    total: int


class PromotionPage(BaseModel):
    items: list[PromotionResponse]
    total: int
    page: int
    page_size: int
    ui: dict[str, Any] = Field(default_factory=lambda: {"actions": {}})
    """页级 ``ui.actions``：``amount_log`` 能读金额改动接口才有（同一判定，收尾 L3），前端「金额改动」页签与菜单只看它；
    ``create`` 持 ``promotion_create:write``、``import`` 能上传站外推广（``manual_promotion``）才有（流程线 PR-5）。"""


# ---------------------------------------------------------------------------
# 列表 filter
# ---------------------------------------------------------------------------


ShipStatusFilter = Literal["待发货", "待打单", "已发货", "none"]
"""推广列表「发货」筛选（7.3）：``none`` = 历史单（NULL）；``待发货`` 只回阶段「待推送仓库」那批（被取消的不算）。"""


PromotionSeason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]


PromotionBadge = Literal[
    "missing_qr", "metrics_due", "metrics_wait_settle", "retro_due", "freight_open"
]


class PromotionListFilters(BaseModel):
    only_unread_comments: bool = False
    needs_follow_up: bool = False
    """列表过滤入参（query string 解析后构造）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    goods_main_id: UUID | None = None
    seasons: list[PromotionSeason] | None = Field(default=None, max_length=20)
    unassigned_only: bool = False

    stage: str | None = None
    badge: PromotionBadge | None = None
    completed: bool | None = None
    receiver_name: str | None = Field(default=None, max_length=32)
    receiver_phone: str | None = Field(default=None, max_length=32)

    @field_validator("stage")
    @classmethod
    def _known_stage(cls, value: str | None) -> str | None:
        from app.modules.promotion.stage_calculator import PROMOTION_STAGES

        if value is not None and value not in PROMOTION_STAGES:
            raise ValueError("未知推广阶段")
        return value

    keyword: str | None = Field(default=None, max_length=64)
    publish_status: PublishStatus | None = None
    recall_status: RecallStatus | None = None
    settlement_status: SettlementStatus | None = None
    platform: str | None = Field(default=None, max_length=16)
    content_category: str | None = Field(default=None, max_length=8)
    blogger_id: UUID | None = None
    style_id: UUID | None = None
    pr_id: UUID | None = None
    cooperation_date_from: date | None = None
    cooperation_date_to: date | None = None
    scheduled_publish_date_from: date | None = None
    scheduled_publish_date_to: date | None = None
    is_active: bool | None = True
    only_dual_platform: bool = False
    is_hit: bool | None = None
    ship_status: ShipStatusFilter | None = None


# ---------------------------------------------------------------------------
# 仓库页 /api/warehouse（流程线 7.4）
# ---------------------------------------------------------------------------


WarehouseBucket = Literal["待打单", "已发货", "全部"]
"""仓库页分桶：``全部`` = 待打单 + 已发货（不含待发货与历史单）。"""


class WarehouseShipmentItem(BaseModel):
    """仓库行的一个商品明细：只给对单要用的品名与颜色尺码（编码只进导出）。"""

    display_short_name: str
    color: str
    size: str


class WarehouseShipmentRow(BaseModel):
    cooperation_mode: str | None = None
    conditions_changed_at: datetime | None = None
    conditions_pending: bool = False
    """仓库行投影（7.4）：仓库从任何接口都拿不到整张推广单。

    没有博主、平台、发布链接、金额、收款码、``source_extra``（矩阵里对仓库都是「隐」）；
    收件三项也过字段规则。列表与回填（``PATCH /{id}/warehouse-waybill``）都只回它。
    """

    id: UUID
    internal_code: str
    style_code: str
    display_short_name: str
    goods_title: str | None = None
    items: list[WarehouseShipmentItem]
    legacy_color_spec: str | None = None
    """没有明细的旧单：「录入信息」里的颜色及规格原文。"""
    receiver_name: str | None = None
    receiver_phone: str | None = None
    receiver_address: str | None = None
    receiver_updated_after_push: bool = False
    items_updated_after_push: bool = False
    """推送后改过地址 / 明细。从事件推出，事件表随 M2（PR-4）上线，这之前恒为 false。"""
    ship_status: str
    ship_pushed_at: datetime | None = None
    ship_pushed_by_name: str | None = None
    ship_courier: str | None = None
    ship_waybill: str | None = None
    shipped_at: datetime | None = None
    ui: dict[str, Any]
    """``{"actions": {"ship_fill": …}}``：仓库行只有回填一个动作（``MATRICES["warehouse"]``）。"""


class WarehouseShipmentPage(BaseModel):
    items: list[WarehouseShipmentRow]
    total: int
    page: int
    page_size: int
    couriers: list[str]
    """快递公司枚举（``ShipCourier``），前端不再写一份常量。"""
    ui: dict[str, Any]
    """页级动作：持 ``promotion_ship:export`` 才有 ``actions.export``（不进矩阵）。"""


__all__ = [
    "PromotionAmountLogResponse",
    "PromotionBase",
    "PromotionCancelRequest",
    "PromotionCreate",
    "PromotionDuplicateWarning",
    "PromotionListFilters",
    "PromotionMarkAbnormalRequest",
    "PromotionMetricsRequest",
    "PromotionPage",
    "PromotionPaymentQrBindRequest",
    "PromotionPaymentQrUploadInitRequest",
    "PromotionPaymentQrUploadInitResponse",
    "PromotionPublishRequest",
    "PromotionRecallResultRequest",
    "PromotionRecallStartRequest",
    "PromotionResponse",
    "PromotionResubmitRequest",
    "PromotionReviewRequest",
    "PromotionSettlementBlock",
    "PromotionSettlementExtraItem",
    "PromotionSettlementResubmitRequest",
    "PromotionShipPushRequest",
    "PromotionShipWithdrawRequest",
    "PromotionUpdate",
    "PromotionUpdateLikeRequest",
    "PromotionWarehouseWaybillRequest",
    "RetrospectiveResponse",
    "RetrospectiveWriteRequest",
    "WarehouseBucket",
    "WarehouseShipmentItem",
    "WarehouseShipmentPage",
    "WarehouseShipmentRow",
]
