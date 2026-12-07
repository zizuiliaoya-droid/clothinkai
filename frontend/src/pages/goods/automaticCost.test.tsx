// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { GoodsPanel } from "./GoodsPanel";
import { listGoods, listStyles, updateGoods, getGoodsSeasonOptions, type Goods } from "@/features/product/api";

vi.mock("@/features/product/api", async (original) => ({ ...await original<typeof import("@/features/product/api")>(),
  listGoods: vi.fn(), listStyles: vi.fn(), updateGoods: vi.fn(), getGoodsSeasonOptions: vi.fn() }));
vi.mock("./StyleEditModal", () => ({ StyleEditModal: () => null }));
vi.mock("./SuitLinkModal", () => ({ SuitLinkModal: () => null }));
beforeAll(() => {
  const getStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (element: Element) => getStyle(element);
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({ matches: false, media: query, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; } }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it.each([
  {override:null,reset:false,expected:null},
  {override:"90.00",reset:false,expected:"90"},
  {override:"90.00",reset:true,expected:null},
])("编辑成本 override=$override reset=$reset 不固化参考值", async ({override,reset,expected}) => {
  const goods: Goods = { id: "g", goods_code: "g01", goods_title: "合成外套", short_name: null, season: null, brand_id: null, brand_name: null, remark: null, images: [], is_suit: false, is_active: true, created_at: "2026-12-01", updated_at: "2026-12-01",
    items: [{id:"i",style_id:"s",style_code:"S01",style_name:"外套",single_goods_cost:override,effective_cost:override ?? "120.00",sort_order:0,is_active:true}],
    total_cost:override ?? "120.00",cost_missing_count:0,link_count:0,notices:[] };
  vi.mocked(listGoods).mockResolvedValue({items:[goods],total:1,page:1,page_size:20});
  vi.mocked(listStyles).mockResolvedValue({items:[],total:0,page:1,page_size:20});
  vi.mocked(getGoodsSeasonOptions).mockResolvedValue([]);
  vi.mocked(updateGoods).mockResolvedValue(goods);
  render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><GoodsPanel /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button",{name:"编辑"}));
  if (reset) {
    fireEvent.mouseDown(screen.getByRole("combobox",{name:"成本来源"}));
    fireEvent.click(screen.getByText("自动引用规格成本"));
  }
  fireEvent.click(screen.getByRole("button",{name:"OK"}));
  await waitFor(() => expect(updateGoods).toHaveBeenCalledWith("g",expect.objectContaining({items:[expect.objectContaining({single_goods_cost: expected})]})));
});
