import {describe, expect, it} from "vitest";
import {defaultSalesLink, goodsCooperationLabel} from "./cooperationGoods";
import type {Goods, GoodsSalesLink} from "./api";

const members = [
  {id: "1", style_id: "a", style_code: "2025920", style_name: "小花罩衫完整商品名称", style_short_name: "小花罩衫", is_active: true, sort_order: 0, single_goods_cost: "30"},
  {id: "2", style_id: "b", style_code: "A001", style_name: "测试商品", style_short_name: null, is_active: true, sort_order: 1, single_goods_cost: "100"},
];
const unit = {id: "a", goods_title: "完整商品标题", short_name: "单品简称", is_suit: false, items: members.slice(0,1)} as Goods;
describe("合作选择与销售链接", () => {
  it("单品显示真实款号和商品简称，套装各成员使用自己的简称", () => {
    expect(goodsCooperationLabel(unit)).toBe("2025920 单品简称");
    expect(goodsCooperationLabel({...unit, is_suit: true, short_name: "套装总名", items: members})).toBe("（2025920 小花罩衫 & A001 测试商品）");
  });
  it("同一销售归属的千牛/万相台自动归集一次，不用数字ID猜跨来源关系", () => {
    const links: GoodsSalesLink[] = [
      {id: "ad", platform: "万相台", platform_id: "AD-99", channel: "普通", goods_main_id: "a", title: null},
      {id: "qn", platform: "千牛", platform_id: "QN-88", channel: "普通", goods_main_id: "a", title: null},
    ];
    expect(defaultSalesLink(links)).toBe("qn");
    expect(defaultSalesLink([...links, {...links[0], id: "other", goods_main_id: "b"}])).toBeUndefined();
    expect(defaultSalesLink([...links, {...links[0], id: "live", channel: "直播"}])).toBeUndefined();
    expect(defaultSalesLink([...links, {...links[0], id: "live", channel: "直播", is_default: true}])).toBe("live");
    expect(defaultSalesLink([...links, {...links[0], id: "live", channel: "直播", is_default: true, is_active: false}])).toBe("qn");
  });
});
