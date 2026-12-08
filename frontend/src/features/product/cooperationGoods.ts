import type {Goods, GoodsSalesLink} from "./api";

export function goodsCooperationLabel(goods: Goods): string {
  const members = goods.items.filter(item => item.is_active);
  if (!goods.is_suit) {
    const item = members[0];
    return `${item?.style_code ?? ""} ${goods.short_name || item?.style_short_name || item?.style_name || goods.goods_title}`.trim();
  }
  return `（${members.map(item => `${item.style_code ?? ""} ${item.component_key || item.style_short_name || item.style_name || ""}`.trim()).join(" & ")}）`;
}

export function defaultSalesLink(links: readonly GoodsSalesLink[]): string | undefined {
  links = links.filter(link => link.is_active !== false);
  const configured = links.find(link => link.is_default);
  if (configured) return configured.id;
  const targets = new Set(links.map(link => `${link.goods_main_id}/${link.channel}`));
  if (targets.size !== 1) return undefined;
  return links.find(link => link.platform === "千牛")?.id ?? links[0]?.id;
}
