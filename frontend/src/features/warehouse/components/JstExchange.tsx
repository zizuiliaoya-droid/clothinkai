import { useState } from "react";
import { Alert, Button, Checkbox, DatePicker, Form, Input, Modal, Select, Space, Table, Tag, Upload, message } from "antd";
import { UploadOutlined } from "@ant-design/icons";
import { useQueryClient } from "@tanstack/react-query";
import dayjs, { type Dayjs } from "dayjs";
import { LINE_EVENTS_ALL } from "@/features/flow/api";
import { exportErrorMessage } from "../shipmentForm";
import { batchShipPush, exportJst, getJstSettings, importJst, type BatchResult, type JstSettings } from "../jstApi";
import { WAREHOUSE_QUERY_KEY } from "./WaybillFillModal";

function useShipmentRefresh() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: WAREHOUSE_QUERY_KEY });
    void qc.invalidateQueries({ queryKey: ["promotions"] });
    void qc.invalidateQueries({ queryKey: LINE_EVENTS_ALL });
  };
}
export function BatchResults({ rows }: { rows: BatchResult[] }) {
  const labels = { ready: "可推送", success: "成功", failed: "未处理", skipped: "跳过" };
  return <Table<BatchResult> size="small" rowKey="id" dataSource={rows} pagination={{pageSize: 10}} columns={[
    {title: "订单", render: (_, row) => row.internal_code ?? row.id, width: 180},
    {title: "结果", dataIndex: "status", width: 85, render: (s: BatchResult["status"]) => <Tag color={s === "failed" ? "red" : s === "skipped" ? "default" : "green"}>{labels[s]}</Tag>},
    {title: "说明", dataIndex: "message"},
  ]} />;
}

type ExportValues = JstSettings & { paid_at?: Dayjs; replace_changed: boolean; save_settings: boolean };

export function JstExportButton({ ids }: { ids: string[] }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [form] = Form.useForm<ExportValues>();
  const payment = Form.useWatch("payment_state", form);
  async function show() {
    setBusy(true); setError("");
    try {
      const settings = await getJstSettings();
      form.resetFields();
      form.setFieldsValue({ ...settings, save_settings: true, replace_changed: false });
      setOpen(true);
    } catch (err) { message.error(await exportErrorMessage(err)); }
    finally { setBusy(false); }
  }
  async function submit(values: ExportValues) {
    setBusy(true); setError("");
    try {
      const blob = await exportJst({ ...values, promotion_ids: ids,
        paid_at: values.payment_state === "paid" ? values.paid_at?.toISOString() : undefined });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = `聚水潭导入订单_${dayjs().format("YYYYMMDD_HHmm")}.xls`;
      document.body.appendChild(a); a.click(); a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      message.success(`已导出 ${ids.length} 单；请到聚水潭导入`); setOpen(false);
    } catch (err) { setError(await exportErrorMessage(err)); }
    finally { setBusy(false); }
  }
  return <>
    <Button type="primary" disabled={!ids.length || ids.length > 200} loading={busy && !open} onClick={() => void show()}>导出聚水潭订单（{ids.length}）</Button>
    <Modal title="导出聚水潭订单" open={open} width={600} onCancel={() => !busy && setOpen(false)} onOk={() => form.submit()} okText="导出 XLS" confirmLoading={busy}>
      <Alert type="info" showIcon message={`导出已选 ${ids.length} 单，套装每件衣服各占一行，同单保持同一订单号。`} description="请填写聚水潭内实际店铺名称和金额口径。商品单价使用基本售价或明确的零元寄样，不使用博主服务费。" style={{marginBottom: 16}} />
      {error && <Alert type="error" showIcon message={error} style={{marginBottom: 16}} />}
      <Form form={form} layout="vertical" onFinish={(v) => void submit(v)}>
        <Form.Item name="shop_name" label="聚水潭店铺名称" rules={[{required: true, whitespace: true, message: "请输入聚水潭店铺名称"}]}><Input maxLength={100} placeholder="与聚水潭中的店铺名称完全一致" /></Form.Item>
        <Form.Item name="buyer_prefix" label="买家帐号前缀" rules={[{required: true, whitespace: true, message: "请输入买家帐号前缀"}]}><Input maxLength={32} placeholder="例如：推广寄样；系统自动追加唯一订单编号" /></Form.Item>
        <Form.Item name="price_mode" label="商品金额" rules={[{required: true, message: "请选择商品金额口径"}]}><Select options={[{value: "sku_base_price", label: "使用每个规格的基本售价"}, {value: "sample_zero", label: "零元寄样（确认本批确为零元）"}]} /></Form.Item>
        <Form.Item name="payment_state" label="聚水潭订单付款状态" rules={[{required: true, message: "请选择订单付款状态"}]}><Select options={[{value: "unpaid", label: "待付款"}, {value: "paid", label: "已付款（填写实际付款时间）"}]} /></Form.Item>
        {payment === "paid" && <Form.Item name="paid_at" label="实际付款时间" rules={[{required: true, message: "请输入实际付款时间"}, {validator: (_, value: Dayjs | undefined) => value?.isAfter(dayjs()) ? Promise.reject(new Error("不能晚于现在")) : Promise.resolve()}]}><DatePicker showTime style={{width: "100%"}} /></Form.Item>}
        <Form.Item name="save_settings" valuePropName="checked"><Checkbox>保存为本租户下次导出设置（不保存付款时间）</Checkbox></Form.Item>
        <Form.Item name="replace_changed" valuePropName="checked"><Checkbox>已在聚水潭取消资料发生变化的旧单，允许重新生成订单</Checkbox></Form.Item>
      </Form>
    </Modal>
  </>;
}

