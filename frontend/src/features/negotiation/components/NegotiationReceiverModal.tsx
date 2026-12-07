import {CooperationConditions} from "./CooperationConditions";
import { useEffect, useState } from "react";
import { Alert, Button, Form, Modal, Space, Spin, Typography, message, theme } from "antd";
import { CheckCircleFilled } from "@ant-design/icons";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { FlowAction } from "@/features/flow/FlowAction";
import type { GateMissingItem } from "@/features/flow/keys";
import { missingToFields } from "@/features/flow/missingToFields";
import { ReceiverFields } from "@/features/promotion/components/ReceiverFields";
import {
  RECEIVER_FIELDS,
  RECEIVER_LABEL,
  receiverPatch,
  receiverPhoneError,
  type ReceiverValues,
} from "@/features/promotion/components/receiverForm";
import { useAuthStore } from "@/stores/authStore";
import { confirmNegotiationReceiver, getNegotiation, saveNegotiationReceiver } from "../api";
import {
  RECEIVER_CONFIRM_TEXT,
  promotionSearchPath,
  receiverConfirmBody,
  receiverPrefill,
  receiverProxyNotice,
  type ReceiverPrefill,
} from "../negotiationDialogs";
import type { Negotiation, NegotiationReceiverConfirm, NegotiationReceiverUpdate, NegotiationSelection } from "../types";
import type { NegotiationDialogTarget } from "./ManagerReviewModal";
import { useNegotiationFeedback } from "./useNegotiationFeedback";
import {DeliverySelectionFields, deliveryMissing, initialDeliverySelection} from "./DeliverySelectionFields";
import {BulkCreateModal} from "./BulkCreateModal";
import { useReadOnlySupport } from "@/stores/supportStore";

type Props = {
  /** 菜单「录收货信息」「确认收货并生成推广单」打开；null = 弹窗关着。 */
  target: NegotiationDialogTarget | null;
  onClose: () => void;
  onEditNew?: (row: Negotiation) => void;
};

/** 缺项 key（★⁴）= 表单字段名。 */
const FIELD_MAP: Partial<Record<string, string>> = Object.fromEntries(RECEIVER_FIELDS.map((f) => [f, f]));

/**
 * 录收货信息（N8 保存、N9 确认并生成推广单，流程线 8.3）。
 * 预填取详情的 receiver_suggestion；谈款 PR 不在时主管 / 代理人 / 管理员代录代确认，顶部写明。
 * 两个按钮按详情的 ui 渲染；财务、运营拿不到这两个动作，打不开这个弹窗。
 */
