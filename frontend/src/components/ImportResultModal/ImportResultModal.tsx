import { useEffect, useRef, useState } from "react";
import { Alert, Button, Form, Input, Modal, Select, message, Space, Spin, Table, Tag, Tooltip, Typography } from "antd";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import type { ColumnsType } from "antd/es/table";
import { useNavigate } from "react-router-dom";
import { correctImportRow, getImportBatch, getImportBatchNotes } from "@/features/import/api";
import { CONFLICT_FIELD_LABELS } from "@/features/import/conflictFields";
import { IMAGE_NOTE_STATUS, imageSummaryText } from "@/features/import/imageSummary";
import type { ImportJobNote, ImportJobStatus } from "@/features/import/types";
import { useReadOnlySupport } from "@/stores/supportStore";
import { extractErrorMessage } from "@/services/apiClient";

const POLL_MS = 2000;
const POLL_LIMIT_MS = 120_000;
const NOTES_PAGE_SIZE = 10;

const ROW_STATUS: Record<ImportJobStatus, { label: string; color: string }> = {
  success: { label: "新增 / 已覆盖", color: "green" },
  filled: { label: "仅补空", color: "cyan" },
  skipped: { label: "已跳过", color: "default" },
  conflict: { label: "冲突", color: "orange" },
  failed: { label: "失败", color: "red" },
};

const COUNT_HELP =
  "「仅补空 b 行」是只补了空、其余都与系统相同的行数；「补空 N 条」是被补空的对象数（同一行里新增了 SKU 又补了商品简称的也算），每个对象留一条变更记录。";

const IMAGE_HELP =
  "按款计数：聚水潭带链接文件每款取首条有效链接替换主图；空或无效链接保留。原有 WPS 内嵌图仍仅补空。";

export interface ImportResultModalProps {
  open: boolean;
  batchId: string | null;
  onClose: () => void;
  /** 异步解析结束后刷新业务数据；同一批次只通知一次。 */
  onComplete?: () => void;
}

/**
 * 一次导入的结果（商品资料、博主及日报来源）。
 *
 * 每 2 秒轮询批次直到不再处理中（最多 2 分钟，超时提示去导入记录页看）；按行显示
 * 新增 / 仅补空 / 重复已跳过 / 冲突 / 失败，另显示补空对象数与内嵌主图款数（读过内嵌图时）；
 * 下面分页列出失败行，以及带提示、补空或主图结果的行。
 */
