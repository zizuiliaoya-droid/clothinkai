import { LINE_EVENTS_ALL } from "@/features/flow/api";
import { useEffect } from "react";
import { Form, Input, InputNumber, Modal, Radio, Typography, message } from "antd";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { setReturnWaybill } from "@/features/promotion/api";
import type { Promotion } from "@/features/promotion/types";
import { extractErrorMessage } from "@/services/apiClient";

type Props = {
  /** 要填寄回单号的推广单；null = 弹窗关着。 */
  target: Promotion | null;
  onClose: () => void;
};

/** 博主寄回衣服单号（寄拍的审核门槛）。 */
export function ReturnWaybillModal({ target, onClose }: Props) {
  const qc = useQueryClient();
  const [form] = Form.useForm();
  const freightLocked = !!(target?.settlement || target?.existing_settlement_status || target?.freight_payment);

  useEffect(() => {
    if (!target) return;
    form.setFieldsValue({
      return_waybill: target.return_waybill ?? "",
      return_shipping_fee: target.return_shipping_fee,
      return_shipping_payer: target.return_shipping_payer ?? "博主垫付",
    });
  }, [target, form]);

  const waybillMutation = useMutation({
    mutationFn: ({ id, waybill, fee, payer }: { id: string; waybill: string; fee: string; payer: "博主垫付" | "到付" }) =>
      setReturnWaybill(id, waybill, freightLocked ? undefined : {return_shipping_fee: fee, return_shipping_payer: payer}),
    onSuccess: () => {
      message.success("寄回信息已保存");
      onClose();
      form.resetFields();
      void qc.invalidateQueries({ queryKey: ["promotions"] });
      void qc.invalidateQueries({ queryKey: LINE_EVENTS_ALL });
    },
    onError: (err) => message.error(extractErrorMessage(err)),
  });

  return (
    <Modal
      title={
        target
          ? `寄回信息 · ${target.internal_code}`
          : "寄回信息"
      }
      open={!!target}
      onCancel={onClose}
      onOk={() => form.submit()}
      confirmLoading={waybillMutation.isPending}
      destroyOnHidden
    >
      <Form
        form={form}
        layout="vertical"
        style={{ marginTop: 16 }}
        onFinish={(v: { return_waybill: string; return_shipping_fee: string; return_shipping_payer: "博主垫付" | "到付" }) => {
          if (!target) return;
          waybillMutation.mutate({
            id: target.id,
            waybill: v.return_waybill,
            fee: v.return_shipping_fee,
            payer: v.return_shipping_payer,
          });
        }}
      >
        <Typography.Paragraph type="secondary">
          请在提交财务前填写博主寄回衣服的单号和运费，无需报销填 0。
          博主垫付的运费随结款支付；到付运费只记录成本，不支付给博主。
        </Typography.Paragraph>
        <Form.Item
          name="return_waybill"
          label="寄回快递单号"
          rules={[{ required: true, message: "请填写寄回单号" }]}
        >
          <Input placeholder="如 SF1234567890" allowClear />
        </Form.Item>
        {freightLocked && <Typography.Paragraph type="secondary">运费已有付款单据，请在对应结款单或独立运费单处理。</Typography.Paragraph>}
        <Form.Item name="return_shipping_fee" label="寄回运费" rules={[{required: !freightLocked, message: "请填写寄回运费，无运费填0"}]}>
          <InputNumber disabled={freightLocked} stringMode min="0" max="9999999999.99" precision={2} addonAfter="元" style={{width: "100%"}} />
        </Form.Item>
        <Form.Item name="return_shipping_payer" label="付款方式" rules={[{required: true}]}>
          <Radio.Group disabled={freightLocked} options={["博主垫付", "到付"]} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
