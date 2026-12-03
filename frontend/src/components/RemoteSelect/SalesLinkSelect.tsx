import {useEffect} from "react";
import {Alert, Select, Space, Typography} from "antd";
import {useQuery} from "@tanstack/react-query";
import {getGoodsSalesLinks} from "@/features/product/api";
import {defaultSalesLink} from "@/features/product/cooperationGoods";

export function SalesLinkSelect({goodsId, value, onChange, disabled, id}: {
  goodsId?: string | null; value?: string | null; onChange?: (value: string | undefined) => void;
  disabled?: boolean; id?: string;
}) {
  const query = useQuery({queryKey: ["goods", "sales-links", goodsId],
    queryFn: () => getGoodsSalesLinks(goodsId!), enabled: !!goodsId});
  const links = query.data ?? [];
  const automatic = defaultSalesLink(links);
  useEffect(() => {
    if (value === undefined && automatic) onChange?.(automatic);
  }, [value, automatic, onChange]);
  if (!goodsId) return null;
  if (query.isError) return <Alert type="error" message="销售链接读取失败，请重新选择商品后重试" />;
  if (query.isSuccess && !value && !links.some(link => link.is_active !== false)) return <Typography.Text type="secondary">该合作商品暂无启用的销售链接；合作费用仍单独记录。</Typography.Text>;
  return <Space direction="vertical" style={{width: "100%"}}>
    <Select id={id} aria-label="销售归集链接" style={{width: "100%"}} value={value ?? undefined}
      onChange={onChange} disabled={disabled || query.isLoading} loading={query.isLoading}
      placeholder="选择本份合作的销售归集链接" options={links.map(link => ({
        value: link.id, disabled: link.is_active === false,
        label: `${link.platform} ${link.platform_id} · ${link.channel}${link.title ? ` · ${link.title}` : ""}${link.is_active === false ? "（已停用，原单保留）" : ""}`,
      }))} />
    <Typography.Text type="secondary">同一销售链接的收入只统计一次；此选择不改变发货款式。{links.length > 1 && !automatic ? "本商品有多个核算目标，请选本次合作对应的链接。" : ""}</Typography.Text>
  </Space>;
}
