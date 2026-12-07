import { Space, Tag, Typography } from "antd";
import { formatMoney } from "@/utils/money";

export interface CostParts {
  promo_service_fee?: string;
  promo_sample_cost?: string;
  promo_return_shipping?: string;
  promo_missing_cost_count?: number;
}

export function PromotionCostParts({ parts }: { parts: CostParts }) {
  return <Space direction="vertical" size={0}>
    <Typography.Text type="secondary">服务费 {formatMoney(parts.promo_service_fee ?? "0")}</Typography.Text>
    <Typography.Text type="secondary">衣服成本 {formatMoney(parts.promo_sample_cost ?? "0")}</Typography.Text>
    <Typography.Text type="secondary">寄回运费 {formatMoney(parts.promo_return_shipping ?? "0")}</Typography.Text>
    {!!parts.promo_missing_cost_count && <Tag color="orange">{parts.promo_missing_cost_count} 单衣服成本待补，合计未完整</Tag>}
  </Space>;
}
