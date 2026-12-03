// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor, within} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, expect, it, vi} from "vitest";
import {SuitLinkModal} from "./SuitLinkModal";
import type {Goods} from "@/features/product/api";

const api = vi.hoisted(() => ({listPlatformLinks: vi.fn(), getGoodsSalesLinks: vi.fn(), setGoodsDefaultSalesLink: vi.fn()}));
vi.mock("@/features/product/api", async original => ({...await original<typeof import("@/features/product/api")>(), ...api}));
beforeAll(() => {
  const style = window.getComputedStyle.bind(window); window.getComputedStyle = el => style(el);
  window.matchMedia = vi.fn().mockImplementation(() => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}}));
});
afterEach(() => {cleanup(); vi.clearAllMocks();});
const goods = {id: "g", goods_title: "合作商品", items: [{style_id: "s", style_code: "S001", style_name: "款式", is_active: true}]} as Goods;
it.each([false, true])("单品/套装均可维护默认销售归集（套装=%s），不重建链接", async is_suit => {
  const links = [{id: "old", platform: "千牛", platform_id: "ID-OLD", channel: "普通", is_active: true}, {id: "new", platform: "千牛", platform_id: "ID-NEW", channel: "直播", is_active: true}, {id: "inactive", platform: "千牛", platform_id: "ID-OFF", channel: "普通", is_active: false}];
  api.listPlatformLinks.mockResolvedValue({items: links});
  api.getGoodsSalesLinks.mockResolvedValue(links.map(row => ({...row, is_default: row.id === "old"})));
  api.setGoodsDefaultSalesLink.mockResolvedValue(undefined);
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><SuitLinkModal goods={{...goods, is_suit}} onClose={() => {}} /></QueryClientProvider>);
  expect(await screen.findByText("默认归集")).toBeInTheDocument();
  const newRow = screen.getByText("ID-NEW").closest("tr")!;
  fireEvent.click(within(newRow).getByRole("button", {name: "设为默认归集"}));
  await waitFor(() => expect(api.setGoodsDefaultSalesLink).toHaveBeenCalledWith("g", "new"));
  const inactive = screen.getByText("ID-OFF").closest("tr")!;
  expect(within(inactive).getByRole("button", {name: "设为默认归集"})).toBeDisabled();
  fireEvent.click(screen.getByRole("button", {name: "取消默认"}));
  await waitFor(() => expect(api.setGoodsDefaultSalesLink).toHaveBeenCalledWith("g", null));
});
