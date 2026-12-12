import { useState } from "react";
import { Alert, Button, Modal, Select, Space, Table, Tag, Upload } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { apiClient, extractErrorMessage } from "@/services/apiClient";

const labels = {
  ready: "可新增", fill: "可补空项", duplicate: "已存在", conflict: "有冲突",
  review: "待核实", excluded: "排除",
};
type Result = keyof typeof labels;
interface PreviewRow {
  source_id: string; row_number: number; disposition: Result; reason: string;
  existing_codes: string[]; blogger_name: string; product_name: string; pr: string; action: string;
  cooperation_date?: string; quote?: string; paid?: string;
}
interface Preview { preview_token: string; rows: PreviewRow[]; counts: Partial<Record<Result, number>> }
interface Receipt { created: number; skipped: number; filled: number }
const prefix = "/api/promotions/history-import";
const eligible = (row: PreviewRow) => row.disposition === "ready" || row.disposition === "fill";

export function HistoryImportButton() {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<Preview>();
  const [selected, setSelected] = useState<string[]>([]);
  const [filter, setFilter] = useState<Result>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState<Receipt>();
  const qc = useQueryClient();

  function reset() {
    setFile(undefined); setPreview(undefined); setSelected([]); setReceipt(undefined); setFilter(undefined); setError("");
  }
  async function inspect(input: File) {
    reset(); setBusy(true);
    try {
      const form = new FormData();
      form.append("file", input);
      const { data } = await apiClient.post<Preview>(prefix + "/preview", form, { timeout: 180000 });
      setFile(input); setPreview(data);
    } catch (e) { setError(extractErrorMessage(e, "预览失败，请检查模板后重新选择文件。")); }
    finally { setBusy(false); }
  }
  async function commit() {
    if (!preview || !file || !selected.length || busy) return;
    setBusy(true); setError("");
    try {
      const form = new FormData();
      form.append("file", file); form.append("preview_token", preview.preview_token);
      form.append("selected_ids", JSON.stringify(selected));
      const { data } = await apiClient.post<Receipt>(prefix + "/commit", form, { timeout: 240000 });
      setReceipt(data); setSelected([]); setPreview(undefined);
      void qc.invalidateQueries();
    } catch (e) { setError(extractErrorMessage(e, "未收到导入结果，请重新预览以核对状态。")); }
    finally { setBusy(false); }
  }
  const selectedIds = new Set(selected);
  const visible = preview?.rows.filter(r => !filter || r.disposition === filter) ?? [];
  const selectable = visible.filter(eligible);
  const fills = visible.filter(r => r.disposition === "fill" && selectedIds.has(r.source_id)).length;
  return <>
    <Button onClick={() => { reset(); setOpen(true); }}>导入历史合作</Button>
    <Modal open={open} title="导入历史合作" width={1080} footer={null}
      closable={!busy} keyboard={!busy} maskClosable={false} onCancel={() => setOpen(false)}>
      <Space direction="vertical" style={{ width: "100%" }} size="middle">
        <Space wrap>
          <Button href="/downloads/history-cooperation.xlsx" download>下载空白模板</Button>
          <Button href="/downloads/clothinkai-history-import.zip" download>下载本地 Agent 整理工具包</Button>
          <Upload accept=".xlsx" disabled={busy} showUploadList={false}
            beforeUpload={input => { void inspect(input); return false; }}>
            <Button loading={busy} disabled={busy}>选择文件并预览</Button>
          </Upload>
        </Space>
        {!preview && !receipt && <Alert type="info" showIcon message="请上传整理后的标准表，选择文件只做预览。"
          description="原编号请保留，避免重复。跟进中的合作需先由 PR 认领并绑定工作微信，已发文的账号需填写发布日期和链接。已结清归档不会再发起付款或打单。" />}
        {error && <Alert showIcon type="error" message={error} />}
        {receipt && <Alert showIcon type="success" message={`已新增 ${receipt.created} 条，补空 ${receipt.filled ?? 0} 条，跳过 ${receipt.skipped} 条`} />}
        {preview && <>
          <div>{file?.name} · 共 {preview.rows.length} 行。核对结果后选择要录入的合作。</div>
          <Space wrap>
            <Select<Result> allowClear placeholder="全部结果" value={filter} onChange={value => { setFilter(value); setSelected([]); }}
              options={Object.entries(labels).map(([value,label]) => ({value,label: `${label}（${preview.counts[value as Result] ?? 0}）`}))}
              style={{ width: 160 }} />
            <Button disabled={!selectable.length} onClick={() => setSelected(selectable.map(r => r.source_id))}>
              {filter ? "选中筛选结果中的可录入项" : "选中全部可录入项"}
            </Button>
            {!!selected.length && <Button onClick={() => setSelected([])}>清除选择</Button>}
          </Space>
          <Table<PreviewRow> size="small" scroll={{ x: 1460 }} rowKey="row_number"
            dataSource={visible} pagination={{ pageSize: 15 }}
            rowSelection={{ selectedRowKeys: visible.filter(r => eligible(r) && selectedIds.has(r.source_id)).map(r => r.row_number),
              preserveSelectedRowKeys: true, getCheckboxProps: r => ({ disabled: !eligible(r) }),
              onChange: keys => { const chosen = new Set(keys); setSelected(visible.filter(r => eligible(r) && chosen.has(r.row_number)).map(r => r.source_id)); } }}
            columns={[
              {title:"行号",dataIndex:"row_number",width:55}, {title:"来源编号",dataIndex:"source_id"},
              {title:"博主",dataIndex:"blogger_name"}, {title:"商品",dataIndex:"product_name"}, {title:"对接 PR",dataIndex:"pr"},
              {title:"合作日期",dataIndex:"cooperation_date",width:110},
              {title:"处理方式",dataIndex:"action",width:110},
              {title:"约定费用（元）",dataIndex:"quote",render:(v?:string) => v || "—"},
              {title:"历史实付（元）",dataIndex:"paid",render:(v?:string) => v || "—"},
              {title:"结果",dataIndex:"disposition",render:(v:Result) => <Tag>{labels[v]}</Tag>},
              {title:"核对说明",dataIndex:"reason",width:205},
              {title:"系统候选单",dataIndex:"existing_codes",render:(v:string[]) => v?.join("、")},
            ]} />
          <Button type="primary" disabled={!selected.length || busy} loading={busy}
            onClick={() => Modal.confirm({ title:`确认录入选中的 ${selected.length} 条历史合作？`,
              content:`本次新增 ${selected.length - fills} 条，补充已有单 ${fills} 条。仅写入当前租户，不覆盖已填内容。`,okText:"确认录入",cancelText:"返回核对",onOk:commit })}>
            确认所选（{selected.length}）
          </Button>
        </>}
      </Space>
    </Modal>
  </>;
}

