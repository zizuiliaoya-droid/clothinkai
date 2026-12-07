# ruff: noqa: S608 -- alias is an internal SQL identifier, never request input.
"""广告事实唯一归属：精确万相台绑定优先，商品主体才可回落同 ID 千牛。"""


def ad_goods_join(alias: str = "mapped_a") -> str:
    """输入为内部别名，ad_daily 固定为 a；不改写已有非空 FK。"""
    return f"""JOIN LATERAL (
      SELECT link.goods_main_id, link.channel
      FROM platform_product link
      WHERE link.tenant_id=a.tenant_id AND link.is_active
        AND link.goods_main_id IS NOT NULL
        AND (
          (link.platform='万相台' AND (
            (a.platform_product_id IS NOT NULL AND link.id=a.platform_product_id)
            OR (a.platform_product_id IS NULL AND link.platform_id=a.platform_id_snapshot)))
          OR (a.platform_product_id IS NULL AND a.extra->>'主体类型'='商品'
            AND link.platform='千牛' AND link.platform_id=a.platform_id_snapshot
            AND NOT EXISTS (SELECT 1 FROM platform_product wx
              WHERE wx.tenant_id=a.tenant_id AND wx.platform='万相台'
                AND wx.platform_id=a.platform_id_snapshot)
            AND (SELECT COUNT(*) FROM platform_product qn
              WHERE qn.tenant_id=a.tenant_id AND qn.platform='千牛'
                AND qn.platform_id=a.platform_id_snapshot AND qn.is_active
                AND qn.goods_main_id IS NOT NULL)=1)
        )
    ) {alias} ON true"""
