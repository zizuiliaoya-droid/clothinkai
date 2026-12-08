// 谈款新建 / 编辑弹窗的纯函数（流程线设计 8.3）：成员行、请求体、换商品重建、提交前自查、missing → 字段。vitest 测。
// 表单值形如 { blogger_id, style_id, goods_main_id, cooperation_mode, platform, scheduled_publish_date: Dayjs,
// quote_amount: number, remark, items: { [style_id]: sku_id } }；明细一行一个成员款式（同推广单 goodsItemsForm）。
// 保存草稿不卡缺项，提交卡款式等必填项；颜色尺码只提示，推送仓库前补齐。

import dayjs, { type Dayjs } from "dayjs";
import type { GateMissingItem } from "@/features/flow/keys";
import {
  missingToFields,
  type FormFieldName,
  type MissingToFieldsResult,
} from "@/features/flow/missingToFields";
import { itemFieldName, itemIdentity, type ItemValues } from "@/features/promotion/components/goodsItemsForm";
import type { GoodsMember } from "@/features/promotion/types";
import type { Goods } from "@/features/product/api";
import type {
  CooperationMode,
  Negotiation,
  NegotiationCreate,
  NegotiationItemIn,
} from "./types";

export interface NegotiationFormValues {
  repeat_cooperation?: boolean;
  repeat_reason?: string | null;
  selection_pending?: boolean;
  account_ids?: string[];
  blogger_id?: string | null;
  style_id?: string | null;
  goods_main_id?: string | null;
  sales_platform_product_id?: string | null;
  cooperation_mode?: CooperationMode | null;
  platform?: string | null;
  scheduled_publish_date?: Dayjs | null;
  quote_amount?: number | null;
  remark?: string | null;
  items?: ItemValues;
}

/** 提交卡点（后端 SUBMIT_GATES，键 = 表单字段名，文案相同）。服务费不在前端查：不填取博主档案报价。 */
export const SUBMIT_GATE_LABEL = {
  blogger_id: "博主",
  style_id: "款式",
  cooperation_mode: "合作模式",
  platform: "平台",
  scheduled_publish_date: "约定发布时间",
  quote_amount: "服务费",
} as const;

export const GOODS_REBUILT_HINT = "已按新商品重建颜色尺码，请重新选择";
export const ITEMS_OPTIONAL_HINT = "颜色尺码未选，推送仓库前补齐即可";

export function negotiationItemsIncomplete(
  members: readonly GoodsMember[],
  items: ItemValues | undefined
): boolean {
  return !members.length || members.some((m) => !items?.[itemIdentity(m)]);
}

/** 已有谈款的成员行 = 明细的款式（按明细顺序）。存量草稿没有明细时为空，弹窗再按款式调 goods-members。 */
export function membersFromItems(row: Pick<Negotiation, "items">): GoodsMember[] {
  return (row.items ?? []).map((i) => ({
    style_id: i.style_id,
    ...(i.component_key ? {component_key: i.component_key} : {}),
    display_short_name: i.display_short_name,
    goods_title: i.goods_title,
  }));
}

/** 编辑弹窗的初值。 */
export function negotiationFormInitial(
  row: Pick<
    Negotiation,
    | "account_snapshot"
    | "selection_pending"
    | "blogger_id"
    | "style_id"
    | "goods_main_id"
    | "sales_platform_product_id"
    | "cooperation_mode"
    | "platform"
    | "scheduled_publish_date"
    | "quote_amount"
    | "remark"
    | "items"
  >
): NegotiationFormValues {
  const items: ItemValues = {};
  for (const i of row.items ?? []) {
    if (i.sku_id) items[itemIdentity(i)] = i.sku_id;
  }
  return {
    selection_pending: row.selection_pending ?? false,
    account_ids: row.account_snapshot?.accounts.map(a => a.account_id),
    blogger_id: row.blogger_id,
    style_id: row.style_id,
    goods_main_id: row.goods_main_id,
    sales_platform_product_id: row.sales_platform_product_id,
    cooperation_mode: row.cooperation_mode,
    platform: row.platform,
    scheduled_publish_date: row.scheduled_publish_date ? dayjs(row.scheduled_publish_date) : null,
    quote_amount: row.quote_amount != null ? Number(row.quote_amount) : null,
    remark: row.remark,
    items,
  };
}

/** 按成员顺序组明细：每个成员一行，没选的 sku 给 null（草稿可空）。 */
export function negotiationItemsPayload(
  members: readonly GoodsMember[],
  values: ItemValues | undefined
): NegotiationItemIn[] {
  return members.map((m) => ({ style_id: m.style_id, sku_id: values?.[itemIdentity(m)] || null, ...(m.component_key ? {component_key: m.component_key} : {}) }));
}

/**
 * 新建 / 编辑共用的请求体（NegotiationUpdate 是它的子集）。
 * 合作商品按本次明确选择提交；编辑无商品归属的旧单保持 null，不再按款式反推套装。
 */
