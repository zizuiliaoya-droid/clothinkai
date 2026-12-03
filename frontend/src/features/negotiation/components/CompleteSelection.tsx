import {useState} from "react";
import {Alert, Button, Select, Space, message} from "antd";
import {useMutation, useQuery} from "@tanstack/react-query";
import {StyleSelect} from "@/components/RemoteSelect/StyleSelect";
import {listGoodsForStyle} from "@/features/product/api";
import {goodsNameLabel} from "@/features/promotion/goodsLabel";
import {extractErrorMessage} from "@/services/apiClient";
import {completeNegotiationSelection, negotiationGoodsMembers} from "../api";
import type {Negotiation} from "../types";

export function CompleteSelection({row, disabled, onSelected, onBusyChange}: {
  row: Negotiation; disabled: boolean; onSelected: (row: Negotiation) => void; onBusyChange: (busy: boolean) => void;
}) {
  const [style, setStyle] = useState<string>();
  const [choice, setChoice] = useState<string>();
  const goods = useQuery({queryKey: ["goods", "by-style", style], enabled: !!style, queryFn: () => listGoodsForStyle(style!)});
  const selectedGoods = goods.data?.length === 1 ? goods.data[0].goods_main_id : choice;
  const ready = !!style && goods.isSuccess && (goods.data.length <= 1 || !!selectedGoods);
  const members = useQuery({queryKey: ["negotiation-goods-members", style, selectedGoods ?? null], enabled: ready,
    queryFn: () => negotiationGoodsMembers(style!, selectedGoods)});
  const mutation = useMutation({
    mutationFn: () => completeNegotiationSelection(row.id, {style_id: style!, ...(selectedGoods ? {goods_main_id: selectedGoods} : {})}),
    onMutate: () => onBusyChange(true),
    onSuccess: saved => {message.success("本份合作已补选款，已审费用保持不变"); onSelected(saved);},
    onError: error => message.error(extractErrorMessage(error)),
    onSettled: () => onBusyChange(false),
  });
  return <Space direction="vertical" style={{width: "100%", marginTop: 16}}>
    <Alert showIcon type="info" message="本份合作待选款" description="补选一个单品或预先绑定的套装，费用保持审批金额。独立发文、独立结款的其他款式请另建合作；颜色尺码可在推广管理补齐后推送仓库。" />
    <StyleSelect aria-label="补选款式" value={style} disabled={disabled || mutation.isPending} onChange={id => {setStyle(id); setChoice(undefined);}} style={{width: "100%"}} />
    {(goods.data?.length ?? 0) > 1 && <Select aria-label="补选商品" placeholder="选择单品或套装" value={choice} disabled={disabled || mutation.isPending} onChange={setChoice} style={{width: "100%"}}
      options={goods.data!.map(g => ({value: g.goods_main_id, label: goodsNameLabel(g)}))} />}
    {members.data && <div>本份包含：{members.data.members.map(m => m.display_short_name).join("＋")}（仍计一份合作）</div>}
    {(goods.isError || members.isError) && <Alert type="error" message="商品读取失败，请重新选择后重试" />}
    <Button loading={mutation.isPending} disabled={disabled || !ready || !members.isSuccess} onClick={() => mutation.mutate()}>确认本份选款</Button>
  </Space>;
}
