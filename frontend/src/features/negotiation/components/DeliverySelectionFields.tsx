import {itemIdentity} from "@/features/promotion/components/goodsItemsForm";
import {useEffect, useMemo} from "react";
import {Alert, Checkbox, Input, Select, Space, Typography} from "antd";
import {useQueries, useQuery} from "@tanstack/react-query";
import {CooperationGoodsSelect} from "@/components/RemoteSelect/CooperationGoodsSelect";
import {getCooperationGoods, listSkusByStyle} from "@/features/product/api";
import {colorSizeLabel} from "@/features/promotion/shipDisplay";
import type {Negotiation, NegotiationSelection} from "../types";

export function initialDeliverySelection(row: Negotiation): NegotiationSelection | undefined {
  if (row.selection_pending || !row.style_id) return undefined;
  return {style_id: row.style_id, goods_main_id: row.goods_main_id,
    items: (row.items ?? []).map(i => ({style_id: i.style_id, sku_id: i.sku_id, component_key: i.component_key}))};
}

export function deliveryMissing(value?: NegotiationSelection): string | null {
  if (!value?.style_id) return "请选择本份合作商品";
  if (!value.items.length || value.items.some(i => !i.sku_id)) return "请补齐每件衣服的颜色尺码";
  return null;
}

/** One approved cooperation, with every actual garment's SKU; no sales-ID input. */
export function DeliverySelectionFields({row, value, onChange, disabled, showMissing}: {
  row: Negotiation; value?: NegotiationSelection; onChange: (value: NegotiationSelection) => void; disabled?: boolean; showMissing?: boolean;
}) {
  const goodsId = value?.goods_main_id ?? (row.selection_pending ? undefined : row.goods_main_id);
  const goods = useQuery({queryKey: ["goods", "cooperation-detail", goodsId], enabled: !!goodsId,
    queryFn: () => getCooperationGoods(goodsId!)});
  const members = useMemo(() => goods.data ? goods.data.items.filter(i => i.is_active).map(i => ({
    id: i.style_id, component_key: i.component_key, allowed_sku_ids: i.allowed_sku_ids, label: `${i.style_code || ""} ${i.component_key || i.style_short_name || i.style_name || "款式"}`.trim(),
  })) : row.selection_pending ? [] : (row.items?.length ? row.items.map(i => ({id: i.style_id, component_key: i.component_key, allowed_sku_ids: i.allowed_sku_ids,
    label: `${i.style_code || ""} ${i.component_key || i.display_short_name || i.goods_title || "款式"}`.trim()})) : row.style_id ? [{id: row.style_id, component_key: "", allowed_sku_ids: [] as string[], label: row.cooperation_label || row.style_name || "款式"}] : []), [goods.data, row]);
  useEffect(() => {
    if (disabled || !members.length || (goodsId && !goods.isSuccess)) return;
    const ids = new Set(value?.items.map(itemIdentity));
    if (value?.style_id && members.length === ids.size && members.every(m => ids.has(itemIdentity({style_id: m.id, component_key: m.component_key})))) return;
    onChange({style_id: row.selection_pending ? members[0].id : row.style_id!, goods_main_id: goodsId ?? null,
      items: members.map(m => ({style_id: m.id, component_key: m.component_key, sku_id: value?.items.find(i => i.style_id === m.id && (i.component_key || "") === (m.component_key || ""))?.sku_id ?? null}))});
  }, [members, goodsId, goods.isSuccess, disabled, row.selection_pending, row.style_id, value, onChange]);
  const styleIds = [...new Set(members.map(m => m.id))];
  const skus = useQueries({queries: styleIds.map(id => ({queryKey: ["skus-by-style", id], queryFn: () => listSkusByStyle(id), staleTime: 60_000}))});
  return <Space direction="vertical" style={{width: "100%"}}>
    {row.selection_pending ? <>
      <Typography.Text>本份合作商品（单品或预设套装）</Typography.Text>
      <CooperationGoodsSelect aria-label="补选合作商品" value={goodsId ?? undefined} disabled={disabled}
        onChange={id => onChange({style_id: "", goods_main_id: id ?? null, items: []})} style={{width: "100%"}} />
    </> : <Typography.Text>合作商品：{row.cooperation_label || row.display_short_name || row.style_name || "原审批商品"}</Typography.Text>}
    {goods.isError && <Alert type="error" message="商品读取失败，请重新打开或重试" />}
    {members.map((m) => <label key={itemIdentity({style_id: m.id, component_key: m.component_key})} style={{display: "block", width: "100%"}}>
      <div>{m.label} · 颜色尺码</div>
      <Select aria-label={`${m.label} 颜色尺码`} placeholder="选择颜色 / 尺码" showSearch optionFilterProp="label" allowClear
        status={showMissing && !value?.items.find(i => i.style_id === m.id && (i.component_key || "") === (m.component_key || ""))?.sku_id ? "error" : undefined}
        value={value?.items.find(i => i.style_id === m.id && (i.component_key || "") === (m.component_key || ""))?.sku_id ?? undefined} disabled={disabled || !value?.style_id}
        loading={skus[styleIds.indexOf(m.id)].isLoading} style={{width: "100%"}}
        options={(skus[styleIds.indexOf(m.id)].data ?? []).filter(s => !m.allowed_sku_ids?.length || m.allowed_sku_ids.includes(s.id)).map(s => ({value: s.id, label: colorSizeLabel(s.color, s.size)}))}
        notFoundContent={skus[styleIds.indexOf(m.id)].isError ? "颜色尺码读取失败" : "该款暂无颜色尺码，请在商品款式维护"}
        onChange={skuId => value && onChange({...value, items: value.items.map(i => i.style_id === m.id && (i.component_key || "") === (m.component_key || "") ? {...i, sku_id: skuId ?? null} : i)})} />
      {showMissing && !value?.items.find(i => i.style_id === m.id && (i.component_key || "") === (m.component_key || ""))?.sku_id && <Typography.Text type="danger">请补齐 {m.label} 的颜色尺码</Typography.Text>}
    </label>)}
    {value?.style_id && <>
      <Checkbox disabled={disabled} checked={value.repeat_reason != null} onChange={e => onChange({...value, repeat_reason: e.target.checked ? "" : undefined})}>已完结历史的再次合作</Checkbox>
      {value.repeat_reason != null && <Input.TextArea aria-label="再次合作说明" maxLength={1000} placeholder="填写本轮再次合作说明" value={value.repeat_reason} disabled={disabled} onChange={e => onChange({...value, repeat_reason: e.target.value})} />}
    </>}
    <Typography.Text type="secondary">由对接 PR 补齐后生成推广单，主管核对后推送仓库。套装每件衣服分别选尺码；本份已审批费用保持不变。</Typography.Text>
  </Space>;
}
