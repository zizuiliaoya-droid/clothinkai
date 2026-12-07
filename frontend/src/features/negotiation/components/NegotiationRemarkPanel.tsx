import { useQuery } from "@tanstack/react-query";
import { Spin, Typography } from "antd";
import { getNegotiation } from "../api";

/** 只读查看已保存的谈款备注；单独读取详情，避免打开后继续显示失效的列表内容。 */
export function NegotiationRemarkPanel({ negotiationId }: { negotiationId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["negotiation", negotiationId],
    queryFn: () => getNegotiation(negotiationId),
    retry: false,
  });

  return (
    <section aria-label="谈款备注">
      <Typography.Title level={5} style={{ marginTop: 0 }}>谈款备注</Typography.Title>
      {isLoading ? <Spin size="small" /> : error || !data ? (
        <Typography.Text type="secondary">备注加载失败，请关闭后重试</Typography.Text>
      ) : (
        <Typography.Paragraph style={{ marginBottom: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {data.remark?.trim() ? data.remark : "未填写备注"}
        </Typography.Paragraph>
      )}
    </section>
  );
}
