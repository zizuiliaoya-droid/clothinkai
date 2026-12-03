// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, expect, it, vi} from "vitest";
import {message} from "antd";
import {CompleteSelection} from "./CompleteSelection";
import type {Negotiation} from "../types";

const api = vi.hoisted(() => ({complete: vi.fn(), goods: vi.fn(), links: vi.fn()}));
vi.mock("../api", () => ({completeNegotiationSelection: api.complete}));
vi.mock("@/features/product/api", () => ({getCooperationGoods: api.goods, getGoodsSalesLinks: api.links}));
vi.mock("@/components/RemoteSelect/CooperationGoodsSelect", () => ({CooperationGoodsSelect: ({onChange}: {onChange: (v: string) => void}) => <select aria-label="补选合作商品" onChange={e => onChange(e.target.value)}><option value="">选商品</option><option value="single">S1 上衣</option><option value="suit">（S1 上衣 & S2 裤子）</option></select>}));
beforeAll(() => {const original = window.getComputedStyle.bind(window); window.getComputedStyle = element => original(element); Object.defineProperty(window, "matchMedia", {value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});});
afterEach(() => {cleanup(); message.destroy(); vi.clearAllMocks();});

it("全部链接停用时仍能完成新选款，不把停用目标带入新单", async () => {
  api.goods.mockResolvedValue({id: "single", items: [{style_id: "s1", style_short_name: "上衣", is_active: true}]});
  api.links.mockResolvedValue([{id: "old-link", goods_main_id: "single", channel: "普通", platform: "千牛", platform_id: "100", is_active: false}]);
  api.complete.mockResolvedValue({id: "n1"});
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><CompleteSelection row={{id: "n1"} as Negotiation} disabled={false} onSelected={() => {}} onBusyChange={() => {}} /></QueryClientProvider>);
  fireEvent.change(screen.getByLabelText("补选合作商品"), {target: {value: "single"}});
  await screen.findByText("该合作商品暂无启用的销售链接；合作费用仍单独记录。");
  await waitFor(() => expect(screen.getByRole("button", {name: "确认本份选款"})).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", {name: "确认本份选款"}));
  await waitFor(() => expect(api.complete).toHaveBeenCalledWith("n1", {style_id: "s1", goods_main_id: "single"}));
});

it("直接选套装，保留全部成员且不重新提交审批费用", async () => {
  api.goods.mockResolvedValue({id: "suit", is_suit: true, items: [{style_id: "s1", style_short_name: "上衣", is_active: true}, {style_id: "s2", style_short_name: "裤子", is_active: true}]});
  api.links.mockResolvedValue([]);
  const saved = {id: "n1", style_id: "s1", selection_pending: false, quote_amount: "350.00"} as Negotiation;
  api.complete.mockResolvedValue(saved);
  const onSelected = vi.fn(), onBusyChange = vi.fn();
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><CompleteSelection row={{id: "n1", selection_pending: true, quote_amount: "350.00"} as Negotiation} disabled={false} onSelected={onSelected} onBusyChange={onBusyChange} /></QueryClientProvider>);
  expect(screen.getByRole("button", {name: "确认本份选款"})).toBeDisabled();
  fireEvent.change(screen.getByLabelText("补选合作商品"), {target: {value: "suit"}});
  await screen.findByText("本份包含：上衣＋裤子（仍计一份合作）");
  await waitFor(() => expect(screen.getByRole("button", {name: "确认本份选款"})).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", {name: "确认本份选款"}));
  await waitFor(() => expect(api.complete).toHaveBeenCalledWith("n1", {style_id: "s1", goods_main_id: "suit"}));
  expect(onSelected).toHaveBeenCalledWith(saved);
});

it("多个销售目标必须明确选择，销售链接与合作商品分别提交", async () => {
  api.goods.mockResolvedValue({id: "single", items: [{style_id: "s1", style_short_name: "上衣", is_active: true}]});
  api.links.mockResolvedValue([
    {id: "pp-a", goods_main_id: "owner-a", channel: "普通", platform: "千牛", platform_id: "100"},
    {id: "pp-b", goods_main_id: "owner-b", channel: "普通", platform: "千牛", platform_id: "200"},
  ]);
  api.complete.mockResolvedValue({id: "n1"});
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><CompleteSelection row={{id: "n1"} as Negotiation} disabled={false} onSelected={() => {}} onBusyChange={() => {}} /></QueryClientProvider>);
  fireEvent.change(screen.getByLabelText("补选合作商品"), {target: {value: "single"}});
  await screen.findByRole("combobox", {name: "销售归集链接"});
  await screen.findByText(/本商品有多个核算目标/);
  expect(screen.getByRole("button", {name: "确认本份选款"})).toBeDisabled();
  fireEvent.mouseDown(screen.getByRole("combobox", {name: "销售归集链接"}));
  fireEvent.click(await screen.findByText("千牛 200 · 普通"));
  await waitFor(() => expect(screen.getByRole("button", {name: "确认本份选款"})).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", {name: "确认本份选款"}));
  await waitFor(() => expect(api.complete).toHaveBeenCalledWith("n1", {style_id: "s1", goods_main_id: "single", sales_platform_product_id: "pp-b"}));
});
