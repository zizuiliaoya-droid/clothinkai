import dayjs from "dayjs";
import { describe, expect, it } from "vitest";
import type { GoodsMember } from "@/features/promotion/types";
import {
  GOODS_REBUILT_HINT,
  membersFromItems,
  missingFieldsFor,
  negotiationFormInitial,
  negotiationItemsIncomplete,
  negotiationItemsPayload,
  negotiationPayload,
  negotiationSubmitMissing,
  rebuildOnGoodsChange,
  SUBMIT_GATE_LABEL,
  type NegotiationFormValues,
} from "./negotiationForm";
import type { Negotiation, NegotiationItem } from "./types";

const top: GoodsMember = { style_id: "top", display_short_name: "上衣", goods_title: "条纹上衣" };
const pants: GoodsMember = { style_id: "pants", display_short_name: "阔腿裤", goods_title: "高腰阔腿裤" };
const skirt: GoodsMember = { style_id: "skirt", display_short_name: "短裙", goods_title: "飞狐短裙" };

function item(style_id: string, sku_id: string | null): NegotiationItem {
  return {
    id: `i-${style_id}`,
    style_id,
    style_code: `CODE-${style_id}`,
    display_short_name: style_id === "top" ? "上衣" : "阔腿裤",
    goods_title: style_id === "top" ? "条纹上衣" : "高腰阔腿裤",
    sku_id,
    color: sku_id ? "黑色" : null,
    size: sku_id ? "M" : null,
    style_main_image_url: null,
  };
}

const row: Pick<
  Negotiation,
  | "blogger_id"
  | "style_id"
  | "goods_main_id"
  | "cooperation_mode"
  | "platform"
  | "scheduled_publish_date"
  | "quote_amount"
  | "remark"
  | "items"
> = {
  blogger_id: "b1",
  style_id: "top",
  goods_main_id: "g1",
  cooperation_mode: "寄拍",
  platform: "抖音",
  scheduled_publish_date: "2026-10-20",
  quote_amount: "1200.00",
  remark: "带货",
  items: [item("top", "k1"), item("pants", null)],
};

const full: NegotiationFormValues = {
  blogger_id: "b1",
  style_id: "top",
  goods_main_id: "g1",
  cooperation_mode: "寄拍",
  platform: "小红书",
  scheduled_publish_date: dayjs("2026-10-20"),
  quote_amount: 800,
  remark: "  ",
  items: { top: "k1", pants: "k2" },
};

describe("membersFromItems / negotiationFormInitial", () => {
  it("成员 = 明细的款式（按明细顺序），不带编码", () => {
    expect(membersFromItems(row)).toEqual([top, pants]);
    expect(JSON.stringify(membersFromItems(row))).not.toContain("CODE-");
    expect(membersFromItems({ items: [] })).toEqual([]);
  });

  it("编辑初值：日期转 Dayjs、服务费转数字、只回填选了的 sku", () => {
    const v = negotiationFormInitial(row);
    expect(v.scheduled_publish_date?.format("YYYY-MM-DD")).toBe("2026-10-20");
    expect(v.quote_amount).toBe(1200);
    expect(v.items).toEqual({ top: "k1" });
    expect(v).toMatchObject({ blogger_id: "b1", style_id: "top", goods_main_id: "g1", platform: "抖音", remark: "带货" });
  });

  it("没有日期 / 服务费时给 null", () => {
    const v = negotiationFormInitial({ ...row, scheduled_publish_date: null, quote_amount: null, items: [] });
    expect(v.scheduled_publish_date).toBeNull();
    expect(v.quote_amount).toBeNull();
    expect(v.items).toEqual({});
  });
});

