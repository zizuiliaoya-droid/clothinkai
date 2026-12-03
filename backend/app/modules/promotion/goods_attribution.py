"""实际合作商品与销售费用归集分别表达，避免共享销售链接改变发货身份。"""

PROMO_GOODS_LATERAL = """
LEFT JOIN LATERAL (
  SELECT gi.goods_main_id
  FROM goods_style_item gi
  JOIN goods_main gg ON gg.id = gi.goods_main_id
  WHERE gi.style_id = p.style_id AND gi.is_active = true
    AND gi.tenant_id = p.tenant_id AND gg.tenant_id = p.tenant_id
    AND gg.is_suit = false AND gg.created_at <= p.created_at
  ORDER BY gg.goods_code
  LIMIT 1
) owner ON p.goods_main_id IS NULL"""

PROMO_GOODS_ID = "COALESCE(p.goods_main_id, owner.goods_main_id)"

PROMO_SALES_JOIN = (
    PROMO_GOODS_LATERAL
    + """
LEFT JOIN platform_product sales_link
  ON sales_link.id = p.sales_platform_product_id AND sales_link.tenant_id = p.tenant_id
"""
)
# 停用链接不消除已发生的合作费用，与旧单已存费用保持一致。
PROMO_SALES_ID = f"COALESCE(sales_link.goods_main_id, {PROMO_GOODS_ID})"
PROMO_SALES_CHANNEL = "COALESCE(sales_link.channel, '普通')"
