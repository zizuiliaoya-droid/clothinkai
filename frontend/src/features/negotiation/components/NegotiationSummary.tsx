import {useQuery} from "@tanstack/react-query";
import {getNegotiation} from "../api";
// 审核弹窗顶部的谈款摘要：博主、商品（简称 + 每个成员的颜色尺码）、模式、平台、约定发布、服务费、对接 PR。不显示编码（规-1）。
import {CooperationConditions} from "./CooperationConditions";
import { CooperationAccountLinks } from "@/features/blogger/CooperationAccountLinks";
import { BloggerHoverCard } from "@/components/BloggerHoverCard/BloggerHoverCard";
import { Descriptions, Tag, Typography } from "antd";
import { negotiationItemLines } from "../negotiationList";
import type { Negotiation } from "../types";

type Props = { row: Negotiation };

export function NegotiationSummary({ row: initialRow }: Props) {
  const {data} = useQuery({queryKey: ["negotiation", initialRow.id], queryFn: () => getNegotiation(initialRow.id)});
  const row = data ?? initialRow;
  const lines = negotiationItemLines(row);
  return (
    <>
    <CooperationConditions kind="negotiation" row={row} />
    <Descriptions size="small" column={1} bordered style={{ marginTop: 16 }}>
      <Descriptions.Item label="博主">{row.blogger_nickname ?? "—"} <BloggerHoverCard bloggerId={row.blogger_id} bloggerName={row.blogger_nickname} accountSnapshot={row.account_snapshot} hideHistoryMetrics>博主资料</BloggerHoverCard></Descriptions.Item>
      <Descriptions.Item label="合作份数">1 份（本单独立发文、结款；套装和双平台不加份数）</Descriptions.Item>
      <Descriptions.Item label="商品">
        <span title={row.goods_title ?? undefined}>{row.style_id ? (row.cooperation_label ?? row.display_short_name ?? row.style_name ?? "—") : row.selection_pending ? "博主未选款（审批后补选）" : "待补款"}</span>
        {row.goods_is_suit && (
          <Tag color="purple" style={{ marginInlineStart: 8 }}>
            套装
          </Tag>
        )}
        {lines.map((line, i) => (
          <div key={i}>{line}</div>
        ))}
        {(!row.items?.length || row.items.some((item) => !item.sku_id)) && (
          <Typography.Text type="secondary">本单颜色尺码未选</Typography.Text>
        )}
      </Descriptions.Item>
      <Descriptions.Item label="合作账号主页"><CooperationAccountLinks bloggerId={row.blogger_id} accounts={row.account_snapshot?.accounts} primaryId={row.account_snapshot?.primary_account_id} /></Descriptions.Item>
      <Descriptions.Item label="合作模式">{row.cooperation_mode}</Descriptions.Item>
      <Descriptions.Item label="平台">{row.platform}</Descriptions.Item>
      <Descriptions.Item label="约定发布">{row.scheduled_publish_date ?? "—"}</Descriptions.Item>
      {row.quote_amount != null && (
        <Descriptions.Item label="服务费">¥{Number(row.quote_amount).toFixed(2)}</Descriptions.Item>
      )}
      <Descriptions.Item label="对接PR">{row.pr_name ?? "—"}</Descriptions.Item>
      {row.remark?.trim() && <Descriptions.Item label="备注"><span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{row.remark}</span></Descriptions.Item>}
    </Descriptions>
    </>
  );
}
