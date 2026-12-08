// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, beforeEach, expect, it, vi} from "vitest";
import {AddCooperationAccount} from "./AddCooperationAccount";
import type {AccountGroupData} from "./accounts";

const api = vi.hoisted(() => ({createBlogger: vi.fn(), getBlogger: vi.fn(), linkAccount: vi.fn(), listWorkWechats: vi.fn()}));
vi.mock("./api", () => ({createBlogger: api.createBlogger, getBlogger: api.getBlogger}));
vi.mock("./accounts", () => ({linkAccount: api.linkAccount}));
vi.mock("./claims", () => ({listWorkWechats: api.listWorkWechats}));
vi.mock("@/components/RemoteSelect/BloggerSelect", () => ({BloggerSelect: ({onChange}: {onChange: (id: string) => void}) => <button type="button" onClick={() => onChange("b")}>选择真实账号B</button>}));
beforeAll(() => {const style = window.getComputedStyle.bind(window); window.getComputedStyle = el => style(el); Object.defineProperty(window, "matchMedia", {writable: true, value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});});
afterEach(cleanup);
const linked = vi.fn();
const data: AccountGroupData = {group: null, accounts: [{id: "a", nickname: "甲A", platform: "抖音", account: "account-a", available_for_new_cooperation: true}], can_manage: false, can_read_quote: true, can_write_quote: false, can_write_amount: true, can_link_accounts: true, link_blocked_reason: null, can_create_account: true, new_account_requires_work_wechat: false};
beforeEach(() => {vi.clearAllMocks(); api.getBlogger.mockResolvedValue({id: "b", is_active: true, claimed_by_me: true}); api.linkAccount.mockResolvedValue(data); api.listWorkWechats.mockResolvedValue({items: [{id: "work", value: "主工作微信", is_active: true}]});});
function show(overrides: Partial<AccountGroupData> = {}) {render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><AddCooperationAccount primaryId="a" data={{...data, ...overrides}} onLinked={linked} /></QueryClientProvider>);}

it("普通PR选择已有且已认领的真实账号，返回ID供谈款自动选入", async () => {
  show(); fireEvent.click(screen.getByRole("button", {name: "选择真实账号B"}));
  await waitFor(() => expect(screen.getByRole("button", {name: "添加所选账号"})).toBeEnabled());
  fireEvent.submit(document.querySelector("form")!); // 已有账号模式按回车也只能关联，不能误走新建。
  await waitFor(() => expect(linked).toHaveBeenCalledWith(data, "b"));
  expect(api.linkAccount).toHaveBeenCalledWith("a", "b");
  expect(api.createBlogger).not.toHaveBeenCalled();
});
it("未认领账号给出原因和认领入口，不能直接关联", async () => {
  api.getBlogger.mockResolvedValue({id: "b", is_active: true, claimed_by_me: false});
  show(); fireEvent.click(screen.getByRole("button", {name: "选择真实账号B"}));
  expect(await screen.findByText("请先到博主库认领该账号，再返回添加")).toBeInTheDocument();
  expect(screen.getByRole("link", {name: "前往博主库认领账号"})).toHaveAttribute("href", "/bloggers");
  expect(screen.getByRole("button", {name: "添加所选账号"})).toBeDisabled();
  expect(api.linkAccount).not.toHaveBeenCalled();
  // 等首次查询和按钮加载状态结束，再模拟在博主库认领后的刷新结果。
  const refresh = await screen.findByRole("button", {name: "已认领，刷新状态"});
  api.getBlogger.mockResolvedValue({id: "b", is_active: true, claimed_by_me: true});
  fireEvent.click(refresh);
  await waitFor(() => expect(screen.getByRole("button", {name: "添加所选账号"})).toBeEnabled());
  expect(screen.queryByText("请先到博主库认领该账号，再返回添加")).not.toBeInTheDocument();
});
it("不能只填昵称创建账号；真实ID与可选主页沿用建档接口，成功后关联", async () => {
  api.createBlogger.mockResolvedValue({id: "new-id"});
  show(); fireEvent.click(screen.getByLabelText("快捷新建账号"));
  fireEvent.change(screen.getByLabelText("博主名称"), {target: {value: "同人第二账号"}});
  fireEvent.click(screen.getByRole("button", {name: "新建并添加账号"}));
  expect(await screen.findByText("请输入真实平台账号ID")).toBeInTheDocument();
  expect(api.createBlogger).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("平台账号ID"), {target: {value: "actual-account"}});
  fireEvent.change(screen.getByLabelText("账号主页（可选）"), {target: {value: "主页 https://www.douyin.com/user/real-id"}});
  fireEvent.change(screen.getByLabelText("抖音后台主页（抖音指数）"), {target: {value: "https://creator.douyin.com/detail/real-id"}});
  fireEvent.click(screen.getByRole("button", {name: "新建并添加账号"}));
  await waitFor(() => expect(api.createBlogger).toHaveBeenCalledWith({platform: "抖音", xiaohongshu_id: "actual-account", nickname: "同人第二账号", homepage_url: "https://www.douyin.com/user/real-id", douyin_creator_url: "https://creator.douyin.com/detail/real-id"}));
  expect(api.linkAccount).toHaveBeenCalledWith("a", "new-id");
  await waitFor(() => expect(linked).toHaveBeenCalledWith(data, "new-id"));
});
it("认领规则启用时快捷新建仍要求工作微信", async () => {
  api.createBlogger.mockResolvedValue({id: "new-id"});
  show({new_account_requires_work_wechat: true}); fireEvent.click(screen.getByLabelText("快捷新建账号"));
  fireEvent.change(screen.getByLabelText("平台账号ID"), {target: {value: "actual-account"}});
  fireEvent.change(screen.getByLabelText("博主名称"), {target: {value: "第二账号"}});
  fireEvent.click(screen.getByRole("button", {name: "新建并添加账号"}));
  expect(await screen.findByText("请选择认领使用的工作微信")).toBeInTheDocument();
  expect(api.createBlogger).not.toHaveBeenCalled();
  fireEvent.mouseDown(screen.getByLabelText("认领主工作微信"));
  fireEvent.click(await screen.findByText("主工作微信"));
  fireEvent.click(screen.getByRole("button", {name: "新建并添加账号"}));
  await waitFor(() => expect(api.createBlogger).toHaveBeenCalledWith(expect.objectContaining({claim_work_wechat_id: "work"})));
});
it("创建成功但关联失败时重试仅关联，不重复建档", async () => {
  api.createBlogger.mockResolvedValue({id: "new-id"}); api.linkAccount.mockRejectedValueOnce(new Error("关联失败"));
  show(); fireEvent.click(screen.getByLabelText("快捷新建账号"));
  fireEvent.change(screen.getByLabelText("平台账号ID"), {target: {value: "actual-account"}});
  fireEvent.change(screen.getByLabelText("博主名称"), {target: {value: "第二账号"}});
  fireEvent.click(screen.getByRole("button", {name: "新建并添加账号"}));
  expect(await screen.findByText("账号已创建，但关联尚未完成")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", {name: "关联已创建账号"}));
  await waitFor(() => expect(linked).toHaveBeenCalledWith(data, "new-id"));
  expect(api.createBlogger).toHaveBeenCalledTimes(1);
  expect(api.linkAccount).toHaveBeenCalledTimes(2);
});