describe("negotiationItemsPayload / negotiationPayload", () => {
  it("具体账号集合独立于平台，主账号继续使用blogger_id，零金额不丢失", () => {
    const payload = negotiationPayload({...full, blogger_id: "b2", account_ids: ["b1", "b2"], quote_amount: 0}, [top]);
    expect(payload).toMatchObject({blogger_id: "b2", account_ids: ["b1", "b2"], quote_amount: "0"});
    expect(negotiationPayload(full, []).account_ids).toBeUndefined();
  });
  it("无款草稿传真实null和空明细，不带之前选择的商品及SKU", () => {
    const payload = negotiationPayload({ ...full, style_id: null, quote_amount: null }, [top, pants]);
    expect(payload).toMatchObject({ style_id: null, goods_main_id: null, items: [], quote_amount: null });
    expect(negotiationPayload({ ...full, style_id: undefined, quote_amount: 0 }, []).quote_amount).toBe("0");
  });

  it("每个成员一行、按成员顺序，没选的 sku = null", () => {
    expect(negotiationItemsPayload([top, pants], { pants: "k2" })).toEqual([
      { style_id: "top", sku_id: null },
      { style_id: "pants", sku_id: "k2" },
    ]);
    expect(negotiationItemsPayload([top], undefined)).toEqual([{ style_id: "top", sku_id: null }]);
  });

  it("组请求体：日期 YYYY-MM-DD、服务费字符串、备注去空白后空 = null、带明细", () => {
    expect(negotiationPayload(full, [top, pants])).toEqual({
      blogger_id: "b1",
      selection_pending: false,
      style_id: "top",
      goods_main_id: "g1",
      cooperation_mode: "寄拍",
      platform: "小红书",
      scheduled_publish_date: "2026-10-20",
      quote_amount: "800",
      remark: null,
      items: [
        { style_id: "top", sku_id: "k1" },
        { style_id: "pants", sku_id: "k2" },
      ],
    });
  });

  it("无商品归属旧单保留null，不从款式反推新套装；服务费0照传", () => {
    const p = negotiationPayload(
      { ...full, goods_main_id: null, quote_amount: 0, scheduled_publish_date: null },
      []
    );
    expect(p.goods_main_id).toBeNull();
    expect(p).not.toHaveProperty("items");
    expect(p.quote_amount).toBe("0");
    expect(p.scheduled_publish_date).toBeNull();
  });
  it("编辑保留原销售链接或明确无链接，换商品未选择时交后端唯一归集", () => {
    for (const sales_platform_product_id of ["pp-old", null]) {
      const initial = negotiationFormInitial({...row, sales_platform_product_id});
      expect(negotiationPayload(initial, [top]).sales_platform_product_id).toBe(sales_platform_product_id);
    }
    expect(negotiationPayload({...full, sales_platform_product_id: undefined}, [top])).not.toHaveProperty("sales_platform_product_id");
    expect(negotiationPayload({...full, selection_pending: true, sales_platform_product_id: "pp-old"}, [top]).sales_platform_product_id).toBeNull();
  });
});

describe("rebuildOnGoodsChange", () => {
  it("款式集合没变（顺序无关）→ 保留已选", () => {
    expect(rebuildOnGoodsChange([top, pants], [pants, top], { top: "k1" })).toEqual({
      items: { top: "k1" },
      rebuilt: false,
    });
  });

  it("换了商品 → 整组清空并提示重建", () => {
    expect(rebuildOnGoodsChange([top, pants], [top, skirt], { top: "k1", pants: "k2" })).toEqual({
      items: {},
      rebuilt: true,
    });
    expect(rebuildOnGoodsChange([top, pants], [top], { top: "k1" })).toEqual({ items: {}, rebuilt: true });
    expect(GOODS_REBUILT_HINT).toBe("已按新商品重建颜色尺码，请重新选择");
  });

  it("第一次拿到成员不算重建", () => {
    expect(rebuildOnGoodsChange([], [top], undefined)).toEqual({ items: {}, rebuilt: false });
  });
});

