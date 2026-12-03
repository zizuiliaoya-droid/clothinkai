// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {useState} from "react";
import {Form, Input} from "antd";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, beforeEach, expect, it, vi} from "vitest";
import {AccountSelection} from "./AccountSelection";
import type {NegotiationFormValues} from "../negotiationForm";

const api = vi.hoisted(() => ({getAccountGroup: vi.fn(), resolveAccountQuote: vi.fn()}));
vi.mock("@/features/blogger/accounts", async original => ({...await original<typeof import("@/features/blogger/accounts")>(), ...api}));
vi.mock("@/features/blogger/AccountGroupModal", () => ({AccountGroupModal: ({target, onAccountAdded}: {target: {id: string; nickname: string}; onAccountAdded: (view: unknown, id: string) => void}) => <div>账号关联入口：{target.id} · {target.nickname}<button type="button" onClick={() => onAccountAdded({...data, accounts: [...data.accounts, {id: "c", nickname: "甲C", account: "account-c", platform: "小红书", available_for_new_cooperation: true}]}, "c")}>关联真实账号C</button></div>}));
beforeAll(() => {Object.defineProperty(window, "matchMedia", {writable: true, value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});});
afterEach(cleanup);
const reference = vi.fn(); const permissions = vi.fn();
const data = {group: {id: "g", name: "同人", account_ids: ["a", "b"], quotes: []}, accounts: [
  {id: "a", nickname: "甲A", account: "account-a", platform: "抖音", available_for_new_cooperation: true},
  {id: "b", nickname: "甲B", account: "account-b", platform: "抖音", available_for_new_cooperation: false},
], can_write_amount: true};
beforeEach(() => {vi.clearAllMocks(); api.getAccountGroup.mockResolvedValue(data);});
function Fields({legacy = false}: {legacy?: boolean}) {const [form] = Form.useForm<NegotiationFormValues>(); const [changed, setChanged] = useState(false); return <Form form={form} initialValues={{blogger_id: "a", account_ids: legacy ? undefined : ["a", "b"]}}><Form.Item name="blogger_id" hidden><Input /></Form.Item><AccountSelection form={form} enabled legacy={legacy && !changed} onSelectionChange={() => setChanged(true)} onReference={reference} onPermissions={permissions} /></Form>;}
function show(legacy = false) {render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><Fields legacy={legacy} /></QueryClientProvider>);}
it("组合未命中保持未知，不把各账号报价相加", async () => {
  api.resolveAccountQuote.mockResolvedValue({matched: false, reference_amount: null, can_read_quote: true}); show();
  expect(await screen.findByText("尚未设置此组合报价，请填写本次成交金额")).toBeInTheDocument();
  await waitFor(() => expect(api.resolveAccountQuote).toHaveBeenCalledWith("a", ["a", "b"]));
  expect(reference).toHaveBeenCalledWith(null);
});
it("0参考价有效，同平台具体账号同时显示", async () => {
  api.resolveAccountQuote.mockResolvedValue({matched: true, reference_amount: "0.00", can_read_quote: true}); show();
  expect(await screen.findByText("本次参考标价 ¥0.00")).toBeInTheDocument();
  expect(screen.getAllByText(/甲A · 抖音 · account-a/).length).toBeGreaterThan(0);
  expect(screen.getByText(/甲B · 抖音 · account-b/)).toBeInTheDocument();
  expect(reference).toHaveBeenCalledWith("0.00");
});
it("有效权限禁止写金额时同步只读，不显示被隐藏的参考价", async () => {
  api.getAccountGroup.mockResolvedValue({...data, can_write_amount: false});
  api.resolveAccountQuote.mockResolvedValue({matched: true, reference_amount: null, can_read_quote: false}); show();
  expect(await screen.findByText("当前权限不可查看参考标价")).toBeInTheDocument();
  expect(permissions).toHaveBeenLastCalledWith(false, true);
  expect(screen.queryByText(/本次参考标价 ¥/)).not.toBeInTheDocument();
});
it("谈款直接显示跨平台约定及账号关联入口", async () => {
  api.getAccountGroup.mockResolvedValue({...data, can_manage: true, accounts: [data.accounts[0], {...data.accounts[1], platform: "小红书", available_for_new_cooperation: true}]});
  api.resolveAccountQuote.mockResolvedValue({matched: false, reference_amount: null, can_read_quote: true});
  show();
  expect(await screen.findByText(/甲B · 小红书 · account-b/)).toBeInTheDocument();
  expect(screen.getByText(/全部约定账号完成发布后才能结款/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", {name: "＋添加合作账号 / 管理关联"}));
  expect(screen.getByText("账号关联入口：a · 甲A")).toBeInTheDocument();
});
it("PR就地追加后自动选入本单，带具体平台账号参与报价", async () => {
  api.getAccountGroup.mockResolvedValue({...data, can_manage: false, can_link_accounts: true});
  api.resolveAccountQuote.mockResolvedValue({matched: false, reference_amount: null, can_read_quote: true});
  show();
  fireEvent.click(await screen.findByRole("button", {name: "＋添加合作账号 / 管理关联"}));
  fireEvent.click(screen.getByRole("button", {name: "关联真实账号C"}));
  expect(await screen.findByText("甲C · 小红书 · account-c")).toBeInTheDocument();
  await waitFor(() => expect(api.resolveAccountQuote).toHaveBeenLastCalledWith("a", ["a", "b", "c"]));
});
it("未认领的账号说明禁选原因并给认领入口", async () => {
  api.getAccountGroup.mockResolvedValue({...data, accounts: [...data.accounts, {id: "c", nickname: "甲C", account: "account-c", platform: "小红书", available_for_new_cooperation: false, unavailable_reason: "请先认领该账号"}]});
  api.resolveAccountQuote.mockResolvedValue({matched: false, reference_amount: null, can_read_quote: true});
  show();
  expect(await screen.findByRole("link", {name: "前往博主库认领缺少的账号"})).toHaveAttribute("href", "/bloggers");
  fireEvent.mouseDown(screen.getByRole("combobox", {name: "约定发布账号"}));
  expect(screen.getByText("甲C · 小红书 · account-c（请先认领该账号）")).toBeInTheDocument();
});
it("旧单显式补充多账号后才启用选择及新报价，未操作时保留旧约定", async () => {
  api.resolveAccountQuote.mockResolvedValue({matched: false, reference_amount: null, can_read_quote: true});
  show(true);
  await waitFor(() => expect(permissions).toHaveBeenCalled());
  expect(screen.queryByRole("combobox", {name: "约定发布账号"})).not.toBeInTheDocument();
  expect(api.resolveAccountQuote).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "补充双平台 / 多账号"}));
  expect(await screen.findByRole("combobox", {name: "约定发布账号"})).toBeInTheDocument();
  await waitFor(() => expect(api.resolveAccountQuote).toHaveBeenCalledWith("a", ["a"]));
});
