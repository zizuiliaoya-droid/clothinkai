import { formatMoney } from "@/utils/money";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  Dropdown,
  Grid,
  Input,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  message,
  theme,
  type MenuProps,
} from "antd";
import { DownOutlined, PlusOutlined } from "@ant-design/icons";
import { useMutation, useQuery } from "@tanstack/react-query";
import type { ColumnsType } from "antd/es/table";
import {
  listNegotiations,
  getNegotiation,
  negotiationStatusCounts,
  submitNegotiation,
} from "@/features/negotiation/api";
import { FinalReviewModal } from "@/features/negotiation/components/FinalReviewModal";
import { ManagerReviewModal } from "@/features/negotiation/components/ManagerReviewModal";
import {
  NegotiationFormModal,
  type NegotiationFormTarget,
} from "@/features/negotiation/components/NegotiationFormModal";
import { NegotiationReceiverModal } from "@/features/negotiation/components/NegotiationReceiverModal";
import { NegotiationRemarkPanel } from "@/features/negotiation/components/NegotiationRemarkPanel";
import { useNegotiationFeedback } from "@/features/negotiation/components/useNegotiationFeedback";
import { rejectionDeadline } from "@/features/negotiation/negotiationDialogs";
import type {
  CooperationMode,
  Negotiation,
  NegotiationFilters,
  NegotiationStatus,
} from "@/features/negotiation/types";
import {
  NEGOTIATION_TABS,
  negotiationImages,
  negotiationItemLines,
} from "@/features/negotiation/negotiationList";
import { BloggerHoverCard } from "@/components/BloggerHoverCard/BloggerHoverCard";
import { DisplayNameCell } from "@/components/DisplayNameCell/DisplayNameCell";
import { EngagementTags } from "@/features/flow/EngagementTags";
import { promotionIdFromUrl } from "@/features/promotion/promotionFilters";
import { GoodsImages } from "@/components/GoodsImages/GoodsImages";
import { FlowAction } from "@/features/flow/FlowAction";
import { flowErrorOutcome } from "@/features/flow/flowError";
import { buildMenuItems } from "@/features/flow/flowMenu";
import { LineDrawer } from "@/features/flow/LineDrawer";
import { LINE_ROW_CLASS, LINE_ROW_IGNORE_CLASS, lineRowProps } from "@/features/flow/lineRow";
import type { UiAction } from "@/features/flow/keys";
import { negotiationStatusStyle } from "@/features/flow/stageStyle";
import { BulkCreateModal } from "@/features/negotiation/components/BulkCreateModal";
import { BulkActionModal, type BulkActionTarget } from "@/features/negotiation/components/BulkActionModal";
import { BULK_ACTION_LABEL, BULK_ACTION_UI, BULK_LIMIT, type BulkAction } from "@/features/negotiation/bulkApi";
import { useReadOnlySupport } from "@/stores/supportStore";
import "./NegotiationPage.css";

const MODES: CooperationMode[] = ["寄拍", "送拍", "置换"];

const MODE_HINT: Record<CooperationMode, string> = {
  寄拍: "衣服要寄回，样品成本记 0，只有寄回运费计入成本",
  送拍: "衣服送给博主，样品成本取商品成员款式的货品成本之和",
  置换: "以货换推广，没有博主服务费",
};

const modeColor: Record<string, string> = {
  寄拍: "blue",
  送拍: "green",
  置换: "purple",
};

/** status-counts 里「主管待审」超 36 小时的单数（看不到超时高亮的人恒为 0）。 */
const OVERDUE_COUNT_KEY = "主管待审超时";

const ONE_LINE = { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } as const;

/** 菜单里要开弹窗的流程动作；弹窗在 features/negotiation/components。 */
export type NegotiationDialog = {
  kind: "manager_review" | "final_review" | "receiver";
  row: Negotiation;
  action: UiAction;
};

/**
 * 谈款（PRD V1.4 模块一；流程线设计 3.2、8.3）。
 *
 * PR 录入谈款并提交 → PR 主管审核 → 老板（管理员）定稿 → PR 录收货信息并确认，系统生成推广单。
 * 之后寄样、催发、召回、结款都在推广管理里走。
 *
 * 能做什么一律按接口的 `ui`：行内「操作」下拉来自 `row.ui`，「新建谈款」来自列表页级 `ui.actions.create`；
 * 页面不按角色码判断。可见范围（只看自己的 / 看全部）由后端定。
 */
