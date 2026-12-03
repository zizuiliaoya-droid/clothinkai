// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor, within} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, expect, it, vi} from "vitest";
import {PlatformPostsEditor} from "./PlatformPostsEditor";
import {PublishModal} from "./PublishModal";
import type {Promotion} from "../types";

const api = vi.hoisted(() => ({getPromotion: vi.fn(), publishPromotion: vi.fn(), uploadBrandComment: vi.fn(), replacePlatformPosts: vi.fn(), promotionDetailKey: (id: string) => ["promotions", "detail", id]}));
vi.mock("../api", () => api);
beforeAll(() => {const style = window.getComputedStyle.bind(window); window.getComputedStyle = el => style(el); Object.defineProperty(window, "matchMedia", {writable: true, value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});});
afterEach(() => {cleanup(); vi.clearAllMocks();});
const accounts = [
  {account_id: "a", nickname: "甲A", account: "account-a", platform: "抖音"},
  {account_id: "b", nickname: "甲B", account: "account-b", platform: "抖音"},
];
function promotion(published = true, editable = true) {
  return {id: "p", platform: "抖音", publish_status: published ? "已发布" : "未发布", settlement_status: "待核查", account_snapshot: {version: 1, primary_account_id: "a", accounts},
    fulfillment: {total: 2, completed: 1, complete: false, missing_accounts: [accounts[1]]},
    platform_posts: accounts.map((a, i) => ({...a, id: a.account_id, is_primary: i === 0, publish_url: i ? null : "https://example.com/a", actual_publish_date: i ? null : "2026-10-20", like_count: 0})),
    ui: {fields: {platform_posts: {state: editable ? "edit" : "read"}}},
  } as unknown as Promotion;
}
function wrap(node: React.ReactNode) {return <QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}, mutations: {retry: false}}})}>{node}</QueryClientProvider>;}
function show(published = true, editable = true) {
  const row = promotion(published, editable); api.getPromotion.mockResolvedValue(row);
  api.publishPromotion.mockResolvedValue(row);
  render(wrap(<PlatformPostsEditor promotion={row} />));
  return row;
}
it("同平台账号分别展示缺失情况，打开后读取完整详情", async () => {
  show();
  expect(screen.getByText(/发布 1\/2，待补 抖音 · 甲B/)).toBeInTheDocument();
  expect(api.getPromotion).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "编辑约定账号发布"}));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByDisplayValue("https://example.com/a");
  expect(api.getPromotion).toHaveBeenCalledWith("p");
  expect(within(dialog).queryByRole("button", {name: /删除|添加/})).not.toBeInTheDocument();
  expect(within(dialog).getAllByLabelText("发布链接")).toHaveLength(2);
});
it("已有主账号发布无需重传截图，统一请求保留0点赞与未填附账号", async () => {
  show();
  fireEvent.click(screen.getByRole("button", {name: "编辑约定账号发布"}));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByDisplayValue("https://example.com/a");
  fireEvent.change(within(dialog).getAllByLabelText("发布链接")[0], {target: {value: "https://example.com/corrected"}});
  fireEvent.change(within(dialog).getAllByLabelText("账号点赞（选填）")[1], {target: {value: "42"}});
  fireEvent.click(within(dialog).getByRole("button", {name: "保存发布记录"}));
  await waitFor(() => expect(api.publishPromotion).toHaveBeenCalledWith("p", {account_posts: [
    {account_id: "a", platform: "抖音", publish_url: "https://example.com/corrected", actual_publish_date: "2026-10-20", like_count: 0},
    {account_id: "b", platform: "抖音", publish_url: null, actual_publish_date: null, like_count: 42},
  ]}));
  expect(api.uploadBrandComment).not.toHaveBeenCalled();
  expect(api.replacePlatformPosts).not.toHaveBeenCalled();
});
it("主账号首次发布仍要求截图，主附账号都可在同一弹窗填写", async () => {
  show(false);
  fireEvent.click(screen.getByRole("button", {name: "编辑约定账号发布"}));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByDisplayValue("https://example.com/a");
  const urls = within(dialog).getAllByLabelText("发布链接");
  expect(urls[0]).not.toBeDisabled(); expect(urls[1]).not.toBeDisabled();
  fireEvent.click(within(dialog).getByRole("button", {name: "保存发布记录"}));
  expect(await screen.findByText("登记主账号发布前请上传品牌词评论截图")).toBeInTheDocument();
  expect(api.publishPromotion).not.toHaveBeenCalled();
});
it("只读权限没有发布编辑入口", () => {
  show(true, false);
  expect(screen.queryByRole("button", {name: "编辑约定账号发布"})).not.toBeInTheDocument();
});
it("列表省略平台记录时仍从详情预填，保存失败不关闭弹窗", async () => {
  const row = promotion(); api.getPromotion.mockResolvedValue(row);
  api.publishPromotion.mockRejectedValue(new Error("保存失败"));
  const done = vi.fn();
  render(wrap(<PublishModal open target={{...row, platform_posts: []}} onCancel={() => {}} onDone={done} />));
  expect(await screen.findByDisplayValue("https://example.com/a")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", {name: "保存发布记录"}));
  await waitFor(() => expect(api.publishPromotion).toHaveBeenCalledOnce());
  expect(done).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});
it("只保存附账号部分记录不要求主账号截图", async () => {
  const row = promotion(false);
  row.platform_posts = row.platform_posts!.map(post => ({...post, publish_url: null, actual_publish_date: null}));
  api.getPromotion.mockResolvedValue(row); api.publishPromotion.mockResolvedValue(row);
  render(wrap(<PublishModal open target={row} onCancel={() => {}} onDone={() => {}} />));
  await screen.findByText("登记主账号发布时必需；仅保存其他账号的部分记录可以稍后补图。");
  const urls = screen.getAllByLabelText("发布链接");
  fireEvent.change(urls[1], {target: {value: "https://example.com/secondary"}});
  fireEvent.click(screen.getByRole("button", {name: "保存发布记录"}));
  await waitFor(() => expect(api.publishPromotion).toHaveBeenCalledWith("p", {account_posts: [
    {account_id: "a", platform: "抖音", publish_url: null, actual_publish_date: null, like_count: 0},
    {account_id: "b", platform: "抖音", publish_url: "https://example.com/secondary", actual_publish_date: null, like_count: 0},
  ]}));
});
