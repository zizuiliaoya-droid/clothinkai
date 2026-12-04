import { CooperationAccountLinks } from "@/features/blogger/CooperationAccountLinks";
import type { AccountSnapshot } from "@/features/blogger/accounts";
import { safeHomepageUrl } from "@/features/blogger/display";
import { formatMoney } from "@/utils/money";
import { useState } from "react";
import {
  Button,
  Divider,
  Drawer,
  Space,
  Spin,
  Table,
  Tag,
  Timeline,
  Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { bloggerCooperationHistory } from "@/features/negotiation/api";
import type { BloggerCooperationItem } from "@/features/negotiation/types";
import { bloggerRetrospectives } from "@/features/promotion/api";
import { DisplayNameCell } from "@/components/DisplayNameCell/DisplayNameCell";
import { NegotiationRejections } from "./NegotiationRejections";
import type { Blogger } from "@/features/blogger/types";
import { BloggerLegacyMetrics } from "@/features/blogger/BloggerLegacyMetrics";
import { BloggerAudience } from "./BloggerAudience";
import { BloggerWorks } from "./BloggerWorks";

const modeColor: Record<string, string> = {
  寄拍: "blue",
  送拍: "green",
  置换: "purple",
};

const publishColor: Record<string, string> = {
  未发布: "default",
  已发布: "green",
  已取消: "orange",
  异常: "red",
};

/**
 * 博主资料抽屉：展示最近几次合作过的款式（PRD V1.4 改动 3）。
 *
 * PRD 原文有「当时 ROI」，业务方 10-02 确认卡片上不算 ROI，只看单篇点赞成本
 * （总推广成本 ÷ 7 天点赞数，录完 7 天数据之后才有值，口径在后端 calculate_cpl）。
 *
 * 数据取自推广单而不是谈款单：草稿和被驳回的谈款没真推出去，不算历史合作。
 *
 * 中间是谈款驳回记录（流程线 8.7、7c-7）：所有 PR 的主管驳回单，同一个 history 接口带回来。
 *
 * 下半部分是历史复盘（PRD 改动 4）：跨单据沉淀在博主档案里，不随单据关闭丢失。
 * 只展示主管确认过的 —— 没过确认的是草稿，会误导下次选博主的人。
 *
 * 只在点击展开时发请求（``enabled: open``），列表不会预先逐行加载。
 */
export function BloggerHoverCard({
  bloggerId,
  bloggerName,
  blogger,
  accountSnapshot,
  hideHistoryMetrics = false,
  children,
  limit = 5,
}: {
  bloggerId: string;
  bloggerName?: string | null;
  blogger?: Blogger;
  accountSnapshot?: AccountSnapshot | null;
  hideHistoryMetrics?: boolean;
  children: ReactNode;
  limit?: number;
}) {
  const [open, setOpen] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ["blogger-history", bloggerId, limit],
    queryFn: () => bloggerCooperationHistory(bloggerId, limit),
    enabled: open,
    staleTime: 60_000,
  });
  // 历史复盘（PRD 改动 4：跨单据沉淀，按时间倒序展示全部）。
  // 和上面一样只在打开资料时才发请求。
  const { data: retros, isLoading: retroLoading } = useQuery({
    queryKey: ["blogger-retrospectives", bloggerId],
    queryFn: () => bloggerRetrospectives(bloggerId),
    enabled: open,
    staleTime: 60_000,
  });

  const columns: ColumnsType<BloggerCooperationItem> = [
    {
      title: "款式",
      dataIndex: "style_code",
      width: 150,
      render: (code: string, row) => (
        <Space size={6}>
          {row.style_main_image_url ? (
            <img
              src={row.style_main_image_url}
              alt={`${code} 款式图`}
              style={{
                width: 32,
                height: 32,
                objectFit: "cover",
                borderRadius: 4,
                border: "1px solid #f0f0f0",
              }}
            />
          ) : (
            <span
              aria-hidden
              style={{
                width: 32,
                height: 32,
                display: "inline-block",
                background: "#fafafa",
                borderRadius: 4,
                border: "1px solid #f0f0f0",
              }}
            />
          )}
          <span>
            <div>{code}</div>
            {/* 第二行是品名：商品简称，没填回落建单快照（7a-8） */}
            {(row.display_short_name ?? row.style_name) && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                <DisplayNameCell
                  name={row.display_short_name ?? row.style_name}
                  fullTitle={row.goods_title}
                />
              </Typography.Text>
            )}
          </span>
        </Space>
      ),
    },
    {
      title: "合作",
      dataIndex: "cooperation_date",
      width: 150,
      render: (d: string, row) => (
        <Space size={4}>
          <span>{d}</span>
          {row.cooperation_mode && (
            <Tag color={modeColor[row.cooperation_mode]}>{row.cooperation_mode}</Tag>
          )}
        </Space>
      ),
    },
    {
      title: "状态",
      dataIndex: "publish_status",
      width: 80,
      render: (v: string) => <Tag color={publishColor[v]}>{v}</Tag>,
    },
    {
      title: "点赞",
      dataIndex: "like_count",
      width: 70,
      align: "right",
      render: (v: number | null) => (v == null ? "—" : v),
    },
    {
      title: "单赞成本",
      dataIndex: "cpl",
      width: 90,
      align: "right",
      render: (v: string | null) => (v == null ? "—" : formatMoney(Number(v).toFixed(2))),
    },
  ];

  const content = (
    <div>
      {blogger && <BloggerLegacyMetrics blogger={blogger} />}
      <BloggerWorks bloggerId={bloggerId} enabled={open} showBasic={false} />
      <BloggerAudience bloggerId={bloggerId} enabled={open} />
      <Divider style={{ margin: "12px 0" }} />
      <Typography.Text strong>历史合作款式</Typography.Text>
      {data && (
        <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
          共 {data.total_cooperations} 次，显示最近 {data.items.length} 次
        </Typography.Text>
      )}
      <div style={{ marginTop: 8 }}>
        {isLoading ? (
          <Spin style={{ padding: 16 }} />
        ) : (data?.items.length ?? 0) === 0 ? (
          <Typography.Text type="secondary">还没有合作记录</Typography.Text>
        ) : (
          <Table
            rowKey="promotion_id"
            size="small"
            pagination={false}
            columns={hideHistoryMetrics ? columns.filter(column => !("dataIndex" in column) || !["like_count", "cpl"].includes(String(column.dataIndex))) : columns}
            scroll={{ x: hideHistoryMetrics ? 380 : 560 }}
            dataSource={data?.items ?? []}
          />
        )}
      </div>

      <Divider style={{ margin: "12px 0" }} />

      <NegotiationRejections data={data} loading={isLoading} />

      <Divider style={{ margin: "12px 0" }} />

      <Typography.Text strong>历史复盘</Typography.Text>
      {(retros?.length ?? 0) > 0 && (
        <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
          共 {retros?.length} 条
        </Typography.Text>
      )}
      <div style={{ marginTop: 8 }}>
        {retroLoading ? (
          <Spin style={{ padding: 16 }} />
        ) : (retros?.length ?? 0) === 0 ? (
          <Typography.Text type="secondary">
            还没有复盘记录（主管写完即进档案）
          </Typography.Text>
        ) : (
          <Timeline
            style={{ marginTop: 4 }}
            items={(retros ?? []).map((r) => ({
              children: (
                <Space direction="vertical" size={2}>
                  <Space size={6}>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {r.created_at.slice(0, 10)}
                    </Typography.Text>
                    {r.style_code && <Tag>{r.style_code}</Tag>}
                    {r.created_by_name && (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {r.created_by_name}
                      </Typography.Text>
                    )}
                  </Space>
                  <Typography.Text style={{ whiteSpace: "pre-wrap" }}>
                    {r.content}
                  </Typography.Text>
                  {r.publish_links_source === "current" && <Typography.Text type="secondary">当前登记链接</Typography.Text>}
                  {r.publish_links?.some(link => safeHomepageUrl(link.publish_url))
                    ? r.publish_links.filter(link => safeHomepageUrl(link.publish_url)).map((link, index) => <a key={`${link.account_id ?? link.platform}-${index}`}
                      href={safeHomepageUrl(link.publish_url)!} target="_blank" rel="noopener noreferrer">
                      {link.platform}发文 · {link.nickname || link.account || "账号"}{link.account && link.nickname ? `（${link.account}）` : ""}
                    </a>)
                    : <Typography.Text type="secondary">发文链接未登记</Typography.Text>}
                </Space>
              ),
            }))}
          />
        )}
      </div>
    </div>
  );

  return (
    <>
      <Button
        type="link"
        size="small"
        aria-haspopup="dialog"
        aria-expanded={open}
        style={{ padding: 0, height: "auto", whiteSpace: "normal", textAlign: "left" }}
        onClick={(event) => { event.stopPropagation(); setOpen(true); }}
      >
        {children}
      </Button>
      <Drawer
        title={
          <div style={{ overflowWrap: "anywhere" }}>
            <Typography.Text strong>{bloggerName || "博主资料"}</Typography.Text>
            <div style={{ marginTop: 8, fontSize: 14, fontWeight: 400, maxHeight: "35vh", overflowY: "auto" }}>
              <CooperationAccountLinks bloggerId={bloggerId} accounts={accountSnapshot?.accounts} primaryId={accountSnapshot?.primary_account_id} enabled={open} />
            </div>
          </div>
        }
        placement="right"
        width="min(720px, 100vw)"
        open={open}
        push={false}
        destroyOnHidden
        styles={{ body: { minHeight: 0, overflowX: "hidden", overflowWrap: "anywhere" } }}
        onClick={(event) => event.stopPropagation()}
        onClose={(event) => { event.stopPropagation(); setOpen(false); }}
      >
        {content}
      </Drawer>
    </>
  );
}