export function NegotiationPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const screens = Grid.useBreakpoint();
  const { token } = theme.useToken();
  const { refresh: invalidate, notifySubmitted } = useNegotiationFeedback();

  const [tab, setTab] = useState<NegotiationStatus | "">("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [filters, setFilters] = useState<NegotiationFilters>({
    page: 1,
    page_size: 20,
  });
  const [formTarget, setFormTarget] = useState<NegotiationFormTarget | null>(null);
  const [dialog, setDialog] = useState<NegotiationDialog | null>(null);
  const [bulkCreateOpen, setBulkCreateOpen] = useState(false);
  const [bulkTarget, setBulkTarget] = useState<BulkActionTarget | null>(null);
  const [selectedRows, setSelectedRows] = useState<Negotiation[]>([]);
  const readOnly = useReadOnlySupport();
  const closeDialog = () => setDialog(null);
  const dialogOf = (kind: NegotiationDialog["kind"]) => (dialog?.kind === kind ? dialog : null);
  // 点一行开主线抽屉（8.3）：没定稿只有谈款段，已定稿按 line_id 显示整条线
  const [lineRow, setLineRow] = useState<Negotiation | null>(null);
  const linkedId = promotionIdFromUrl(searchParams.get("id"));
  const linked = useQuery({ queryKey: ["negotiations", "detail", linkedId],
    queryFn: () => getNegotiation(linkedId!), enabled: !!linkedId, retry: false });
  const displayedLine = linkedId ? linked.data ?? null : lineRow;
  const unreadUrl = searchParams.get("only_unread_comments") === "true";
  const followUpUrl = searchParams.get("needs_follow_up") === "true";
  useEffect(() => { setFilters((f) => ({ ...f, only_unread_comments: unreadUrl || undefined,
    needs_follow_up: followUpUrl || undefined, page: 1 })); }, [unreadUrl, followUpUrl]);
  function setEngagementFilter(key: "only_unread_comments" | "needs_follow_up", value: boolean) {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, "true"); else next.delete(key);
    setSearchParams(next, { replace: true });
  }
  function closeLine() {
    setLineRow(null);
    if (searchParams.has("id")) { const next = new URLSearchParams(searchParams); next.delete("id"); setSearchParams(next, { replace: true }); }
  }

  const effectiveFilters = useMemo<NegotiationFilters>(
    () => ({
      ...filters,
      status: tab || undefined,
      overdue_only: overdueOnly || undefined,
    }),
    [filters, tab, overdueOnly]
  );

  const { data, isLoading } = useQuery({
    queryKey: ["negotiations", effectiveFilters],
    queryFn: () => listNegotiations(effectiveFilters),
  });
  const { data: counts } = useQuery({
    queryKey: ["negotiation-status-counts"],
    queryFn: negotiationStatusCounts,
  });
  const overdueCount = counts?.[OVERDUE_COUNT_KEY] ?? 0;

  function showOverdue() {
    setTab("主管待审");
    setOverdueOnly(true);
    setFilters((f) => ({ ...f, page: 1 }));
  }

  const submitMutation = useMutation({
    mutationFn: (row: Negotiation) => submitNegotiation(row.id),
    onSuccess: (saved) => {
      notifySubmitted(saved);
      invalidate();
    },
    onError: (err, row) => {
      const outcome = flowErrorOutcome(err);
      if (outcome.kind === "gate") {
        // 缺项在编辑弹窗里补，打开即标红
        openEdit(row, outcome.missing);
        return;
      }
      message.error(outcome.text);
      if (outcome.refresh) invalidate();
    },
  });

  function openCreate() {
    setFormTarget({ editing: null });
  }

  function openEdit(record: Negotiation, missing?: UiAction["missing"]) {
    setFormTarget({ editing: record, missing: missing ?? null });
  }
  /** 行内「操作」：顺序与禁用原因由 buildMenuItems 按 row.ui 定；ui 里没有的项不出现。 */
  function rowMenuItems(record: Negotiation): NonNullable<MenuProps["items"]> {
    const open = (kind: NegotiationDialog["kind"]) => (action: UiAction) =>
      setDialog({ kind, row: record, action });
    const built = buildMenuItems("negotiation", record.ui, {
      actions: {
        edit: {
          label: record.status === "审核驳回" ? "修改并重新提交" : "编辑",
          onClick: () => openEdit(record, record.status === "审核驳回" ? record.ui?.actions?.submit?.missing : undefined),
        },
        submit: record.status === "审核驳回" ? undefined : {
          label: "提交审核",
          // 缺项能在编辑弹窗里补（★¹ in_dialog）：带 missing 时先开弹窗
          onClick: (action) =>
            action.missing?.length ? openEdit(record, action.missing) : submitMutation.mutate(record),
        },
        cancel: {label: "取消本次合作", danger: true, onClick: () => {closeLine(); setLineRow(record);}},
        manager_review: { label: "主管审核", onClick: open("manager_review") },
        final_review: { label: "老板审核", onClick: open("final_review") },
        receiver_save: { label: record.selection_pending ? "补齐选款和收货信息" : "录收货信息", onClick: open("receiver") },
        receiver_confirm: { label: "确认收货并生成推广单", onClick: open("receiver") },
      },
    });
    // FlowMenuItem 是 interface（没有 antd MenuItemType 的 data-* 索引签名），逐项转成字面量
    return built.map(({ key, label, disabled, danger, onClick }) => ({
      key,
      label,
      disabled,
      danger,
      onClick,
    }));
  }

  const rows = data?.items ?? [];
  const menus = new Map(rows.map((r) => [r.id, rowMenuItems(r)]));
  // 本页所有行都没有可做的动作（财务、运营）时整列不显示（8.2）
  const showOperations = [...menus.values()].some((items) => items.length > 0);

  const columns: ColumnsType<Negotiation> = [
    { title: "跟进", key: "engagement", width: 150, render: (_, row) => <EngagementTags comment={row.comment_state} followUp={row.follow_up} /> },
    {
      title: "主图",
      key: "images",
      width: 148,
      fixed: screens.md ? "left" : undefined,
      // 点图看大图、悬停博主看 hover 卡，都不开抽屉
      className: LINE_ROW_IGNORE_CLASS,
      render: (_, row) => (
        <GoodsImages
          images={negotiationImages(row)}
          displayName={row.cooperation_label ?? row.display_short_name ?? row.style_name ?? "谈款商品"}
          size={64}
        />
      ),
    },
    {
      title: "博主",
      dataIndex: "blogger_nickname",
      width: 140,
      fixed: screens.md ? "left" : undefined,
      className: LINE_ROW_IGNORE_CLASS,
      render: (name: string | null, row) => (
        <BloggerHoverCard bloggerId={row.blogger_id} bloggerName={name} accountSnapshot={row.account_snapshot} hideHistoryMetrics>
          {name ?? "—"}
        </BloggerHoverCard>
      ),
    },
    {
      // 商品简称（没填回落款式简称 / 款式名），悬停看全称；下面每个成员一行颜色尺码。不显示编码（规-1）
      title: "商品",
      dataIndex: "display_short_name",
      width: 200,
      render: (v: string | null, row) => (
        <div style={{ minWidth: 0 }}>
          <Space size={4} wrap>
            <DisplayNameCell name={row.style_id ? (v ?? row.style_name) : row.selection_pending ? "博主未选款" : "待补款"} fullTitle={row.goods_title} />
            {row.goods_is_suit && <Tag color="purple">套装</Tag>}
          </Space>
          {negotiationItemLines(row).map((line, i) => (
            <div
              key={i}
              title={line}
              style={{ ...ONE_LINE, color: token.colorTextSecondary, fontSize: token.fontSizeSM }}
            >
              {line}
            </div>
          ))}
        </div>
      ),
    },
    {
      title: "合作模式",
      dataIndex: "cooperation_mode",
      width: 100,
      render: (v: CooperationMode) => (
        <Tooltip title={MODE_HINT[v]}>
          <Tag color={modeColor[v]}>{v}</Tag>
        </Tooltip>
      ),
    },
    { title: "平台", dataIndex: "platform", width: 90 },
    {
      title: "约定发布",
      dataIndex: "scheduled_publish_date",
      width: 110,
      render: (v: string | null) => v || "—",
    },
    {
      title: "服务费",
      dataIndex: "quote_amount",
      width: 100,
      align: "right",
      render: (v: string | null) => (v == null ? "—" : formatMoney(Number(v).toFixed(2))),
    },
    { title: "对接PR", dataIndex: "pr_name", width: 100, render: (v) => v || "—" },
    {
      title: "备注",
      dataIndex: "remark",
      width: 220,
      className: LINE_ROW_IGNORE_CLASS,
      render: (remark: string | null, row) => remark?.trim() ? (
        <div>
          <div style={{ display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{remark}</div>
          <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => { closeLine(); setLineRow(row); }}>查看备注</Button>
        </div>
      ) : "—",
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 170,
      render: (v: NegotiationStatus, row) => (
        <Space size={4} direction="vertical" align="start">
          <Space size={4} wrap>
            <Tag color={negotiationStatusStyle(v).color}>{v === "草稿" && !row.style_id ? (row.selection_pending ? "草稿·博主未选款" : "草稿·待补款") : negotiationStatusStyle(v).label}</Tag>
            {v !== "草稿" && row.selection_pending && <Tag color="orange">待选款</Tag>}
            {row.overdue && (
              <Tag
                color="red"
                title={row.overdue_hours != null ? `已等 ${row.overdue_hours} 小时` : undefined}
              >
                超 36 小时
              </Tag>
            )}
          </Space>
          {(v === "审核驳回" || v === "已取消") && row.review_opinion && (
            <Tooltip title={row.review_opinion}>
              <Typography.Text type="danger" style={{ fontSize: 12 }}>
                驳回原因
              </Typography.Text>
            </Tooltip>
          )}
          {v === "审核驳回" && (
            <Tooltip title={`截止 ${rejectionDeadline(row) ?? "本次驳回后 7 天"}，仅保存修改不会延长时限`}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>7 天内未重提自动取消</Typography.Text>
            </Tooltip>
          )}
          {v === "已定稿" && row.promotion_internal_code && (
            <span style={{ color: token.colorTextSecondary, fontSize: 12 }}>
              推广单 {row.promotion_internal_code}
            </span>
          )}
        </Space>
      ),
    },
  ];
  if (showOperations) {
    columns.push({
      title: "操作",
      key: "operations",
      width: 100,
      fixed: screens.md ? "right" : undefined,
      className: LINE_ROW_IGNORE_CLASS,
      render: (_, record) => {
        const items = menus.get(record.id) ?? [];
        if (!items.length) return null;
        return (
          <Dropdown menu={{ items }} trigger={["click"]}>
            <Button type="link" size="small">
              操作 <DownOutlined />
            </Button>
          </Dropdown>
        );
      },
    });
  }

  return (
    <Card
      title={
        <Typography.Title level={4} style={{ margin: 0 }}>
          谈款审核
        </Typography.Title>
      }
      extra={
        <Space wrap>
        <FlowAction ui={data?.ui} actionKey="create" label="批量建草稿" onClick={() => setBulkCreateOpen(true)} />
        <FlowAction
          ui={data?.ui}
          actionKey="create"
          label="新建谈款"
          onClick={openCreate}
          showReasonBelow
          buttonProps={{ type: "primary", icon: <PlusOutlined /> }}
        />
        </Space>
      }
    >
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        PR 录入谈款并提交，PR 主管审核、老板定稿后录收货信息，确认后系统生成推广单。之后寄样、催发、召回、
        结款都在推广管理里走。
      </Typography.Paragraph>

      <Tabs
        activeKey={tab}
        onChange={(k) => {
          setTab(k as NegotiationStatus | "");
          setOverdueOnly(false);
          setFilters((f) => ({ ...f, page: 1 }));
        }}
        items={NEGOTIATION_TABS.map((t) => ({
          key: t.key,
          label: t.key ? (
            // 角标浮在包裹内容的右上角、向外溢出：「超时 N」也放进包裹里，溢出落进 Tab 间距，不压在 Tag 上
            <Badge count={counts?.[t.key] ?? 0} offset={[10, 0]} size="small">
              <Space size={4} style={{ paddingRight: 12 }}>
                <span>{t.label}</span>
                {t.key === "主管待审" && overdueCount > 0 && (
                  <Tag
                    color="red"
                    role="button"
                    tabIndex={0}
                    aria-pressed={overdueOnly}
                    aria-label={`只看超 36 小时的主管待审（${overdueCount} 条）`}
                    style={{ cursor: "pointer", marginInlineEnd: 0 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      showOverdue();
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        e.stopPropagation();
                        showOverdue();
                      }
                    }}
                  >
                    超时 {overdueCount}
                  </Tag>
                )}
              </Space>
            </Badge>
          ) : (
            t.label
          ),
        }))}
      />

      <Space style={{ marginBottom: 16 }} wrap>
        <Checkbox checked={!!filters.only_unread_comments} onChange={(e) => setEngagementFilter("only_unread_comments", e.target.checked)}>未读留言</Checkbox>
        <Checkbox checked={!!filters.needs_follow_up} onChange={(e) => setEngagementFilter("needs_follow_up", e.target.checked)}>待跟进</Checkbox>
        {linked.isError && <Typography.Text type="warning">无法打开谈款详情，可能没有权限或记录已删除</Typography.Text>}
        <Input.Search
          placeholder="博主昵称 / 款号 / 款名"
          allowClear
          style={{ width: 240 }}
          onSearch={(v) =>
            setFilters((f) => ({ ...f, keyword: v || undefined, page: 1 }))
          }
        />
        <Select
          placeholder="合作模式"
          allowClear
          style={{ width: 120 }}
          options={MODES.map((m) => ({ label: m, value: m }))}
          onChange={(v) =>
            setFilters((f) => ({ ...f, cooperation_mode: v, page: 1 }))
          }
        />
        {overdueOnly && (
          <Tag color="red" closable onClose={() => setOverdueOnly(false)}>
            只看主管待审超 36 小时
          </Tag>
        )}
      </Space>

      {!readOnly && selectedRows.length > 0 && <Space wrap style={{marginBottom: 12}}>
        <Typography.Text>已选 {selectedRows.length} / 50 项</Typography.Text>
        {(Object.keys(BULK_ACTION_LABEL) as BulkAction[]).filter(action => selectedRows.some(row => row.ui?.actions?.[BULK_ACTION_UI[action]])).map(action => <Button key={action} onClick={() => setBulkTarget({action, rows: selectedRows})}>批量{BULK_ACTION_LABEL[action]}</Button>)}
        <Button onClick={() => setSelectedRows([])}>清空选择</Button>
      </Space>}
      <Table
        rowKey="id"
        size="small"
        loading={isLoading}
        columns={columns}
        dataSource={rows}
        rowSelection={showOperations && !readOnly ? {
          selectedRowKeys: selectedRows.map(row => row.id),
          preserveSelectedRowKeys: true,
          onCell: () => ({className: LINE_ROW_IGNORE_CLASS}),
          getCheckboxProps: row => ({disabled: selectedRows.length >= BULK_LIMIT && !selectedRows.some(item => item.id === row.id)}),
          onChange: (_, selected) => {if (selected.length > BULK_LIMIT) message.warning("一次最多选择50项"); setSelectedRows(selected.slice(0, BULK_LIMIT));},
        } : undefined}
        rowClassName={(r) => (r.overdue ? `${LINE_ROW_CLASS} negotiation-row-overdue` : LINE_ROW_CLASS)}
        onRow={(r) => lineRowProps(() => { closeLine(); setLineRow(r); })}
        scroll={{ x: 1520 }}
        pagination={{
          current: data?.page ?? 1,
          pageSize: data?.page_size ?? 20,
          total: data?.total ?? 0,
          showTotal: (t) => `共 ${t} 条`,
          onChange: (page, page_size) =>
            setFilters((f) => ({ ...f, page, page_size })),
        }}
      />

      <LineDrawer
        lineId={displayedLine?.line_id ?? null}
        onClose={closeLine}
        goodsName={displayedLine ? displayedLine.display_short_name ?? displayedLine.style_name : null}
        bloggerName={displayedLine?.blogger_nickname}
        summary={displayedLine && <NegotiationRemarkPanel key={`remark-${displayedLine.id}`} negotiationId={displayedLine.id} />}
      />
      <NegotiationFormModal target={formTarget} onClose={() => setFormTarget(null)} />
      <BulkCreateModal open={bulkCreateOpen} onClose={() => setBulkCreateOpen(false)} onEdit={row => {setBulkCreateOpen(false); openEdit(row);}} />
      <BulkActionModal target={bulkTarget} onClose={() => setBulkTarget(null)} />
      <ManagerReviewModal target={dialogOf("manager_review")} onClose={closeDialog} />
      <FinalReviewModal target={dialogOf("final_review")} onClose={closeDialog} />
      <NegotiationReceiverModal target={dialogOf("receiver")} onClose={closeDialog} onEditNew={openEdit} />
    </Card>
  );
}
