import {Form, Input, Select, type FormInstance} from "antd";
import {useQuery} from "@tanstack/react-query";
import {listSkusByStyle} from "@/features/product/api";

/** An explicit slot keeps the upstream style/SKU codes intact. */
export function ComponentSkuFields({form, index}: {form: FormInstance; index: number}) {
  const styleId = Form.useWatch(["items", index, "style_id"], form) as string | undefined;
  const name = Form.useWatch(["items", index, "component_key"], form) as string | undefined;
  const skus = useQuery({queryKey: ["skus-by-style", styleId], enabled: !!styleId && !!name?.trim(),
    queryFn: () => listSkusByStyle(styleId!)});
  return <>
    <Form.Item name={[index, "component_key"]} style={{width: 160}}>
      <Input aria-label={`第${index + 1}件部件名称`} placeholder="同款分件选填，如上衣" maxLength={64} />
    </Form.Item>
    {name?.trim() && <Form.Item name={[index, "allowed_sku_ids"]} style={{width: 320, maxWidth: "calc(100vw - 96px)"}}
      rules={[{required: true, message: "请勾选本件可选的规格"}]}>
      <Select mode="multiple" aria-label={`${name}可选规格`} placeholder="只勾选本件的颜色/尺码" loading={skus.isFetching}
        optionFilterProp="label" options={(skus.data ?? []).map(s => ({value: s.id, label: `${s.color} / ${s.size} · ${s.sku_code}`}))}
        notFoundContent={skus.isError ? "规格加载失败，请重试" : "该款暂无规格"} />
    </Form.Item>}
  </>;
}
