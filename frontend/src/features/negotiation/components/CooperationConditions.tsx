import {useState} from "react";
import {Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Typography, message} from "antd";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {apiClient, extractErrorMessage} from "@/services/apiClient";
import {useReadOnlySupport} from "@/stores/supportStore";
import {getNegotiation} from "../api";
import {getPromotion, promotionDetailKey} from "@/features/promotion/api";
import type {UiState} from "@/features/flow/keys";

export interface ConditionsState {
  id: string;
  cooperation_mode: string | null;
  quote_amount: string | null;
  can_adjust_conditions?: boolean;
  can_confirm_conditions?: boolean;
  approved_conditions?: {cooperation_mode: string; quote_amount: string} | null;
  pending_conditions?: {cooperation_mode: string; quote_amount: string; reason: string} | null;
  ui?: UiState | null;
}

export function CooperationConditionsLoader({kind, id}: {kind: "negotiation" | "promotion"; id: string}) {
  const {data} = useQuery<ConditionsState>({queryKey: kind === "promotion" ? promotionDetailKey(id) : [kind, id],
    queryFn: () => kind === "promotion" ? getPromotion(id) : getNegotiation(id)});
  return data ? <CooperationConditions kind={kind} row={data} /> : null;
}

export function CooperationConditions({kind, row}: {kind: "negotiation" | "promotion"; row: ConditionsState}) {
  const readonly = useReadOnlySupport();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [form] = Form.useForm();
  const mode = Form.useWatch("cooperation_mode", form);
  const amount = Form.useWatch("quote_amount", form);
  const cap = Number(row.approved_conditions?.quote_amount ?? row.quote_amount ?? 0);
  const pending = row.pending_conditions;
  const refresh = async () => { await qc.invalidateQueries({predicate: q =>
    /negotiation|promotion|line|warehouse/.test(String(q.queryKey[0]))}); };
  const show = () => {
    form.setFieldsValue({cooperation_mode: pending?.cooperation_mode ?? row.cooperation_mode,
      quote_amount: Number(pending?.quote_amount ?? row.quote_amount ?? 0), reason: pending?.reason ?? ""});
    setError(undefined); setOpen(true);
  };
  const save = async (confirm: boolean) => {
    const values = await form.validateFields().catch(() => null);
    if (!values) return;
    setBusy(true); setError(undefined);
    try {
      await apiClient.post(`/api/${kind}s/${row.id}/conditions`, {...values,
        quote_amount: String(values.cooperation_mode === "置换" ? 0 : values.quote_amount), confirm_pending: confirm});
      message.success(!row.can_confirm_conditions && Number(values.quote_amount) > cap && values.cooperation_mode !== "置换" ? "已申请主管确认，当前执行方案保持不变" : "合作方案已更新");
      setOpen(false); await refresh();
    } catch (e) { setError(extractErrorMessage(e)); } finally { setBusy(false); }
  };
  if (readonly) return null;
  return <Space direction="vertical" style={{width: "100%"}}>
    {pending && <Alert type="warning" showIcon message="合作方案待主管确认，暂不能发货" description={`申请：${pending.cooperation_mode}，服务费 ¥${pending.quote_amount}；当前执行条件保持不变。`} />}
    <Space wrap>
      {row.can_adjust_conditions && <Button onClick={show}>调整合作方案</Button>}
      {kind === "negotiation" && row.ui?.actions?.cancel?.state === "enabled" && <Button danger onClick={() => {setReason(""); setError(undefined); setCancelOpen(true);}}>取消本次合作</Button>}
    </Space>
    <Modal title="调整合作方案" open={open} onCancel={() => !busy && setOpen(false)} destroyOnHidden
      footer={<Space wrap><Button disabled={busy} onClick={() => setOpen(false)}>返回</Button>
        <Button loading={busy} onClick={() => void save(false)}>保存方案</Button>
        {pending && row.can_confirm_conditions && <Button type="primary" loading={busy} onClick={() => void save(true)}>确认待审方案</Button>}</Space>}>
      <Typography.Paragraph>当前执行：{row.cooperation_mode}，服务费 ¥{row.quote_amount ?? "—"}。</Typography.Paragraph>
      {row.approved_conditions && <Typography.Paragraph>原审批：{row.approved_conditions.cooperation_mode}，额度 ¥{row.approved_conditions.quote_amount}。降价后仍可恢复至原额度。</Typography.Paragraph>}
      <Form form={form} layout="vertical">
        <Form.Item name="cooperation_mode" label="合作模式" rules={[{required: true}]}><Select options={["寄拍", "送拍", "置换"].map(value => ({value, label: value}))} /></Form.Item>
        <Form.Item name="quote_amount" label="最终服务费" rules={[{required: true}]}><InputNumber min={0} max={99999999.99} precision={2} disabled={mode === "置换"} style={{width: "100%"}} /></Form.Item>
        <Form.Item name="reason" label="变更原因" rules={[{required: true, whitespace: true, message: "请填写变更原因"}]}><Input.TextArea maxLength={1000} rows={3} /></Form.Item>
      </Form>
      <Alert type="info" message={mode === "寄拍" ? "衣服需寄回，样品成本为 0。" : mode === "置换" ? "服务费将归零，衣服不需寄回，完整履约明细计入成本；不再适用的寄回运费归零。" : "衣服不需寄回，完整履约明细计入成本；不再适用的寄回运费归零。"} />
      {!row.can_confirm_conditions && mode !== "置换" && Number(amount) > cap && <Alert style={{marginTop: 12}} type="warning" message="费用超过原审批额度，保存后交主管确认；确认前不能发货。" />}
      {error && <Alert style={{marginTop: 12}} type="error" message={error} />}
    </Modal>
    <Modal title="取消本次合作" open={cancelOpen} okText="确认取消" okButtonProps={{danger: true}} confirmLoading={busy} onCancel={() => !busy && setCancelOpen(false)} onOk={async () => {
      setBusy(true); try { await apiClient.post(`/api/negotiations/${row.id}/cancel`, {reason: reason || null}); setCancelOpen(false); await refresh(); message.success("合作已取消，原驳回记录保留"); }
      catch (e) {setError(extractErrorMessage(e));} finally {setBusy(false);}
    }}>
      <Typography.Paragraph>取消后保留单据及驳回历史。如需继续原合作，请返回原单修改并重新提交。</Typography.Paragraph>
      <label>取消原因（可选）<Input.TextArea value={reason} maxLength={1000} onChange={e => setReason(e.target.value)} /></label>
      {error && <Alert type="error" message={error} />}
    </Modal>
  </Space>;
}
