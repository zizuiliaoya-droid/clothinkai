"""仓库聚水潭文件往返与批量推送的专用入参。"""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.modules.promotion.enums import ShipCourier


class JstSettings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    shop_name: str = Field(min_length=1, max_length=100)
    buyer_prefix: str = Field(min_length=1, max_length=32)
    price_mode: Literal["sample_zero", "sku_base_price"]
    payment_state: Literal["unpaid", "paid"]


class JstExportRequest(JstSettings):
    promotion_ids: list[UUID] = Field(min_length=1, max_length=200)
    paid_at: AwareDatetime | None = None
    replace_changed: bool = False
    save_settings: bool = True

    @model_validator(mode="after")
    def validate_payment(self) -> Self:
        if self.payment_state == "paid" and self.paid_at is None:
            raise ValueError("选择已付款时请填写实际付款时间")
        if self.payment_state == "unpaid" and self.paid_at is not None:
            raise ValueError("待付款订单不要填写付款时间")
        return self


class ShipmentBatchRequest(BaseModel):
    promotion_ids: list[UUID] = Field(min_length=1, max_length=200)
    preview: bool = False


class ShipmentBatchResult(BaseModel):
    id: str
    internal_code: str | None = None
    status: Literal["ready", "success", "skipped", "failed"]
    message: str


class ShipmentBatchResponse(BaseModel):
    items: list[ShipmentBatchResult]


class JstImportOptions(BaseModel):
    courier: ShipCourier | None = None
    confirm_shipped: bool = False


class JstImportRow(BaseModel):
    """只投影回传匹配和物流所需字段，不把地址或金额写入结果。"""

    excel_row: int
    online_order_id: str
    shop_name: str
    sku_code: str
    quantity: int
    waybill: str
    courier: str | None = None
    shipped_at: datetime | None = None
    error: str | None = None
