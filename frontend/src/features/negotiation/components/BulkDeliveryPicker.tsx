import {useState} from "react";
import {Alert, Button, Select, Space, message} from "antd";
import {useQuery} from "@tanstack/react-query";
import {getCooperationGoods, listCooperationGoods} from "@/features/product/api";
import {goodsCooperationLabel} from "@/features/product/cooperationGoods";
import {useDebouncedValue} from "@/components/RemoteSelect/useDebouncedValue";
import {extractErrorMessage} from "@/services/apiClient";
import {cooperationGoodsFields} from "../negotiationForm";
import type {NegotiationSelection} from "../types";

export function BulkDeliveryPicker({ids, disabled, onAssign}: {ids: string[]; disabled: boolean;
  onAssign: (values: {id: string; selection: NegotiationSelection}[]) => void}) {
  const [choices, setChoices] = useState<{value: string; label: string}[]>([]);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const keyword = useDebouncedValue(search, 300);
  const goods = useQuery({queryKey: ["goods", "delivery-picker", keyword], queryFn: () => listCooperationGoods({page_size: 50, keyword: keyword || undefined})});
  async function assign() {
    setBusy(true);
    try {
      const selections = await Promise.all(choices.map(async (choice, index) => {
        const fields = cooperationGoodsFields(await getCooperationGoods(choice.value));
        if (!fields.style_id) throw new Error("所选商品没有启用成员");
        return {id: ids[index], selection: {style_id: fields.style_id, goods_main_id: choice.value,
          items: fields.members.map(m => ({style_id: m.style_id, sku_id: null, component_key: m.component_key}))}};
      }));
      onAssign(selections); setChoices([]);
    } catch (error) {message.error(extractErrorMessage(error));}
    finally {setBusy(false);}
  }
  return <Space direction="vertical" style={{width: "100%", marginTop: 12}}>
    <Alert type="info" message={`本批有 ${ids.length} 份已审批合作待选款，可多选商品按下方顺序配入，再逐份核对费用和尺码。`} />
    <Select mode="multiple" labelInValue aria-label="批量补选合作商品" placeholder="多选单品或套装" style={{width: "100%"}}
      value={choices} onChange={v => setChoices(v.slice(0, ids.length))} showSearch filterOption={false} onSearch={setSearch}
      disabled={disabled || busy} loading={goods.isFetching} options={[...choices, ...(goods.data?.items ?? []).filter(g => !choices.some(c => c.value === g.id)).map(g => ({value: g.id, label: goodsCooperationLabel(g)}))]} />
    <Button disabled={disabled || !choices.length} loading={busy} onClick={() => void assign()}>配入已审批合作</Button>
  </Space>;
}