export function JstImportButton({ couriers }: { couriers: string[] }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [courier, setCourier] = useState<string>();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<BatchResult[] | null>(null);
  const refresh = useShipmentRefresh();
  async function submit() {
    if (!file) return;
    setBusy(true); setError("");
    try { setResults(await importJst(file, courier, confirm)); refresh(); }
    catch (err) { setError(await exportErrorMessage(err)); }
    finally { setBusy(false); }
  }
  return <>
    <Button icon={<UploadOutlined />} onClick={() => { setOpen(true); setFile(null); setCourier(undefined); setConfirm(false); setResults(null); setError(""); }}>导入聚水潭发货结果</Button>
    <Modal title="导入聚水潭发货结果" open={open} width={780} onCancel={() => !busy && setOpen(false)} onOk={() => results ? setOpen(false) : void submit()} okText={results ? "完成" : "开始导入"} okButtonProps={{disabled: !results && !file}} confirmLoading={busy}>
      {results ? <BatchResults rows={results} /> : <Space direction="vertical" size="middle" style={{width: "100%"}}>
        <Alert type="info" showIcon message="上传聚水潭导出的 XLS / XLSX" description="按店铺、线上订单号及完整商品编码匹配。重复文件不会重复发货；缺件、多个运单或已登记信息冲突的订单保留原状并显示原因。" />
        <Upload accept=".xls,.xlsx" maxCount={1} beforeUpload={(f) => { setFile(f); return false; }} onRemove={() => {setFile(null);}} fileList={file ? [{uid: "file", name: file.name}] : []}><Button icon={<UploadOutlined />}>选择发货结果文件</Button></Upload>
        <label>文件没有快递公司列时，本批统一使用</label>
        <Select aria-label="本批统一快递" allowClear placeholder="请选择实际快递公司" style={{width: "100%"}} value={courier} onChange={setCourier} options={couriers.map(c => ({value: c, label: c}))} />
        <Checkbox checked={confirm} onChange={e => setConfirm(e.target.checked)}>确认文件中的订单已经实际发货，并按文件发货日期推进状态</Checkbox>
        <Alert type="warning" showIcon message={confirm ? "只有包含实际发货日期的完整订单才会确认发货。" : "当前仅登记快递单号，保持待打单；打出单号不代表已经发货。"} />
        {error && <Alert type="error" showIcon message={error} />}
      </Space>}
    </Modal>
  </>;
}

export function BatchShipPushButton({ ids, onDone }: { ids: string[]; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<BatchResult[]>([]);
  const [preview, setPreview] = useState(true);
  const refresh = useShipmentRefresh();
  async function run(isPreview: boolean) {
    setBusy(true);
    try {
      const requested = isPreview ? ids : results.filter(r => r.status === "ready").map(r => r.id);
      const next = await batchShipPush(requested, isPreview);
      setResults(isPreview ? next : [...next, ...results.filter(r => r.status !== "ready")]); setPreview(isPreview); setOpen(true);
      if (!isPreview) { refresh(); onDone(); }
    } catch (err) { message.error(await exportErrorMessage(err)); }
    finally { setBusy(false); }
  }
  const ready = results.filter(r => r.status === "ready").length;
  return <>
    <Button disabled={!ids.length || ids.length > 200} loading={busy && !open} onClick={() => void run(true)}>批量推送仓库（{ids.length}）</Button>
    <Modal title="批量推送仓库" open={open} width={800} onCancel={() => !busy && setOpen(false)} onOk={() => preview ? void run(false) : setOpen(false)} okText={preview ? `确认推送 ${ready} 单` : "完成"} okButtonProps={{disabled: preview && !ready}} confirmLoading={busy}>
      <Alert type="info" showIcon message={preview ? `已检查 ${results.length} 单，${ready} 单可推送。缺项订单请先逐单补齐；系统不会代填地址或尺码。` : "已完成本批处理。未处理的订单可按提示补齐后重新选择。"} style={{marginBottom: 16}} />
      <BatchResults rows={results} />
    </Modal>
  </>;
}
