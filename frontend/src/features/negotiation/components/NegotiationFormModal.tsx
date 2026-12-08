import { itemIdentity } from "@/features/promotion/components/goodsItemsForm";
import {RepeatCooperationFields} from "@/features/negotiation/components/RepeatCooperationFields";
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, DatePicker, Form, Input, InputNumber, Modal, Select, Space, message } from "antd";
import { useMutation, useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { BloggerSelect } from "@/components/RemoteSelect/BloggerSelect";
import { CooperationGoodsSelect } from "@/components/RemoteSelect/CooperationGoodsSelect";
import { SalesLinkSelect } from "@/components/RemoteSelect/SalesLinkSelect";
import { PLATFORMS } from "@/features/common/platforms";
import type { GateMissingItem } from "@/features/flow/keys";
import { getCooperationGoods, getGoodsSalesLinks } from "@/features/product/api";
import { defaultSalesLink } from "@/features/product/cooperationGoods";
import { GoodsItemsFields } from "@/features/promotion/components/GoodsItemsFields";
import { COOPERATION_MODES, COOPERATION_MODE_HINT } from "@/features/promotion/listConstants";
import type { GoodsMember } from "@/features/promotion/types";
import {
  createNegotiation,
  othersInProgress,
  submitNegotiation,
  updateNegotiation,
} from "../api";
import { othersInProgressLines, rejectionDeadline } from "../negotiationDialogs";
import {
  GOODS_REBUILT_HINT,
  cooperationGoodsFields,
  ITEMS_OPTIONAL_HINT,
  SUBMIT_GATE_LABEL,
  membersFromItems,
  missingFieldsFor,
  negotiationFormInitial,
  negotiationItemsIncomplete,
  negotiationPayload,
  negotiationSubmitMissing,
  rebuildOnGoodsChange,
  type NegotiationFormValues,
} from "../negotiationForm";
import type { Negotiation, NegotiationCreate } from "../types";
import { AccountSelection } from "./AccountSelection";
import { useReadOnlySupport } from "@/stores/supportStore";
import { useNegotiationFeedback } from "./useNegotiationFeedback";
import { NegotiationRejectionHistory } from "./NegotiationRejectionHistory";

export interface NegotiationFormTarget {
  /** 编辑原谈款（草稿 / 老板退回 / 审批未通过）；null = 新建。 */
  editing: Negotiation | null;
  /** 打开时就要标红的缺项（菜单「提交审核」带 missing、或提交 422 时）。 */
  missing?: GateMissingItem[] | null;
  /** 批量创建前的本地行，复用单笔输入但不写入服务器。 */
  prepared?: { values: NegotiationFormValues; members: GoodsMember[]; styleLabel: string; bloggerLabel: string };
}

type Props = {
  /** null = 弹窗关着。 */
  target: NegotiationFormTarget | null;
  onClose: () => void;
  onPrepare?: (payload: NegotiationCreate, values: NegotiationFormValues, members: GoodsMember[]) => void;
};

type Mode = "draft" | "submit";

/** 「保存并提交」是两次请求：记下败在哪一步（提交被打回时谈款已经存下了）。 */
class StageError extends Error {
  readonly stage: "save" | "submit";
  readonly err: unknown;
  constructor(stage: "save" | "submit", err: unknown) {
    super(stage);
    this.stage = stage;
    this.err = err;
  }
}

/**
 * 谈款新建 / 编辑：博主 → 合作单品/套装 → 每个成员颜色尺码 → 模式、平台、约定发布、服务费。
 * 「保存草稿」不卡缺项；「保存并提交」先在前端查 ★¹，缺的标红不发请求；后端 422 的 missing 同样标回字段。
 * 老板退回的单顶部只读显示退回意见；同一博主别的 PR 在谈时顶部黄色提示（不拦）。不显示商品编码与 SKU 编码（规-1）。
 */
export function NegotiationFormModal({ target, onClose, onPrepare }: Props) {
  const [form] = Form.useForm<NegotiationFormValues>();
  const { refresh, handleError, notifySubmitted } = useNegotiationFeedback();
  const open = !!target;
  const editing = target?.editing ?? null;
  const legacy = !!editing && !editing.account_snapshot;
  const readOnly = useReadOnlySupport();
  const [canWriteAmount, setCanWriteAmount] = useState(false);
  const [permissionReady, setPermissionReady] = useState(false);
  const receivePermissions = useCallback((write: boolean, ready: boolean) => {setCanWriteAmount(write); setPermissionReady(ready);}, []);
  const [selectionEdited, setSelectionEdited] = useState(false);
  const amountManual = useRef(false);
  const applyReference = useRef(false);
  const selectionChanged = useCallback(() => {
    amountManual.current = false;
    applyReference.current = true;
    setSelectionEdited(true);
    form.setFieldValue("quote_amount", null);
  }, [form]);
  const receiveReference = useCallback((amount: string | null) => {
    if (applyReference.current && !amountManual.current) form.setFieldValue("quote_amount", amount == null ? null : Number(amount));
  }, [form]);

  const [members, setMembers] = useState<GoodsMember[]>([]);
  const membersRef = useRef<GoodsMember[]>([]);
  const [rebuilt, setRebuilt] = useState(false);
  const [missing, setMissing] = useState<GateMissingItem[]>([]);
  const [rest, setRest] = useState<string | null>(null);
  /** 新建后再点「保存并提交」被 422 打回时，后续保存改走编辑。 */
  const [savedId, setSavedId] = useState<string | null>(null);

  const bloggerId = Form.useWatch("blogger_id", form) as string | undefined;
  const styleId = Form.useWatch("style_id", form) as string | undefined;
  const selectionPending = Form.useWatch("selection_pending", form) as boolean | undefined;
  const formGoods = Form.useWatch("goods_main_id", form) as string | undefined;
  const platform = Form.useWatch("platform", form) as string | undefined;
  const mode = Form.useWatch("cooperation_mode", form) as string | undefined;
  const items = Form.useWatch("items", form) as NegotiationFormValues["items"];

  function setMembersBoth(next: GoodsMember[]) {
    membersRef.current = next;
    setMembers(next);
  }

  function markMissing(list: readonly GateMissingItem[], rows: readonly GoodsMember[]) {
    setMissing([...list]);
    const items = form.getFieldValue("items") as NegotiationFormValues["items"];
    const { fields, rest: unmapped } = missingFieldsFor(list, rows, items);
    // 明细字段名是运行时拼的（items.<style_id>），表单的字面量类型对不上，按 setFields 的入参收
    form.setFields(fields as Parameters<typeof form.setFields>[0]);
    setRest(unmapped);
  }

  // 每次打开从单据（或空表单）开始
  useEffect(() => {
    if (!target) return;
    const initialMembers = target.editing ? membersFromItems(target.editing) : target.prepared?.members ?? [];
    setMembersBoth(initialMembers);
    setRebuilt(false);
    setSavedId(target.editing?.id ?? null);
    amountManual.current = target.prepared?.values.quote_amount != null;
    applyReference.current = !target.editing;
    setSelectionEdited(false);
    setMissing([]);
    setRest(null);
    form.resetFields();
    form.setFieldsValue(
      target.editing ? negotiationFormInitial(target.editing) : target.prepared?.values ?? { platform: "抖音", items: {} }
    );
    if (target.missing?.length) markMissing(target.missing, initialMembers);
    // markMissing 只读 form 与 setter，按打开的单初始化一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, form]);

  const goodsQuery = useQuery({queryKey: ["goods", "cooperation-detail", formGoods],
    enabled: open && !!formGoods, queryFn: () => getCooperationGoods(formGoods!)});
  const salesQuery = useQuery({queryKey: ["goods", "sales-links", formGoods],
    enabled: open && !!formGoods, queryFn: () => getGoodsSalesLinks(formGoods!)});
  // 只按所选合作商品构建成员，不再从任一成员反推单品或套装。
  useEffect(() => {
    if (!open) return;
    let found: GoodsMember[] | null = null;
    // 初始化 effect 已写入表单时，useWatch 可能尚未刷新，不能误清原有颜色尺码。
    if (!form.getFieldValue("style_id")) found = [];
    else if (goodsQuery.data && formGoods) found = cooperationGoodsFields(goodsQuery.data).members;
    if (!found) return;
    const next = found;
    const prev = membersRef.current;
    const values = form.getFieldValue("items") as NegotiationFormValues["items"];
    const result = rebuildOnGoodsChange(prev, next, values);
    if (result.rebuilt || prev.length !== next.length || prev.some((m, i) => itemIdentity(m) !== (next[i] && itemIdentity(next[i])))) {
      form.setFieldValue(
        "items",
        Object.fromEntries(next.map((m) => [itemIdentity(m), result.items[itemIdentity(m)] ?? undefined]))
      );
      setMembersBoth(next);
    }
    if (result.rebuilt) setRebuilt(true);
  }, [open, styleId, goodsQuery.data, formGoods, form]);

  // 同一博主有别的 PR 在谈：只提示，不拦保存和提交（7c-16）
  const { data: others } = useQuery({
    queryKey: ["negotiation-others-in-progress", bloggerId, editing?.id ?? null],
    enabled: open && !!bloggerId,
    queryFn: () => othersInProgress(bloggerId!, editing?.id),
  });
  const otherLines = othersInProgressLines(others);

  const mutation = useMutation<
    { mode: Mode; saved: Negotiation },
    StageError,
    { mode: Mode; values: NegotiationFormValues }
  >({
    mutationFn: async ({ mode, values }) => {
      const rows = membersRef.current;
      const payload = negotiationPayload(values, rows);
      if (!canWriteAmount || ((!legacy || selectionEdited) && !amountManual.current)) delete payload.quote_amount;
      let saved: Negotiation;
      try {
        saved = savedId ? await updateNegotiation(savedId, payload) : await createNegotiation(payload);
      } catch (err) {
        throw new StageError("save", err);
      }
      setSavedId(saved.id);
      if (mode === "draft") return { mode, saved };
      try {
        return { mode, saved: await submitNegotiation(saved.id) };
      } catch (err) {
        throw new StageError("submit", err);
      }
    },
    onSuccess: ({ mode, saved }) => {
      refresh();
      if (mode === "submit") notifySubmitted(saved);
      else
        message.success(
          saved.cooperation_mode === "置换" ? "已保存。置换没有博主服务费，报价已置 0" : "已保存"
        );
      onClose();
    },
    onError: (e) => {
      // 提交被打回时谈款已经存下了，列表要刷新
      if (e.stage === "submit") refresh();
      const gate = handleError(e.err);
      if (gate) markMissing(gate, membersRef.current);
    },
  });

  async function save(mode: Mode) {
    if (onPrepare && !permissionReady) return;
    let values: NegotiationFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    // validateFields 只回注册过的字段：只有一个商品时 goods_main_id 没有下拉，明细整组也在 store 里
    values = { ...(form.getFieldsValue(true) as NegotiationFormValues), ...values, items: form.getFieldValue("items") };
    if (mode === "submit") {
      const local = negotiationSubmitMissing(values);
      if (local.length) {
        markMissing(local, membersRef.current);
        return;
      }
    }
    setMissing([]);
    setRest(null);
    if (onPrepare) {
      const payload = negotiationPayload(values, membersRef.current);
      if (!canWriteAmount || !amountManual.current) delete payload.quote_amount;
      onPrepare(payload, values, membersRef.current);
      onClose();
      return;
    }
    mutation.mutate({ mode, values });
  }

  const returned = editing?.status === "老板退回";
  const rejected = editing?.status === "审核驳回";
  const deadline = editing ? rejectionDeadline(editing) : null;
  const pendingMode = mutation.isPending ? mutation.variables?.mode : null;

  return (
    <Modal
      title={onPrepare ? "编辑待建行" : rejected ? "修改并重新提交谈款" : editing ? "编辑谈款" : "新建谈款"}
      open={open}
      onCancel={onClose}
      destroyOnHidden
      width={640}
      footer={
        <Space wrap style={{ justifyContent: "flex-end" }}>
          <Button onClick={onClose}>取消</Button>
          <Button
            loading={pendingMode === "draft"}
            disabled={(mutation.isPending && pendingMode !== "draft") || (!!onPrepare && !permissionReady)}
            onClick={() => void save("draft")}
          >
            {onPrepare ? "更新此行" : rejected ? "保存修改" : returned ? "保存" : "保存草稿"}
          </Button>
          {!onPrepare && <Button
            type="primary"
            loading={pendingMode === "submit"}
            disabled={mutation.isPending && pendingMode !== "submit"}
            onClick={() => void save("submit")}
          >
            {rejected ? "保存并重新提交" : "保存并提交"}
          </Button>}
        </Space>
      }
    >
      {rejected && <Alert type="info" showIcon style={{ marginTop: 16 }}
        message="修改原谈款后重新提交审核，之前的驳回记录会保留"
        description={`请在${deadline ? ` ${deadline} 前` : "本次驳回后 7 天内"}重新提交；仅保存修改不会延长时限，逾期自动取消。`} />}
      {editing && editing.status !== "草稿" && <NegotiationRejectionHistory row={editing} />}
      {returned && editing?.final_review_opinion && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 16 }}
          message={`老板退回意见（${editing.final_reviewer_name ?? "老板"}）`}
          description={editing.final_review_opinion}
        />
      )}
      {otherLines.length > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 12 }}
          message={otherLines.map((line, i) => (
            <div key={i}>{line}</div>
          ))}
        />
      )}
      {missing.length > 0 && (
        <Alert
          type="error"
          showIcon
          style={{ marginTop: 12 }}
          message={`还缺：${missing.map((m) => m.label).join("、")}`}
          description={rest ?? "补齐标红的项再提交；只保存草稿不用填全。"}
        />
      )}
      {!styleId && (
        <Alert type="info" showIcon style={{ marginTop: 12 }} message={selectionPending ? "博主未选款 · 可先审批合作" : "草稿·待补款"}
          description="尚未选款时勾选“博主未选款”，先审批本份合作的账号、日期和费用；审批后补选款，推送仓库前补齐颜色尺码。独立发文和结款的多个款请分别建单。" />
      )}
      {styleId && negotiationItemsIncomplete(members, items) && (
        <Alert type="warning" showIcon style={{ marginTop: 12 }} message={ITEMS_OPTIONAL_HINT} />
      )}
      <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
        <Form.Item name="style_id" hidden><Input /></Form.Item>
        <Form.Item name="platform" label="主账号平台" extra="用于筛选主账号；双平台合作在下方选择约定发布账号。" required style={{ maxWidth: 340 }}>
          <Select options={PLATFORMS.map((p) => ({ label: p, value: p }))} onChange={() => {
            form.setFieldValue("blogger_id", undefined);
            form.setFieldValue("account_ids", undefined);
            if (!legacy) selectionChanged();
          }} />
        </Form.Item>
        <Form.Item
          name="blogger_id"
          label={SUBMIT_GATE_LABEL.blogger_id}
          extra="仅显示所选平台可合作的博主；认领规则启用后，PR 仅可选择本人已认领的博主。"
          rules={[{ required: true, message: "请选择博主" }]}
        >
          <BloggerSelect
            forNewCooperation
            onChange={() => {
              if (!legacy) form.setFieldValue("account_ids", undefined);
              selectionChanged();
            }}
            platform={platform}
            selected={
              editing ? { value: editing.blogger_id, label: editing.blogger_nickname || editing.blogger_id } : target?.prepared?.values.blogger_id ? {value: target.prepared.values.blogger_id, label: target.prepared.bloggerLabel} : null
            }
          />
        </Form.Item>
        <AccountSelection form={form} enabled={open} snapshot={editing?.account_snapshot} legacy={legacy && !selectionEdited} preserveSnapshot={!selectionEdited && !!editing?.account_snapshot}
          onSelectionChange={selectionChanged} onReference={receiveReference} onPermissions={receivePermissions} />
        <Form.Item name="selection_pending" valuePropName="checked">
          <Checkbox onChange={e => {
            if (e.target.checked) {
              form.setFieldsValue({style_id: null, goods_main_id: null, sales_platform_product_id: null, items: {}});
              form.setFieldValue("items", {});
              form.setFields([{name: "goods_main_id", errors: []}]);
              setMembersBoth([]);
            }
          }}>博主未选款</Checkbox>
        </Form.Item>
        <Form.Item name="goods_main_id" label="合作商品" extra="直接选择单品或套装；独立发文、独立结款的商品请分别建单。尚未选款可勾选上方选项。" required={false}>
          <CooperationGoodsSelect
            allowClear
            disabled={selectionPending}
            selected={
              editing?.goods_main_id
                ? {
                    value: editing.goods_main_id,
                    label: editing.cooperation_label || editing.display_short_name || editing.goods_title || "原合作商品",
                  }
                : target?.prepared?.values.goods_main_id ? {value: target.prepared.values.goods_main_id, label: target.prepared.styleLabel} : null
            }
            onChange={(id, option) => {
              form.setFieldsValue({style_id: option ? cooperationGoodsFields(option.goods).style_id : null,
                goods_main_id: id ?? null, sales_platform_product_id: undefined, items: {}});
              form.setFieldValue("items", {});
              setMembersBoth([]);
            }}
          />
        </Form.Item>
        {editing?.style_id && !editing.goods_main_id && !formGoods && !selectionPending && <Alert type="info" message={`原合作款式：${editing.style_code ?? ""} ${editing.style_name ?? ""}。保留原单品，重新选择合作商品才会变更。`} />}
        <Form.Item name="sales_platform_product_id" label={formGoods ? "销售归集链接" : undefined}
          rules={[{validator: async (_, value) => {
            if (value === undefined && salesQuery.data?.some(link => link.is_active !== false) && !defaultSalesLink(salesQuery.data)) throw new Error("请选择本份合作的销售归集链接");
          }}]}>
          <SalesLinkSelect goodsId={formGoods} disabled={selectionPending} />
        </Form.Item>
        {goodsQuery.isError && <Alert type="error" message="合作商品读取失败，请重新选择后重试" />}
        {rebuilt && (
          <Alert type="info" showIcon style={{ marginBottom: 12 }} message={GOODS_REBUILT_HINT} />
        )}
        <GoodsItemsFields form={form} members={members} legacy={null} optional />
        <Form.Item
          name="cooperation_mode"
          label={SUBMIT_GATE_LABEL.cooperation_mode}
          rules={[{ required: true, message: "请选择合作模式" }]}
          tooltip="决定样品成本与博主服务费怎么算。生成推广单后就锁定了。"
        >
          <Select
            placeholder="选择合作模式"
            options={COOPERATION_MODES.map((m) => ({ label: `${m} · ${COOPERATION_MODE_HINT[m]}`, value: m }))}
          />
        </Form.Item>
        <Space align="start" wrap style={{ display: "flex" }}>
          <Form.Item
            name="scheduled_publish_date"
            label={SUBMIT_GATE_LABEL.scheduled_publish_date}
            required
            style={{ width: 180 }}
          >
            <DatePicker
              style={{ width: "100%" }}
              disabledDate={(d) => d.isBefore(dayjs().startOf("day"))}
            />
          </Form.Item>
          <Form.Item
            name="quote_amount"
            label="博主服务费"
            tooltip="已选账号命中标价时自动带入；未设置标价则待补。明确免费请填0，置换模式保存后为0。"
            extra={!canWriteAmount ? "当前不能修改服务费，保存时保留已约定金额" : mode === "置换" ? "置换没有博主服务费，保存后置 0" : undefined}
            style={{ width: 180 }}
          >
            <InputNumber min={0} precision={2} style={{ width: "100%" }} prefix="¥" disabled={!canWriteAmount || readOnly || mode === "置换"} onChange={() => { amountManual.current = true; }} />
          </Form.Item>
        </Space>
        <RepeatCooperationFields />
        <Form.Item name="remark" label="备注">
          <Input.TextArea rows={2} placeholder="可选" />
        </Form.Item>
      </Form>
    </Modal>
  );
}
