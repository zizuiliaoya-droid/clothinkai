// @vitest-environment jsdom
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {afterEach, beforeAll, beforeEach, describe, expect, it, vi} from "vitest";
import {CooperationConditions, type ConditionsState} from "./CooperationConditions";

const post = vi.hoisted(() => vi.fn());
vi.mock("@/services/apiClient", () => ({apiClient: {post}, extractErrorMessage: () => "保存失败"}));
vi.mock("@/stores/supportStore", () => ({useReadOnlySupport: () => false}));
const row: ConditionsState = {id: "n1", cooperation_mode: "寄拍", quote_amount: "300",
  can_adjust_conditions: true, approved_conditions: {cooperation_mode: "寄拍", quote_amount: "300"}};
function mount(value = row) {
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}>
    <CooperationConditions kind="negotiation" row={value} />
  </QueryClientProvider>);
}
beforeAll(() => {
  const original = window.getComputedStyle.bind(window);
  window.getComputedStyle = element => original(element);
  Object.defineProperty(window, "matchMedia", {writable: true, value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});
});
afterEach(cleanup);
beforeEach(() => {post.mockReset(); post.mockResolvedValue({data: {ok: true}});});
describe("合作方案与驳回取消", () => {
  it("要求原因且保存结构化模式/金额", async () => {
    mount(); fireEvent.click(screen.getByRole("button", {name: "调整合作方案"}));
    fireEvent.click(screen.getByRole("button", {name: "保存方案"}));
    await screen.findByText("请填写变更原因"); expect(post).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("变更原因"), {target: {value: "最终沟通价"}});
    fireEvent.change(screen.getByRole("spinbutton"), {target: {value: "200"}});
    fireEvent.click(screen.getByRole("button", {name: "保存方案"}));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/negotiations/n1/conditions",
      {cooperation_mode: "寄拍", quote_amount: "200", reason: "最终沟通价", confirm_pending: false}));
  });
  it("展示当前执行和待确认方案，主管显式确认", async () => {
    mount({...row, can_confirm_conditions: true, pending_conditions: {cooperation_mode: "送拍", quote_amount: "500", reason: "追加服务"}});
    expect(screen.getByText("合作方案待主管确认，暂不能发货")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", {name: "调整合作方案"}));
    expect(screen.getByText(/当前执行：寄拍/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", {name: "确认待审方案"}));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/negotiations/n1/conditions",
      {cooperation_mode: "送拍", quote_amount: "500", reason: "追加服务", confirm_pending: true}));
  });
  it("本人可取消驳回且保留说明", async () => {
    mount({...row, can_adjust_conditions: false, ui: {actions: {cancel: {state: "enabled"}}}});
    fireEvent.click(screen.getByRole("button", {name: "取消本次合作"}));
    fireEvent.change(screen.getByLabelText("取消原因（可选）"), {target: {value: "博主放弃"}});
    fireEvent.click(screen.getByRole("button", {name: "确认取消"}));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/negotiations/n1/cancel", {reason: "博主放弃"}));
  });
});
