"""租户专用导出偏好及最近一版发货清单。"""

from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantScopedModel
from app.modules.promotion.models import Promotion as _Promotion  # noqa: F401


class JstWarehouseSettings(TenantScopedModel):
    __tablename__ = "jst_warehouse_settings"
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_jst_warehouse_settings_tenant"),)


class JstShipmentExport(TenantScopedModel):
    __tablename__ = "jst_shipment_export"
    promotion_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("promotion.id", ondelete="CASCADE"), nullable=False
    )
    online_order_id: Mapped[str] = mapped_column(String(50), nullable=False)
    shop_name: Mapped[str] = mapped_column(String(100), nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    order_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "promotion_id", name="uq_jst_shipment_export_promotion"),
        UniqueConstraint("tenant_id", "online_order_id", name="uq_jst_shipment_export_online"),
    )