describe("negotiationSubmitMissing", () => {
  it("明确未选款可提交，不把普通空款草稿视作已约定后补；请求不残留旧SKU", () => {
    const values = {...full, style_id: null, selection_pending: true};
    expect(negotiationSubmitMissing(values)).toEqual([]);
    expect(negotiationSubmitMissing({...values, selection_pending: false}).map(m => m.key)).toEqual(["style_id"]);
    expect(negotiationPayload({...full, selection_pending: true}, [top, pants])).toMatchObject({style_id: null, selection_pending: true, goods_main_id: null, items: []});
  });
  it("填齐 → 无缺项", () => {
    expect(negotiationSubmitMissing(full)).toEqual([]);
  });

  it("全空 → 按后端卡点顺序报 5 项（服务费交后端），文案同后端", () => {
    const missing = negotiationSubmitMissing({});
    expect(missing.map((m) => m.key)).toEqual([
      "blogger_id",
      "style_id",
      "cooperation_mode",
      "platform",
      "scheduled_publish_date",
    ]);
    for (const m of missing) expect(m.label).toBe(SUBMIT_GATE_LABEL[m.key as keyof typeof SUBMIT_GATE_LABEL]);
  });

  it("未选或套装少选一个成员仅提示，不作为提交缺项", () => {
    for (const items of [undefined, {}, { top: "k1" }]) {
      expect(negotiationSubmitMissing({ ...full, items })).toEqual([]);
      expect(negotiationItemsIncomplete([top, pants], items)).toBe(true);
    }
    expect(negotiationItemsIncomplete([], undefined)).toBe(true);
    expect(negotiationItemsIncomplete([top, pants], full.items)).toBe(false);
  });
});

describe("missingFieldsFor", () => {
  it("字段键直接映射；颜色尺码标在没选的成员行", () => {
    const r = missingFieldsFor(
      [
        { key: "blogger_id", label: "博主" },
        { key: "goods_items", label: "颜色尺码" },
        { key: "scheduled_publish_date", label: "约定发布时间" },
      ],
      [top, pants],
      { top: "k1" }
    );
    expect(r.fields).toEqual([
      { name: "blogger_id", errors: ["必填"] },
      { name: "scheduled_publish_date", errors: ["必填"] },
      { name: ["items", "pants"], errors: ["必填"] },
    ]);
    expect(r.rest).toBeNull();
  });

  it("每行都选了还报缺（sku 已删 / 成员变了）→ 标全部行", () => {
    const r = missingFieldsFor([{ key: "goods_items", label: "颜色尺码" }], [top, pants], {
      top: "k1",
      pants: "k2",
    });
    expect(r.fields.map((f) => f.name)).toEqual([
      ["items", "top"],
      ["items", "pants"],
    ]);
  });

  it("还没有成员行 / 不认识的键 → 进顶部「缺：…」", () => {
    expect(missingFieldsFor([{ key: "goods_items", label: "颜色尺码" }], [], undefined)).toEqual({
      fields: [],
      rest: "缺：颜色尺码",
    });
    expect(
      missingFieldsFor(
        [
          { key: "unknown", label: "别的" },
          { key: "goods_items", label: "颜色尺码" },
        ],
        [],
        undefined
      ).rest
    ).toBe("缺：别的、颜色尺码");
  });
});


it("同款两个部件的草稿与重建不互相覆盖", () => {
  const parts = [{...top, style_id: "same", component_key: "上衣"}, {...pants, style_id: "same", component_key: "半裙"}];
  const items = [{...item("same", "top-M"), component_key: "上衣"}, {...item("same", "skirt-L"), component_key: "半裙"}];
  const values = negotiationFormInitial({...row, items});
  expect(values.items).toEqual({"same::上衣": "top-M", "same::半裙": "skirt-L"});
  expect(negotiationItemsIncomplete(parts, values.items)).toBe(false);
  expect(membersFromItems({items}).map(i => i.component_key)).toEqual(["上衣", "半裙"]);
  expect(negotiationItemsPayload(parts, values.items)).toEqual([{style_id: "same", sku_id: "top-M", component_key: "上衣"}, {style_id: "same", sku_id: "skirt-L", component_key: "半裙"}]);
});
