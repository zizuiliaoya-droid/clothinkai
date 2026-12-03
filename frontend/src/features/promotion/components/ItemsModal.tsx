import { useEffect, useMemo, useState } from "react";
import { Form, Modal, Typography, message, theme } from "antd";
import { useMutation } from "@tanstack/react-query";
import { putItems } from "@/features/promotion/api";
import type { GoodsItemIn, GoodsMember, Promotion } from "@/features/promotion/types";
import { StyleSelect } from "@/components/RemoteSelect/StyleSelect";
import { GoodsItemsFields } from "./GoodsItemsFields";
import { itemsChanged, itemsInitial, itemsPayload, legacyPreselectStyle, membersOf, type ItemValues } from "./goodsItemsForm";
import { useFlowFeedback } from "./useFlowFeedback";

type Props = {
  /** 要改颜色尺码的推广单（`ui.edits` 含 goods_items 才会打开；推送后只有管理员有）；null = 弹窗关着。 */
  target: Promotion | null;
  onClose: () => void;
};

/** 发货前补充合作款式/颜色尺码；追加不改变原审批商品、服务费或发布账号。 */
export function ItemsModal({ target, onClose }: Props) {
  const { token } = theme.useToken();
  const [form] = Form.useForm<{ items: ItemValues }>();
  const { refresh, handleError } = useFlowFeedback();
  const baseMembers = useMemo(() => (target ? membersOf(target) : []), [target]);
  const [added, setAdded] = useState<GoodsMember[]>([]);
  const members = useMemo(() => [...baseMembers, ...added], [baseMembers, added]);
  const canAppend = target?.ship_status === "待发货" && !target.ship_pushed_at
    && target.publish_status === "未发布" && target.recall_status === "未召回"
    && !target.existing_settlement_status;
  const legacyStyle = target ? legacyPreselectStyle(target, members) : null;

  useEffect(() => {
    if (!target) return;
    setAdded([]);
    form.resetFields();
    form.setFieldsValue({ items: itemsInitial(target, baseMembers) });
  }, [target, baseMembers, form]);

  const mutation = useMutation({
    mutationFn: ({ id, items }: { id: string; items: GoodsItemIn[] }) => putItems(id, items),
    onSuccess: () => {
      message.success("合作款式和颜色尺码已更新");
      refresh();
      onClose();
    },
    onError: (err) => handleError(err),
  });

  return (
    <Modal
      title={target ? `补充款式/颜色尺码 · ${target.internal_code}` : "补充款式/颜色尺码"}
      open={!!target}
      onCancel={onClose}
      onOk={() => form.submit()}
      okText="保存"
      confirmLoading={mutation.isPending}
      destroyOnHidden
    >
      <Typography.Paragraph style={{ marginTop: 16, color: token.colorTextSecondary }}>
        {canAppend ? "这里追加的款式共用本单发文和结款，不增加合作份数或费用。需要独立发文、独立结款的款式，请在谈款页另建合作；固定套装请先到商品与款式绑定。推送发货前补齐各款颜色尺码。" : "当前阶段只可调整已有款式的颜色尺码，不能再追加款式。"}
      </Typography.Paragraph>
      <Form
        form={form}
        layout="vertical"
        onFinish={(values) => {
          if (!target) return;
          const items = itemsPayload(members, values.items);
          if (!items) return;
          if (!itemsChanged(target.items, items)) {
            message.info("没有改动");
            onClose();
            return;
          }
          mutation.mutate({ id: target.id, items });
        }}
      >
        <GoodsItemsFields
          form={form}
          members={members}
          legacy={legacyStyle && target?.legacy_color_spec ? { styleId: legacyStyle, spec: target.legacy_color_spec } : null}
        />
        {canAppend && <Form.Item label="添加合作款式" extra="仅添加到这张合作单，不修改公共商品或套装。保存前可移除本次新选款式。">
          <StyleSelect value={null} aria-label="添加合作款式" onChange={(styleId, option) => {
            if (!styleId) return;
            if (members.some((m) => m.style_id === styleId)) {
              message.info("该款式已在本单中");
              return;
            }
            const name = option?.label ?? "新增款式";
            setAdded((previous) => [...previous, { style_id: styleId, display_short_name: name, goods_title: name }]);
          }} />
          {added.map((member) => <Typography.Paragraph key={member.style_id} style={{ marginTop: 8, marginBottom: 0 }}>
            {member.display_short_name} <Typography.Link onClick={() => setAdded((previous) => previous.filter((m) => m.style_id !== member.style_id))}>移除本次新增</Typography.Link>
          </Typography.Paragraph>)}
        </Form.Item>}
      </Form>
    </Modal>
  );
}