export function ImportResultModal({ open, batchId, onClose, onComplete }: ImportResultModalProps) {
  const navigate = useNavigate();
  const readOnly = useReadOnlySupport();
  const [correcting, setCorrecting] = useState<ImportJobNote | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<{ action: "correct" | "skip"; color: string; size: string; reason: string }>();
  const action = Form.useWatch("action", form);
  async function saveCorrection() {
    let values;
    try { values = await form.validateFields(); } catch { return; }
    if (!correcting || !batchId) return;
    setSaving(true);
    try {
      await correctImportRow(batchId, correcting.row_number, values);
      setCorrecting(null);
      await Promise.all([batchQuery.refetch(), notesQuery.refetch()]);
      onComplete?.();
      message.success(values.action === "skip" ? "已明确跳过该行" : "该行已重新处理");
    } catch (error) { message.error(extractErrorMessage(error)); }
    finally { setSaving(false); }
  }
  const startedAt = useRef<number>(Date.now());
  const [timedOut, setTimedOut] = useState(false);
  const [notesPage, setNotesPage] = useState(1);
  const completedBatch = useRef<string | null>(null);

  useEffect(() => {
    if (!open) return undefined;
    startedAt.current = Date.now();
    setTimedOut(false);
    setNotesPage(1);
    const timer = window.setTimeout(() => setTimedOut(true), POLL_LIMIT_MS);
    return () => window.clearTimeout(timer);
  }, [open, batchId]);

  const batchQuery = useQuery({
    queryKey: ["import-batches", "detail", batchId],
    queryFn: () => getImportBatch(batchId as string),
    enabled: open && !!batchId,
    // 处理中每 2 秒查一次，最多 2 分钟
    refetchInterval: (query) =>
      query.state.data?.status === "processing" &&
      Date.now() - startedAt.current < POLL_LIMIT_MS
        ? POLL_MS
        : false,
  });
  const batch = batchQuery.data;
  const done = !!batch && batch.status !== "processing";
  useEffect(() => {
    if (open && done && batchId && completedBatch.current !== batchId) {
      completedBatch.current = batchId;
      onComplete?.();
    }
  }, [open, done, batchId, onComplete]);

  const notesQuery = useQuery({
    queryKey: ["import-batch-notes", batchId, notesPage],
    queryFn: () =>
      getImportBatchNotes(batchId as string, { page: notesPage, page_size: NOTES_PAGE_SIZE }),
    enabled: open && !!batchId && done,
  });

  const fieldLabels = batch ? CONFLICT_FIELD_LABELS[batch.source] ?? {} : {};

  const columns: ColumnsType<ImportJobNote> = [
    { title: "行号", dataIndex: "row_number", width: 70 },
    { title: "商品 / 补齐", width: 190, render: (_, row) => <Space direction="vertical">
      {row.correction && <span>{row.correction.style_code} / {row.correction.sku_code}</span>}
      {row.correction?.can_correct && !readOnly && <Button size="small" onClick={() => {
        form.setFieldsValue({ action: "correct", color: row.correction?.color ?? "", size: row.correction?.size ?? "", reason: "补齐真实颜色/尺码" });
        setCorrecting(row);
      }}>补齐 / 跳过</Button>}
      {row.corrections?.map((item, i) => <Typography.Text type="secondary" key={i}>{item.action === "skip" ? "明确跳过" : "已补录"}：{item.reason}</Typography.Text>)}
    </Space> },
    {
      title: "类别",
      dataIndex: "status",
      width: 120,
      render: (v: ImportJobStatus, row) => {
        if (row.corrections?.some((item) => item.action === "skip")) return <Tag>主动跳过</Tag>;
        if (row.kind === "skipped") return <Tag>无变化</Tag>;
        if (row.kind === "updated") return <Tag color="blue">已更新</Tag>;
        if (row.kind === "inserted") return <Tag color="green">新增</Tag>;
        const s = ROW_STATUS[v] ?? { label: v, color: "default" };
        return <Tag color={s.color}>{s.label}</Tag>;
      },
    },
    {
      title: "失败原因",
      dataIndex: "error_detail",
      width: 260,
      render: (detail: string | null, row) =>
        row.status === "failed" ? (
          <Typography.Text type="danger">
            {detail?.replace(/^RowValidationError:\s*/, "") || "未记录具体原因"}
          </Typography.Text>
        ) : (
          "—"
        ),
    },
    {
      title: "提示",
      dataIndex: "warnings",
      render: (ws: string[]) =>
        ws.length ? (
          <Space direction="vertical" size={0}>
            {ws.map((w, i) => (
              <Typography.Text key={i}>{w}</Typography.Text>
            ))}
          </Space>
        ) : (
          "—"
        ),
    },
    {
      title: "补空字段",
      dataIndex: "filled",
      width: 260,
      render: (items: ImportJobNote["filled"]) =>
        items.length ? (
          <Space direction="vertical" size={0}>
            {items.map((f, i) => (
              <Typography.Text key={i}>
                {f.object_label}：{f.fields.map((n) => fieldLabels[n] ?? n).join("、")}
              </Typography.Text>
            ))}
          </Space>
        ) : (
          "—"
        ),
    },
    {
      title: "主图",
      dataIndex: "image",
      width: 180,
      render: (img: ImportJobNote["image"]) => {
        if (!img) return "—";
        const s = IMAGE_NOTE_STATUS[img.status] ?? { label: img.status, color: "default" };
        return (
          <Space direction="vertical" size={0}>
            <Space size={4} wrap>
              <Tag color={s.color}>{s.label}</Tag>
              <Typography.Text>{img.style_code}</Typography.Text>
            </Space>
            {/* 原因与标签相同（如「未找到款式」）时不重复显示 */}
            {img.reason && img.reason !== s.label && (
              <Typography.Text type="secondary">{img.reason}</Typography.Text>
            )}
          </Space>
        );
      },
    },
  ];

  function goConflicts() {
    if (!batch) return;
    const params = new URLSearchParams({
      tab: "conflicts",
      source: batch.source,
      batch_id: batch.id,
    });
    onClose();
    navigate(`/imports?${params.toString()}`);
  }

  const hasConflicts = !!batch && (batch.conflicted > 0 || batch.pending_conflicts > 0);
  const imageText = batch ? imageSummaryText(batch.image_summary) : null;

  return (
    <>
    <Modal
      open={open}
      title="导入结果"
      onCancel={onClose}
      width={860}
      footer={
        <Space>
          {done && hasConflicts && (
            <Button type="primary" onClick={goConflicts}>
              去处理冲突
            </Button>
          )}
          <Button onClick={onClose}>关闭</Button>
        </Space>
      }
      destroyOnClose
    >
      {batchQuery.isError && (
        <Alert type="error" showIcon message={extractErrorMessage(batchQuery.error)} />
      )}
      {!batch && batchQuery.isLoading && <Spin />}
      {batch && !done && !timedOut && (
        <Space>
          <Spin size="small" />
          <Typography.Text>正在处理「{batch.original_filename}」，请稍候…</Typography.Text>
        </Space>
      )}
      {batch && !done && timedOut && (
        <Alert
          type="warning"
          showIcon
          message="处理时间较长"
          description="文件仍在后台处理，可以关闭本窗口，稍后到「导入记录」页查看结果。"
        />
      )}
      {done && batch && (
        <Space direction="vertical" style={{ width: "100%" }} size="middle">
          <Typography.Paragraph style={{ marginBottom: 0 }}>
            新增 / 已更新 {batch.imported} 行 · 仅补空 {batch.filled} 行 · 已跳过 {batch.skipped} 行 ·
            冲突 {batch.conflicted} 行 · 失败 {batch.failed} 行（共 {batch.total_rows} 行）；补空{" "}
            {batch.filled_objects} 条{" "}
            <Tooltip title={COUNT_HELP}>
              <QuestionCircleOutlined aria-label="计数说明" style={{ color: "#8c8c8c" }} />
            </Tooltip>
          </Typography.Paragraph>
          {imageText && (
            <Typography.Paragraph style={{ marginBottom: 0 }}>
              {imageText}{" "}
              <Tooltip title={IMAGE_HELP}>
                <QuestionCircleOutlined aria-label="主图计数说明" style={{ color: "#8c8c8c" }} />
              </Tooltip>
            </Typography.Paragraph>
          )}
          {batch.pending_conflicts > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`本批次还有 ${batch.pending_conflicts} 条冲突待处理（冲突的对象没有被改动）`}
            />
          )}
          {(batch.error_summary || (batch.status === "failed" && batch.total_rows === 0)) && (
            <Alert
              type="error"
              showIcon
              message="批次处理失败原因"
              description={batch.error_summary || "未读取到有效数据。请检查工作表和表头，或到导入记录查看并重试。"}
            />
          )}
          {batch.failed > 0 && (
            <Alert
              type="error"
              showIcon
              message={`有 ${batch.failed} 行失败，原因见下方；也可到「导入记录」页下载失败明细`}
            />
          )}
          {batch.failed > 0 && batch.source === "wanxiangtai" && (
            <Alert type="info" showIcon message="万相台文件请按日明细导出"
              description="日期为多天汇总区间（例如 20261130至20261201）的合计不能导入单日日报；请重新导出按日明细后上传。" />
          )}
          <Typography.Text strong>失败原因、提示、补空与主图明细</Typography.Text>
          <Table
            rowKey="row_number"
            size="small"
            loading={notesQuery.isLoading}
            columns={columns}
            dataSource={notesQuery.data?.items ?? []}
            locale={{ emptyText: "没有失败、提示、补空或主图结果" }}
            pagination={{
              current: notesPage,
              pageSize: NOTES_PAGE_SIZE,
              total: notesQuery.data?.total ?? 0,
              onChange: setNotesPage,
              showSizeChanger: false,
            }}
            scroll={{ x: 1250 }}
          />
        </Space>
      )}
    </Modal>
    <Modal open={!!correcting} title={`处理第 ${correcting?.row_number ?? ""} 行`} onCancel={() => setCorrecting(null)} onOk={() => void saveCorrection()} confirmLoading={saving} okText="保存" destroyOnClose>
      <Alert type="info" showIcon message="只重新处理这一行；原始内容和修订记录会保留。请填写真实颜色/尺码，非实物行可明确跳过。" />
      <Form form={form} layout="vertical">
        <Form.Item name="action" label="处理方式"><Select options={[{ value: "correct", label: "补齐后重新处理" }, { value: "skip", label: "跳过非实物行" }]} /></Form.Item>
        {action !== "skip" && <>
          <Form.Item name="color" label="颜色" rules={[{ required: true, whitespace: true, message: "请输入真实颜色" }]}><Input maxLength={64} /></Form.Item>
          <Form.Item name="size" label="尺码" rules={[{ required: true, whitespace: true, message: "请输入真实尺码" }]}><Input maxLength={32} /></Form.Item>
        </>}
        <Form.Item name="reason" label="原因 / 说明" rules={[{ required: true, whitespace: true, message: "请填写说明" }]}><Input.TextArea maxLength={500} /></Form.Item>
      </Form>
    </Modal>
    </>
  );
}