export function NegotiationReceiverModal({ target, onClose, onEditNew }: Props) {
  const { token } = theme.useToken();
  const readOnly = useReadOnlySupport();
  const [selection, setSelection] = useState<NegotiationSelection>();
  const [additionalOpen, setAdditionalOpen] = useState(false);
  const navigate = useNavigate();
  const [form] = Form.useForm<ReceiverValues>();
  const { refresh, handleError } = useNegotiationFeedback();
  const userId = useAuthStore((s) => s.user?.id);
  const [prefill, setPrefill] = useState<ReceiverPrefill | null>(null);
  const [rest, setRest] = useState<string | null>(null);

  // receiver_suggestion 只在详情里有
  const detailQuery = useQuery({
    queryKey: ["negotiation", target?.row.id],
    enabled: !!target,
    queryFn: () => getNegotiation(target!.row.id),
    staleTime: 0,
  });
  const row = detailQuery.data ?? target?.row ?? null;
  const ready = !!target && (detailQuery.isSuccess || detailQuery.isError);
  const ui = detailQuery.data?.ui ?? target?.row.ui ?? null;

  useEffect(() => {
    if (!target) {
      setPrefill(null);
      setRest(null);
      return;
    }
    if (!ready || !row) return;
    const p = receiverPrefill(row);
    setPrefill(p);
    setSelection(initialDeliverySelection(row));
    form.setFieldsValue(p.values);
    // 详情只在打开时初始化一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, ready]);

  function markMissing(list: GateMissingItem[]) {
    const { fields, rest: unmapped } = missingToFields(list, FIELD_MAP);
    form.setFields(fields as Parameters<typeof form.setFields>[0]);
    setRest(unmapped);
  }

  function onError(err: unknown) {
    const phone = receiverPhoneError(err);
    if (phone) {
      form.setFields([{ name: "receiver_phone", errors: [phone] }]);
      return;
    }
    const gate = handleError(err);
    if (gate) markMissing(gate);
  }

  const saveMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: NegotiationReceiverUpdate }) =>
      saveNegotiationReceiver(id, patch),
    onSuccess: () => {
      message.success("合作与发货资料已保存");
      refresh();
      onClose();
    },
    onError,
  });

  const confirmMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: NegotiationReceiverConfirm }) =>
      confirmNegotiationReceiver(id, body),
    onSuccess: (saved) => {
      const code = saved.promotion_internal_code ?? "";
      message.success(code ? `已生成推广单 ${code}` : "已生成推广单");
      refresh();
      onClose();
      if (!code) return;
      Modal.confirm({
        icon: <CheckCircleFilled style={{ color: token.colorSuccess }} />,
        title: `已生成推广单 ${code}`,
        content: "之后寄样、催发、结款都在推广管理里走。",
        okText: "去推广管理",
        cancelText: "留在谈款页",
        onOk: () => navigate(promotionSearchPath(code)),
      });
    },
    onError,
  });

  function save() {
    if (!target || !prefill || busy) return;
    const patch: NegotiationReceiverUpdate = receiverPatch(prefill.stored, form.getFieldsValue());
    if (selection?.style_id) patch.selection = selection;
    else if (selection?.goods_main_id) {setRest("商品资料正在读取，请稍后再保存"); return;}
    if (Object.keys(patch).length === 0) {
      message.info("没有改动");
      return;
    }
    saveMutation.mutate({ id: target.row.id, patch });
  }

  function confirm() {
    if (!target || !ready || busy) return;
    const missingSelection = deliveryMissing(selection);
    if (missingSelection) {setRest(missingSelection); return;}
    const body = receiverConfirmBody(form.getFieldsValue());
    body.selection = selection;
    // 先在前端查三项都填了（电话格式交给后端 ★⁴）
    const empty = RECEIVER_FIELDS.filter((f) => !body[f]);
    if (empty.length) {
      markMissing(empty.map((f) => ({ key: f, label: RECEIVER_LABEL[f] })));
      return;
    }
    setRest(null);
    Modal.confirm({
      title: "确认收货信息",
      content: RECEIVER_CONFIRM_TEXT,
      okText: "确认并生成推广单",
      cancelText: "再看看",
      onOk: () => confirmMutation.mutate({ id: target.row.id, body }),
    });
  }

  const proxy = row ? receiverProxyNotice(row, userId) : null;
  const busy = saveMutation.isPending || confirmMutation.isPending;

  return (<>
    <Modal
      title="补齐合作与发货资料"
      open={!!target}
      onCancel={() => {if (!busy) onClose();}}
      destroyOnHidden
      width={560}
      footer={
        <Space wrap style={{ justifyContent: "flex-end" }}>
          <Button disabled={busy} onClick={onClose}>取消</Button>
          <FlowAction
            ui={ui}
            actionKey="receiver_save"
            label="保存"
            onClick={save}
            buttonProps={{ loading: busy }}
          />
          <FlowAction
            ui={ui}
            actionKey="receiver_confirm"
            label="确认并生成推广单"
            onClick={confirm}
            buttonProps={{ type: "primary", loading: busy }}
          />
        </Space>
      }
    >
      {proxy && <Alert type="info" showIcon style={{ marginTop: 16 }} message={proxy} />}
      {prefill?.note && <Alert type="warning" showIcon style={{ marginTop: 12 }} message={prefill.note} />}
      {ready && row && <CooperationConditions kind="negotiation" row={row} />}
      {ready && row?.remark?.trim() && <Alert type="info" style={{ marginTop: 12 }} message="谈款备注"
        description={<span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{row.remark}</span>} />}
      {ready && row?.quote_amount != null && <Typography.Paragraph style={{marginTop: 12}}>本份执行服务费：¥{row.quote_amount}（独立份额分别保留）</Typography.Paragraph>}
      {ready && row && <DeliverySelectionFields key={row.id} row={row} value={selection} onChange={setSelection}
        showMissing={rest === "请补齐每件衣服的颜色尺码"}
        disabled={busy || readOnly || ui?.actions?.receiver_save?.state !== "enabled"} />}
      {ready && row && onEditNew && !readOnly && <Button style={{marginTop: 12}} disabled={busy}
        onClick={() => setAdditionalOpen(true)}>追加独立合作（另行定价审批）</Button>}
      {rest && <Alert type="error" showIcon style={{ marginTop: 12 }} message={rest} />}
      <Spin spinning={!ready}>
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <ReceiverFields required={false} />
        </Form>
      </Spin>
    </Modal>
    {row && onEditNew && <BulkCreateModal open={additionalOpen} initial={row} onClose={() => setAdditionalOpen(false)}
      onEdit={draft => {setAdditionalOpen(false); onClose(); onEditNew?.(draft);}} />}
    </>
  );
}
