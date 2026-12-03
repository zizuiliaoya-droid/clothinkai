// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, expect, it, vi} from "vitest";
import {message} from "antd";
import {CompleteSelection} from "./CompleteSelection";
import type {Negotiation} from "../types";

const api = vi.hoisted(() => ({complete: vi.fn(), goods: vi.fn(), members: vi.fn()}));
vi.mock("../api", () => ({completeNegotiationSelection: api.complete, negotiationGoodsMembers: api.members}));
vi.mock("@/features/product/api", async original => ({...await original<typeof import("@/features/product/api")>(), listGoodsForStyle: api.goods}));
vi.mock("@/components/RemoteSelect/StyleSelect", () => ({StyleSelect: ({onChange}: {onChange: (v: string) => void}) => <select aria-label="补选款式" onChange={e => onChange(e.target.value)}><option value="">选款</option><option value="s1">上衣</option></select>}));
beforeAll(() => {const original = window.getComputedStyle.bind(window); window.getComputedStyle = element => original(element); Object.defineProperty(window, "matchMedia", {value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});});
afterEach(() => {cleanup(); message.destroy(); vi.clearAllMocks();});

it("单卖与套装并存时必须选清商品，只提交商品且保持审批金额", async () => {
  api.goods.mockResolvedValue([{goods_main_id: "single", goods_title: "上衣单卖", is_suit: false}, {goods_main_id: "suit", goods_title: "上衣裤子套装", is_suit: true}]);
  api.members.mockResolvedValue({goods_main_id: "suit", members: [{style_id: "s1", display_short_name: "上衣"}, {style_id: "s2", display_short_name: "裤子"}]});
  const saved = {id: "n1", style_id: "s1", selection_pending: false, quote_amount: "350.00"} as Negotiation;
  api.complete.mockResolvedValue(saved);
  const onSelected = vi.fn(), onBusyChange = vi.fn();
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><CompleteSelection row={{id: "n1", selection_pending: true, quote_amount: "350.00"} as Negotiation} disabled={false} onSelected={onSelected} onBusyChange={onBusyChange} /></QueryClientProvider>);
  fireEvent.change(screen.getByLabelText("补选款式"), {target: {value: "s1"}});
  await screen.findByRole("combobox", {name: "补选商品"});
  expect(screen.getByRole("button", {name: "确认本份选款"})).toBeDisabled();
  fireEvent.mouseDown(screen.getByRole("combobox", {name: "补选商品"}));
  fireEvent.click(await screen.findByText("上衣裤子套装（套装）"));
  await waitFor(() => expect(screen.getByRole("button", {name: "确认本份选款"})).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", {name: "确认本份选款"}));
  await waitFor(() => expect(api.complete).toHaveBeenCalledWith("n1", {style_id: "s1", goods_main_id: "suit"}));
  expect(onSelected).toHaveBeenCalledWith(saved);
});
