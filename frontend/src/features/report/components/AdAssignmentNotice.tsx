import { PermissionGate } from "@/components/PermissionGate/PermissionGate";
import { Alert } from "antd";
import { Link } from "react-router-dom";
import { formatMoney } from "@/utils/money";

export function AdAssignmentNotice({ count, spend }: { count?: number; spend?: string }) {
  if (!count) return null;
  return <Alert type="warning" showIcon style={{ marginBottom: 12 }}
    message={`本期间全店有 ${count} 条广告未归属商品，花费 ${formatMoney(spend)} 未计入单品投产`}
    description={<span>请核对主体类型、商品ID与有效绑定；不要重复导入。<PermissionGate requireAnyRole={["admin", "platform_admin", "operations"]}><Link to="/platform-links">检查商品链接归属</Link></PermissionGate></span>} />;
}
