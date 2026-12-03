import {useState} from "react";
import {Alert, Button, Space, message} from "antd";
import {useMutation, useQuery} from "@tanstack/react-query";
import {CooperationGoodsSelect} from "@/components/RemoteSelect/CooperationGoodsSelect";
import {SalesLinkSelect} from "@/components/RemoteSelect/SalesLinkSelect";
import {getCooperationGoods, getGoodsSalesLinks} from "@/features/product/api";
import {defaultSalesLink} from "@/features/product/cooperationGoods";
import {extractErrorMessage} from "@/services/apiClient";
import {completeNegotiationSelection} from "../api";
import {cooperationGoodsFields} from "../negotiationForm";
import type {Negotiation} from "../types";

export function CompleteSelection({row, disabled, onSelected, onBusyChange}: {
  row: Negotiation; disabled: boolean; onSelected: (row: Negotiation) => void; onBusyChange: (busy: boolean) => void;
}) {
  const [choice, setChoice] = useState<string>();
  const [salesLink, setSalesLink] = useState<string>();
  const goods = useQuery({queryKey: ["goods", "cooperation-detail", choice], enabled: !!choice, queryFn: () => getCooperationGoods(choice!)});
  const sales = useQuery({queryKey: ["goods", "sales-links", choice], enabled: !!choice, queryFn: () => getGoodsSalesLinks(choice!)});
  const fields = goods.data ? cooperationGoodsFields(goods.data) : null;
  const selectedSales = salesLink ?? defaultSalesLink(sales.data ?? []);
  const ready = !!fields?.style_id && sales.isSuccess && (!sales.data.some(link => link.is_active !== false) || !!selectedSales);
  const mutation = useMutation({
    mutationFn: () => completeNegotiationSelection(row.id, {style_id: fields!.style_id!, goods_main_id: choice,
      ...(selectedSales ? {sales_platform_product_id: selectedSales} : {})}),
    onMutate: () => onBusyChange(true),
    onSuccess: saved => {message.success("本份合作已补选款，已审费用保持不变"); onSelected(saved);},
    onError: error => message.error(extractErrorMessage(error)),
    onSettled: () => onBusyChange(false),
  });
  return <Space direction="vertical" style={{width: "100%", marginTop: 16}}>
    <Alert showIcon type="info" message="本份合作待选款" description="补选一个单品或预先绑定的套装，费用保持审批金额。独立发文、独立结款的其他款式请另建合作；颜色尺码可在推广管理补齐后推送仓库。" />
    <CooperationGoodsSelect aria-label="补选合作商品" value={choice} disabled={disabled || mutation.isPending}
      onChange={id => {setChoice(id); setSalesLink(undefined);}} style={{width: "100%"}} />
    <SalesLinkSelect goodsId={choice} value={salesLink} onChange={setSalesLink} disabled={disabled || mutation.isPending} />
    {fields && <div>本份包含：{fields.members.map(m => m.display_short_name).join("＋")}（仍计一份合作）</div>}
    {(goods.isError || sales.isError) && <Alert type="error" message="商品读取失败，请重新选择后重试" />}
    <Button loading={mutation.isPending} disabled={disabled || !ready} onClick={() => mutation.mutate()}>确认本份选款</Button>
  </Space>;
}
