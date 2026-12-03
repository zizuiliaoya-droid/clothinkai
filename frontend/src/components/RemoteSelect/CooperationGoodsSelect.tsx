import {useQuery} from "@tanstack/react-query";
import {getCooperationGoods, listCooperationGoods, type Goods} from "@/features/product/api";
import {goodsCooperationLabel} from "@/features/product/cooperationGoods";
import type {PickerOption} from "./mergeSelectedOption";
import {RemoteSearchSelect, type RemoteSearchSelectProps} from "./RemoteSearchSelect";

export interface CooperationGoodsOption extends PickerOption { goods: Goods }
type Props = Omit<RemoteSearchSelectProps, "fetchOptions" | "queryKeyPrefix" | "onChange"> & {
  onChange?: (id: string | undefined, option?: CooperationGoodsOption) => void;
};

async function fetchOptions(keyword?: string): Promise<CooperationGoodsOption[]> {
  const page = await listCooperationGoods({keyword, page_size: 30});
  return page.items.filter(goods => goods.items.some(item => item.is_active)).map(goods => ({
    value: goods.id, label: goodsCooperationLabel(goods), goods,
  }));
}

export function CooperationGoodsSelect({value, selected, onChange, ...props}: Props) {
  const current = useQuery({queryKey: ["goods", "cooperation-detail", value], queryFn: () => getCooperationGoods(value!), enabled: !!value});
  const chosen = current.data ? {value: current.data.id, label: goodsCooperationLabel(current.data), goods: current.data} : selected;
  return <RemoteSearchSelect {...props} value={value} selected={chosen} fetchOptions={fetchOptions}
    placeholder={props.placeholder ?? "搜索单品或套装的款号、简称"} queryKeyPrefix={["goods", "cooperation-options"]}
    renderOption={option => <span>{(option as CooperationGoodsOption).goods?.is_suit ? "[套装] " : "[单品] "}{option.label}</span>}
    onChange={(id, option) => onChange?.(id, option as CooperationGoodsOption | undefined)} />;
}