export function negotiationPayload(
  values: NegotiationFormValues,
  members: readonly GoodsMember[]
): NegotiationCreate {
  const payload: NegotiationCreate = {
    ...(values.repeat_cooperation && values.repeat_reason?.trim() ? {repeat_reason: values.repeat_reason.trim()} : {}),
    blogger_id: values.blogger_id ?? "",
    selection_pending: values.selection_pending ?? false,
    style_id: values.selection_pending ? null : values.style_id || null,
    cooperation_mode: values.cooperation_mode as CooperationMode,
    platform: values.platform || undefined,
    scheduled_publish_date: values.scheduled_publish_date
      ? values.scheduled_publish_date.format("YYYY-MM-DD")
      : null,
    quote_amount: values.quote_amount != null ? String(values.quote_amount) : null,
    remark: values.remark?.trim() || null,
  };
  if (values.account_ids?.length) payload.account_ids = values.account_ids;
  if (!payload.style_id) {
    payload.goods_main_id = null;
    payload.sales_platform_product_id = null;
    payload.items = [];
  } else {
    payload.goods_main_id = values.goods_main_id ?? null;
    if (values.sales_platform_product_id !== undefined) payload.sales_platform_product_id = values.sales_platform_product_id;
    if (members.length) payload.items = negotiationItemsPayload(members, values.items);
  }
  return payload;
}

/** 一个合作商品是一份合作；套装所有启用成员都进入本份明细。 */
export function cooperationGoodsFields(goods: Goods): {style_id: string | null; goods_main_id: string; members: GoodsMember[]} {
  const active = goods.items.filter(item => item.is_active);
  return {style_id: active[0]?.style_id ?? null, goods_main_id: goods.id,
    members: active.map(item => ({style_id: item.style_id, component_key: item.component_key, allowed_sku_ids: item.allowed_sku_ids,
      display_short_name: item.style_short_name || item.style_name || item.style_code || "款式",
      goods_title: item.style_name ?? ""}))};
}

function sameStyles(a: readonly GoodsMember[], b: readonly GoodsMember[]): boolean {
  if (a.length !== b.length) return false;
  const ids = new Set(a.map(itemIdentity));
  return b.every((m) => ids.has(itemIdentity(m)));
}

/**
 * 换款式 / 商品后拿到新成员：款式集合没变就保留已选；变了整组清空，rebuilt = true（弹窗提示 GOODS_REBUILT_HINT）。
 * 之前还没有成员（刚选第一个商品）不算重建。
 */
export function rebuildOnGoodsChange(
  prev: readonly GoodsMember[],
  next: readonly GoodsMember[],
  values: ItemValues | undefined
): { items: ItemValues; rebuilt: boolean } {
  if (sameStyles(prev, next)) return { items: { ...(values ?? {}) }, rebuilt: false };
  return { items: {}, rebuilt: prev.length > 0 };
}

/** 提交前自查（保存草稿不调）：缺的项按后端卡点的键与顺序给出，交给 missingFieldsFor 标红。 */
export function negotiationSubmitMissing(
  values: NegotiationFormValues
): GateMissingItem[] {
  const missing: GateMissingItem[] = [];
  const add = (key: keyof typeof SUBMIT_GATE_LABEL) =>
    missing.push({ key, label: SUBMIT_GATE_LABEL[key] });
  if (!values.blogger_id) add("blogger_id");
  if (!values.style_id && !values.selection_pending) add("style_id");
  if (!values.cooperation_mode) add("cooperation_mode");
  if (!values.platform) add("platform");
  if (!values.scheduled_publish_date) add("scheduled_publish_date");
  return missing;
}

const FIELD_OF: Partial<Record<string, FormFieldName>> = {
  blogger_id: "blogger_id",
  style_id: "goods_main_id",
  cooperation_mode: "cooperation_mode",
  platform: "platform",
  scheduled_publish_date: "scheduled_publish_date",
  quote_amount: "quote_amount",
};

/**
 * missing（前端自查或后端 422）→ `form.setFields` 的字段与顶部「缺：…」。
 * 颜色尺码标在没选的成员行；每行都选了还报缺（sku 已删或成员变了）就标全部行；还没有成员行就进「缺：…」。
 */
export function missingFieldsFor(
  missing: readonly GateMissingItem[],
  members: readonly GoodsMember[],
  items: ItemValues | undefined
): MissingToFieldsResult {
  const other = missing.filter((m) => m.key !== "goods_items");
  const result = missingToFields(other, FIELD_OF);
  const goods = missing.find((m) => m.key === "goods_items");
  if (!goods) return result;
  if (!members.length) {
    const rest = result.rest ? `${result.rest}、${goods.label}` : `缺：${goods.label}`;
    return { fields: result.fields, rest };
  }
  const empty = members.filter((m) => !items?.[itemIdentity(m)]);
  const rows = empty.length ? empty : members;
  return {
    fields: [
      ...result.fields,
      ...rows.map((m) => ({ name: itemFieldName(m.style_id, m.component_key), errors: ["必填"] })),
    ],
    rest: result.rest,
  };
}
