// @vitest-environment jsdom
// 谈款弹窗（流程线 8.3）：新建 / 编辑（套装成员行、缺项标红、退回意见、别人在谈）、主管审核、老板审核、收货、复制。
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/authStore";
import { SELF_REVIEW_NOTICE, SELF_REVIEW_REASON } from "../negotiationDialogs";
import type { Negotiation, NegotiationItem } from "../types";
import { FinalReviewModal } from "./FinalReviewModal";
import { ManagerReviewModal } from "./ManagerReviewModal";
import { NegotiationFormModal } from "./NegotiationFormModal";
import { NegotiationReceiverModal } from "./NegotiationReceiverModal";
import { negotiationFormInitial } from "../negotiationForm";
import { listBloggers } from "@/features/blogger/api";

const api = vi.hoisted(() => ({
  createNegotiation: vi.fn(),
  updateNegotiation: vi.fn(),
  submitNegotiation: vi.fn(),
  reviewNegotiation: vi.fn(),
  finalReviewNegotiation: vi.fn(),
  getNegotiation: vi.fn(),
  saveNegotiationReceiver: vi.fn(),
  confirmNegotiationReceiver: vi.fn(),
  completeNegotiationSelection: vi.fn(),
  othersInProgress: vi.fn(),
  negotiationGoodsMembers: vi.fn(),
}));
vi.mock("@/features/negotiation/api", () => api);
const flow = vi.hoisted(() => ({ getLineEvents: vi.fn() }));
vi.mock("@/features/flow/api", () => ({
  LINE_EVENTS_ALL: ["line-events"],
  lineEventsKey: (id: string) => ["line-events", id],
  getLineEvents: flow.getLineEvents,
}));

const GOODS_CODE = "GM-SUIT-20261001";
const SKU_CODE = "SKU-7788-BLK-M";

vi.mock("@/features/product/api", () => ({
  getCooperationGoods: (id: string) => Promise.resolve({id, goods_title: "飞狐套装全称", is_suit: id !== "g-single",
    items: [{style_id: "s-1", style_code: "STYLE-1", style_short_name: "飞狐短裙", style_name: "飞狐短裙全称", is_active: true},
      {style_id: "s-2", style_code: "STYLE-2", style_short_name: "飞狐上衣", style_name: "飞狐上衣全称", is_active: true}].slice(0, id === "g-single" ? 1 : 2)}),
  getGoodsSalesLinks: () => Promise.resolve([]),
  listCooperationGoods: () => Promise.resolve({items: [{id: "g-single", is_suit: false, items: [{style_id: "s-1", style_code: "STYLE-1", style_short_name: "飞狐短裙", is_active: true}]}]}),
  listGoodsForStyle: () =>
    Promise.resolve([
      { goods_main_id: "g-1", goods_code: GOODS_CODE, goods_title: "飞狐套装全称", goods_short_name: "飞狐套装", is_suit: true },
    ]),
  listSkusByStyle: (styleId: string) =>
    Promise.resolve(
      styleId === "s-1"
        ? [{ id: "k-1", style_id: "s-1", sku_code: SKU_CODE, color: "黑色", size: "M" }]
        : [{ id: "k-2", style_id: styleId, sku_code: "SKU-9-WHT-S", color: "白色", size: "S" }]
    ),
}));
const accountAccess = vi.hoisted(() => ({canWriteAmount: true, grouped: false}));
vi.mock("@/features/blogger/accounts", async importOriginal => ({
  ...await importOriginal<typeof import("@/features/blogger/accounts")>(),
  getAccountGroup: () => Promise.resolve({group: accountAccess.grouped ? {id: "g-dual", name: "小美双平台", account_ids: ["b-1", "b-2"], quotes: []} : null, accounts: [{id: "b-1", platform: "小红书", account: "xhs-1", nickname: "小美", available_for_new_cooperation: true}, ...(accountAccess.grouped ? [{id: "b-2", platform: "抖音", account: "dy-2", nickname: "小美抖音", available_for_new_cooperation: true}] : [])], can_manage: false, can_read_quote: true, can_write_quote: false, can_write_amount: accountAccess.canWriteAmount}),
  resolveAccountQuote: () => Promise.resolve({matched: false, reference_amount: null, can_write_amount: true, can_read_quote: true}),
}));
vi.mock("@/features/blogger/api", () => ({
  listBloggers: vi.fn(() => Promise.resolve({ items: [], total: 0, page: 1, page_size: 20 })),
}));

beforeAll(() => {
  const getStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (elt: Element) => getStyle(elt);
  if (!window.matchMedia) {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }),
    });
  }
});

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  flow.getLineEvents.mockReset().mockResolvedValue({ events: [], truncated: false });
  accountAccess.canWriteAmount = true;
  accountAccess.grouped = false;
  api.othersInProgress.mockResolvedValue([]);
  api.negotiationGoodsMembers.mockResolvedValue({ goods_main_id: "g-1", members: SUIT_MEMBERS });
  useAuthStore.setState({ user: null });
});
afterEach(cleanup);

const SUIT_MEMBERS = [
  { style_id: "s-1", display_short_name: "飞狐短裙", goods_title: "飞狐短裙全称" },
  { style_id: "s-2", display_short_name: "飞狐上衣", goods_title: "飞狐上衣全称" },
];

function item(over: Partial<NegotiationItem> = {}): NegotiationItem {
  return {
    id: "i-1",
    style_id: "s-1",
    style_code: "ST-001",
    display_short_name: "飞狐短裙",
    goods_title: "飞狐短裙全称",
    sku_id: "k-1",
    color: "黑色",
    size: "M",
    style_main_image_url: null,
    ...over,
  };
}

function row(over: Partial<Negotiation> = {}): Negotiation {
  return {
    id: "n-1",
    line_id: "l-1",
    copied_from_id: null,
    blogger_id: "b-1",
    blogger_nickname: "小美",
    style_id: "s-1",
    style_code: "ST-001",
    style_name: "飞狐短裙",
    goods_main_id: "g-1",
    goods_code: GOODS_CODE,
    goods_title: "飞狐套装全称",
    goods_is_suit: true,
    pr_id: "u-pr",
    pr_name: "王小美",
    promotion_id: null,
    promotion_internal_code: null,
    cooperation_mode: "寄拍",
    platform: "小红书",
    scheduled_publish_date: "2026-12-20",
    quote_amount: "300.00",
    remark: null,
    status: "草稿",
    submitted_at: null,
    reviewed_by: null,
    reviewer_name: null,
    reviewed_at: null,
    review_opinion: null,
    final_reviewed_by: null,
    final_reviewer_name: null,
    final_reviewed_at: null,
    final_review_opinion: null,
    receiver_name: null,
    receiver_phone: null,
    receiver_address: null,
    receiver_confirmed_at: null,
    receiver_confirmed_by: null,
    display_short_name: "飞狐套装",
    items: [
      item(),
      item({ id: "i-2", style_id: "s-2", display_short_name: "飞狐上衣", goods_title: "飞狐上衣全称", sku_id: "k-2", color: "白色", size: "S" }),
    ],
    overdue: false,
    overdue_hours: null,
    receiver_suggestion: null,
    others_in_progress: null,
    ui: { actions: { edit: { state: "enabled" }, submit: { state: "enabled" } } },
    created_at: "2026-10-10T08:00:00+08:00",
    updated_at: "2026-10-10T08:00:00+08:00",
    ...over,
  };
}

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={client}>{node}</QueryClientProvider>
    </MemoryRouter>
  );
}

/** antd 两个汉字的按钮会插空格（「保 存」）。 */
function button(name: string): HTMLElement {
  const re = new RegExp(`^${name.split("").join("\\s?")}$`);
  const all = screen.getAllByRole("button", { name: re });
  return all[all.length - 1];
}

function gateError(missing: { key: string; label: string }[]) {
  return { response: { status: 422, data: { code: "FLOW_GATE_MISSING", message: "缺项", details: { missing } } } };
}

describe("NegotiationFormModal", () => {
  it("草稿的历史备注能回填编辑并按原字段保存，不自动提交", async () => {
    const draft = row({remark: "以前约稿，未发文"});
    api.updateNegotiation.mockResolvedValue(draft);
    render(wrap(<NegotiationFormModal target={{editing: draft}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    expect((screen.getByLabelText("备注") as HTMLTextAreaElement).value).toBe("以前约稿，未发文");
    const remark = "以前约稿，已发文\n等待员工补链接";
    fireEvent.change(screen.getByLabelText("备注"), {target: {value: remark}});
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({remark})));
    expect(api.submitNegotiation).not.toHaveBeenCalled();
  });
  it("直接切换到单品只发送本单成员，清除旧销售链接后重新归集", async () => {
    api.updateNegotiation.mockResolvedValue(row());
    render(wrap(<NegotiationFormModal target={{editing: row({sales_platform_product_id: "pp-old"})}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    fireEvent.mouseDown(screen.getByLabelText("合作商品").closest(".ant-select-selector")!);
    fireEvent.click(await screen.findByText("[单品] STYLE-1 飞狐短裙", {selector: ".ant-select-item-option-content span"}));
    await waitFor(() => expect(screen.queryByText("飞狐上衣", {selector: ".ant-form-item-label label"})).toBeNull());
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({goods_main_id: "g-single", style_id: "s-1", items: [{style_id: "s-1", sku_id: null}]})));
    expect(api.updateNegotiation.mock.calls[0][1]).not.toHaveProperty("sales_platform_product_id");
  });

  it("旧谈款在录入页补充双平台并保存具体账号及本次成交金额", async () => {
    accountAccess.grouped = true;
    api.updateNegotiation.mockResolvedValue(row());
    render(wrap(<NegotiationFormModal target={{editing: row()}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    expect(screen.queryByRole("combobox", {name: "约定发布账号"})).toBeNull();
    fireEvent.click(await screen.findByRole("button", {name: "补充双平台 / 多账号"}));
    const accounts = await screen.findByRole("combobox", {name: "约定发布账号"});
    fireEvent.mouseDown(accounts.closest(".ant-select-selector")!);
    fireEvent.click(await screen.findByText("小美抖音 · 抖音 · dy-2"));
    fireEvent.change(screen.getByLabelText("博主服务费"), {target: {value: "200"}});
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({
      blogger_id: "b-1", account_ids: ["b-1", "b-2"], quote_amount: "200", platform: "小红书",
    })));
  });

  it("审批未通过在原单修改重提，显示原驳回原因和固定期限，不创建草稿", async () => {
    const rejected = row({ status: "审核驳回", reviewed_at: "2026-11-16T02:00:00Z", updated_at: "2026-11-17T02:00:00Z", review_opinion: "请调整服务费", reviewer_name: "李主管" });
    api.updateNegotiation.mockResolvedValue(rejected);
    api.submitNegotiation.mockResolvedValue(row({ status: "主管待审" }));
    render(wrap(<NegotiationFormModal target={{ editing: rejected }} onClose={() => {}} />));
    expect(await screen.findByText("请调整服务费")).toBeTruthy();
    expect(screen.getByText(/仅保存修改不会延长时限，逾期自动取消/)).toBeTruthy();
    expect(button("保存修改")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /保存草稿/ })).toBeNull();
    await screen.findByText("白色 / S");
    fireEvent.click(button("保存并重新提交"));
    await waitFor(() => expect(api.submitNegotiation).toHaveBeenCalledWith("n-1"));
    expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.anything());
    expect(api.createNegotiation).not.toHaveBeenCalled();
    expect(flow.getLineEvents).toHaveBeenCalledWith("l-1");
  });

  it("审批未通过仅保存修改仍保存原单，不自动提交", async () => {
    const rejected = row({ status: "审核驳回", review_opinion: "费用需调整" });
    api.updateNegotiation.mockResolvedValue(rejected);
    render(wrap(<NegotiationFormModal target={{ editing: rejected }} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    fireEvent.click(button("保存修改"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.anything()));
    expect(api.createNegotiation).not.toHaveBeenCalled();
    expect(api.submitNegotiation).not.toHaveBeenCalled();
  });

  it("新建默认搜索抖音可合作博主，编辑保留小红书平台", async () => {
    const view = render(wrap(<NegotiationFormModal target={{editing: null}} onClose={() => {}} />));
    fireEvent.mouseDown(screen.getByLabelText("博主").closest(".ant-select-selector")!);
    await waitFor(() => expect(listBloggers).toHaveBeenLastCalledWith(expect.objectContaining({platform: "抖音", for_new_cooperation: true})));
    view.unmount();
    render(wrap(<NegotiationFormModal target={{editing: row()}} onClose={() => {}} />));
    fireEvent.mouseDown(screen.getByLabelText("博主").closest(".ant-select-selector")!);
    await waitFor(() => expect(listBloggers).toHaveBeenLastCalledWith(expect.objectContaining({platform: "小红书", for_new_cooperation: true})));
  });

  it("切换平台后清空旧博主，不能把原博主按新平台保存", async () => {
    render(wrap(<NegotiationFormModal target={{editing: row()}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    fireEvent.mouseDown(screen.getByLabelText("主账号平台").closest(".ant-select-selector")!);
    fireEvent.click(screen.getByText("抖音", {selector: ".ant-select-item-option-content"}));
    fireEvent.click(button("保存草稿"));
    expect(await screen.findByText("请选择博主")).toBeTruthy();
    expect(api.updateNegotiation).not.toHaveBeenCalled();
  });

  it("批量待建行复用单笔表单只更新本地，0金额与套装成员保留，不创建或提交", async () => {
    const onPrepare = vi.fn();
    render(wrap(<NegotiationFormModal target={{editing: null, prepared: {values: negotiationFormInitial(row({quote_amount: "0"})), members: SUIT_MEMBERS, styleLabel: "飞狐套装", bloggerLabel: "小美"}}} onClose={() => {}} onPrepare={onPrepare} />));
    await screen.findByText("白色 / S");
    expect(screen.queryByRole("button", {name: "保存并提交"})).toBeNull();
    await waitFor(() => expect(button("更新此行").hasAttribute("disabled")).toBe(false));
    fireEvent.click(button("更新此行"));
    await waitFor(() => expect(onPrepare).toHaveBeenCalledWith(expect.objectContaining({quote_amount: "0", goods_main_id: "g-1", items: [{style_id: "s-1", sku_id: "k-1"}, {style_id: "s-2", sku_id: "k-2"}]}), expect.anything(), SUIT_MEMBERS));
    expect(api.createNegotiation).not.toHaveBeenCalled();
    expect(api.updateNegotiation).not.toHaveBeenCalled();
    expect(api.submitNegotiation).not.toHaveBeenCalled();
  });
  it("已有账号约定普通编辑保留成交金额，不用当前标价覆盖", async () => {
    const draft = row({account_snapshot: {version: 1, primary_account_id: "b-1", group_id: "g", accounts: [{account_id: "b-1", nickname: "小美", platform: "小红书", account: "xhs-1"}], quote_id: "q", reference_amount: "250.00", price_source: "manual"}});
    api.updateNegotiation.mockResolvedValue(draft);
    render(wrap(<NegotiationFormModal target={{editing: draft}} onClose={() => {}} />));
    expect(await screen.findByText("约定时参考标价 ¥250.00")).toBeTruthy();
    expect((screen.getByLabelText("博主服务费") as HTMLInputElement).value).toBe("300.00");
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalled());
    expect(api.updateNegotiation.mock.calls[0][1].account_ids).toEqual(["b-1"]);
    expect(api.updateNegotiation.mock.calls[0][1]).not.toHaveProperty("quote_amount");
  });

  it("金额权限禁止时不发送隐藏金额", async () => {
    accountAccess.canWriteAmount = false;
    api.updateNegotiation.mockResolvedValue(row());
    render(wrap(<NegotiationFormModal target={{editing: row({quote_amount: null})}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    expect((screen.getByLabelText("博主服务费") as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalled());
    expect(api.updateNegotiation.mock.calls[0][1]).not.toHaveProperty("quote_amount");
  });

  it("新账号约定手填0按明确金额保存", async () => {
    const draft = row({account_snapshot: {version: 1, primary_account_id: "b-1", group_id: null, accounts: [{account_id: "b-1", nickname: "小美", platform: "小红书", account: "xhs-1"}], quote_id: null, reference_amount: null, price_source: "unknown"}, quote_amount: null});
    api.updateNegotiation.mockResolvedValue(draft);
    render(wrap(<NegotiationFormModal target={{editing: draft}} onClose={() => {}} />));
    await waitFor(() => expect((screen.getByLabelText("博主服务费") as HTMLInputElement).disabled).toBe(false));
    fireEvent.change(screen.getByLabelText("博主服务费"), {target: {value: "0"}});
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({quote_amount: "0"})));
  });

  it("无款草稿刷新后能保存，提交定位缺款，且不请求商品成员", async () => {
    const draft = row({ style_id: null, goods_main_id: null, items: [], quote_amount: null });
    api.updateNegotiation.mockResolvedValue(draft);
    render(wrap(<NegotiationFormModal target={{ editing: draft }} onClose={() => {}} />));
    expect(await screen.findByText("草稿·待补款")).toBeTruthy();
    fireEvent.click(button("保存并提交"));
    expect(await screen.findByText("还缺：款式")).toBeTruthy();
    expect(screen.getByText(/直接选择单品或套装/)).toBeTruthy();
    expect(screen.queryByText(/缺：颜色尺码/)).toBeNull();
    expect(api.submitNegotiation).not.toHaveBeenCalled();
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1",
      expect.objectContaining({ style_id: null, goods_main_id: null, items: [], quote_amount: null })));
    expect(api.negotiationGoodsMembers).not.toHaveBeenCalled();
  });

  it("草稿清款同时清空商品和明细", async () => {
    api.updateNegotiation.mockResolvedValue(row({ style_id: null, goods_main_id: null, items: [] }));
    render(wrap(<NegotiationFormModal target={{ editing: row() }} onClose={() => {}} />));
    expect(await screen.findByText("白色 / S")).toBeTruthy();
    const styleSelect = screen.getByLabelText("合作商品").closest(".ant-select")!;
    fireEvent.mouseDown(styleSelect.querySelector(".ant-select-clear")!);
    expect(await screen.findByText("草稿·待补款")).toBeTruthy();
    fireEvent.click(button("保存草稿"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1",
      expect.objectContaining({ style_id: null, goods_main_id: null, items: [] })));
  });

  it("勾选博主未选款后清掉原商品和SKU，允许保存并提交原单", async () => {
    const selected = row({selection_pending: true, style_id: null, goods_main_id: null, items: []});
    api.updateNegotiation.mockResolvedValue(selected);
    api.submitNegotiation.mockResolvedValue({...selected, status: "主管待审"});
    render(wrap(<NegotiationFormModal target={{editing: row()}} onClose={() => {}} />));
    await screen.findByText("白色 / S");
    fireEvent.click(screen.getByLabelText("博主未选款"));
    fireEvent.click(button("保存并提交"));
    await waitFor(() => expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({selection_pending: true, style_id: null, goods_main_id: null, items: []})));
    await waitFor(() => expect(api.submitNegotiation).toHaveBeenCalledWith("n-1"));
  });

  it("未知服务费提交后缺项显示在表单，不把空值变成0", async () => {
    api.updateNegotiation.mockResolvedValue(row({ quote_amount: null }));
    api.submitNegotiation.mockRejectedValue(gateError([{ key: "quote_amount", label: "服务费" }]));
    render(wrap(<NegotiationFormModal target={{ editing: row({ quote_amount: null }) }} onClose={() => {}} />));
    expect(await screen.findByText("白色 / S")).toBeTruthy();
    fireEvent.click(button("保存并提交"));
    expect(await screen.findByText("还缺：服务费")).toBeTruthy();
    expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({ quote_amount: null }));
  });

  it("套装：每个成员一行颜色尺码（选项是「颜色 / 尺码」）；别的 PR 在谈出黄色提示；不出商品编码与 SKU 编码", async () => {
    api.othersInProgress.mockResolvedValue([
      { pr_name: "李四", status: "主管待审", updated_at: "2026-10-06T10:00:00+08:00" },
    ]);
    render(wrap(<NegotiationFormModal target={{ editing: row() }} onClose={() => {}} />));
    expect(await screen.findByText("颜色尺码 · 飞狐短裙")).toBeTruthy();
    expect(screen.getByText("颜色尺码 · 飞狐上衣")).toBeTruthy();
    expect(await screen.findByText("黑色 / M")).toBeTruthy();
    expect(await screen.findByText("白色 / S")).toBeTruthy();
    expect(await screen.findByText("李四也在谈这个博主（主管待审，10-06 更新）")).toBeTruthy();
    await waitFor(() => expect(api.othersInProgress).toHaveBeenCalledWith("b-1", "n-1"));
    expect(document.body.textContent).not.toContain(GOODS_CODE);
    expect(document.body.textContent).not.toContain(SKU_CODE);
    // 草稿：保存草稿
    expect(button("保存草稿")).toBeTruthy();
  });

  it("保存并提交：前端先查缺项，缺的标红、顶部列出，不发请求", async () => {
    render(
      wrap(
        <NegotiationFormModal
          target={{
            editing: row({
              scheduled_publish_date: null,
              items: [item(), item({ id: "i-2", style_id: "s-2", display_short_name: "飞狐上衣", sku_id: null, color: null, size: null })],
            }),
          }}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByText("颜色尺码 · 飞狐上衣")).toBeTruthy();
    fireEvent.click(button("保存并提交"));
    expect(await screen.findByText("还缺：约定发布时间")).toBeTruthy();
    expect(screen.getByText("颜色尺码未选，推送仓库前补齐即可")).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText("必填")).toHaveLength(1));
    expect(api.updateNegotiation).not.toHaveBeenCalled();
    expect(api.submitNegotiation).not.toHaveBeenCalled();
  });

  it.each(["草稿", "老板退回", "审核驳回"] as const)("%s 未选颜色尺码可保存并提交原单，黄色提示不拦提交", async status => {
    const incomplete = row({ status, items: [item({sku_id: null, color: null, size: null}), item({id: "i-2", style_id: "s-2", display_short_name: "飞狐上衣", sku_id: null, color: null, size: null})] });
    const onClose = vi.fn();
    api.updateNegotiation.mockResolvedValue(incomplete);
    api.submitNegotiation.mockResolvedValue(row({status: "主管待审", items: incomplete.items}));
    render(wrap(<NegotiationFormModal target={{editing: incomplete}} onClose={onClose} />));
    const hint = await screen.findByText("颜色尺码未选，推送仓库前补齐即可");
    expect(hint.closest(".ant-alert-warning")).toBeTruthy();
    expect(screen.getByRole("combobox", {name: "飞狐短裙 颜色尺码"}).closest(".ant-form-item")!.querySelector(".ant-form-item-required")).toBeNull();
    fireEvent.click(button(status === "审核驳回" ? "保存并重新提交" : "保存并提交"));
    await waitFor(() => expect(api.submitNegotiation).toHaveBeenCalledWith("n-1"));
    expect(api.updateNegotiation).toHaveBeenCalledWith("n-1", expect.objectContaining({items: [{style_id: "s-1", sku_id: null}, {style_id: "s-2", sku_id: null}]}));
    expect(screen.queryByText(/缺：颜色尺码/)).toBeNull();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("保存并提交：先存（明细按成员顺序）再提交；后端 422 的缺项标回，弹窗不关", async () => {
    const onClose = vi.fn();
    api.updateNegotiation.mockResolvedValue(row());
    api.submitNegotiation.mockRejectedValue(gateError([{ key: "quote_amount", label: "服务费" }]));
    render(wrap(<NegotiationFormModal target={{ editing: row() }} onClose={onClose} />));
    expect(await screen.findByText("白色 / S")).toBeTruthy();
    fireEvent.click(button("保存并提交"));
    await waitFor(() => expect(api.submitNegotiation).toHaveBeenCalledWith("n-1"));
    expect(api.updateNegotiation).toHaveBeenCalledWith(
      "n-1",
      expect.objectContaining({
        goods_main_id: "g-1",
        scheduled_publish_date: "2026-12-20",
        quote_amount: "300",
        items: [
          { style_id: "s-1", sku_id: "k-1" },
          { style_id: "s-2", sku_id: "k-2" },
        ],
      })
    );
    expect(await screen.findByText("还缺：服务费")).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText("必填")).toHaveLength(1));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("主管自建的谈款提交成功：提示找管理员临时授权代理人（11-24）", async () => {
    const onClose = vi.fn();
    api.updateNegotiation.mockResolvedValue(row());
    api.submitNegotiation.mockResolvedValue(
      row({
        status: "主管待审",
        ui: { actions: { manager_review: { state: "disabled", reason: SELF_REVIEW_REASON } } },
      })
    );
    render(wrap(<NegotiationFormModal target={{ editing: row() }} onClose={onClose} />));
    expect(await screen.findByText("白色 / S")).toBeTruthy();
    fireEvent.click(button("保存并提交"));
    expect(await screen.findByText(SELF_REVIEW_NOTICE)).toBeTruthy();
    expect(onClose).toHaveBeenCalled();
  });

  it("老板退回：顶部只读显示退回意见；按钮是「保存」；菜单带来的缺项打开即标红", async () => {
    render(
      wrap(
        <NegotiationFormModal
          target={{
            editing: row({
              status: "老板退回",
              final_reviewer_name: "老板",
              final_review_opinion: "服务费太高，压到 200",
            }),
            missing: [{ key: "scheduled_publish_date", label: "约定发布时间" }],
          }}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByText("老板退回意见（老板）")).toBeTruthy();
    expect(screen.getByText("服务费太高，压到 200")).toBeTruthy();
    expect(screen.getByText("还缺：约定发布时间")).toBeTruthy();
    expect(button("保存")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /保\s?存\s?草\s?稿/ })).toBeNull();
  });
});

describe("ManagerReviewModal / FinalReviewModal", () => {
  it.each(["主管待审", "待老板审核", "待补收货地址"] as const)("%s 可读取完整旧备注并保留换行", async status => {
    const remark = "历史已发文\n还没付款";
    const record = row({status, remark});
    api.getNegotiation.mockResolvedValue(record);
    const target = {row: record, action: {state: "enabled" as const}};
    render(wrap(status === "主管待审" ? <ManagerReviewModal target={target} onClose={() => {}} />
      : status === "待老板审核" ? <FinalReviewModal target={target} onClose={() => {}} />
        : <NegotiationReceiverModal target={target} onClose={() => {}} />));
    const text = await screen.findByText("历史已发文 还没付款");
    expect(text.textContent).toBe(remark);
    expect(text.style.whiteSpace).toBe("pre-wrap");
    expect(api.reviewNegotiation).not.toHaveBeenCalled();
    expect(api.confirmNegotiationReceiver).not.toHaveBeenCalled();
  });
  it.each(["主管待审", "待老板审核"] as const)("%s 摘要提示颜色尺码未选", async status => {
    const target = {row: row({status, items: [item({sku_id: null, color: null, size: null})]}), action: {state: "enabled" as const}};
    render(wrap(status === "主管待审" ? <ManagerReviewModal target={target} onClose={() => {}} /> : <FinalReviewModal target={target} onClose={() => {}} />));
    const hint = await screen.findByText("本单颜色尺码未选");
    expect(hint.classList.contains("ant-typography-secondary")).toBe(true);
  });

  it("主管驳回：提示原单可重提和7天期限；没写意见不发请求；写了带意见驳回", async () => {
    api.reviewNegotiation.mockResolvedValue(row({ status: "审核驳回" }));
    const onClose = vi.fn();
    render(
      wrap(
        <ManagerReviewModal
          target={{ row: row({ status: "主管待审" }), action: { state: "enabled" } }}
          onClose={onClose}
        />
      )
    );
    expect(await screen.findByText("飞狐短裙 · 黑色 / M")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("驳回"));
    expect(await screen.findByText(/PR 可在 7 天内修改原单并重新提交/)).toBeTruthy();
    fireEvent.click(button("确认驳回"));
    expect(await screen.findByText("驳回要写意见")).toBeTruthy();
    expect(api.reviewNegotiation).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("驳回意见"), { target: { value: " 报价太高 " } });
    fireEvent.click(button("确认驳回"));
    await waitFor(() =>
      expect(api.reviewNegotiation).toHaveBeenCalledWith("n-1", { action: "reject", review_opinion: "报价太高" })
    );
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("重新提交为主管待审后，审核弹窗仍显示同一主线的多轮驳回原因与人员时间", async () => {
    flow.getLineEvents.mockResolvedValue({ events: [
      { seq: 4, event_type: "negotiation.submitted", note: "提交说明不应混作驳回", created_at: "2026-11-16T03:00:00Z", actor: { display_name: "PR" } },
      { seq: 3, event_type: "negotiation.manager_rejected", note: "第二次请确认档期", created_at: "2026-11-16T02:00:00Z", actor: { display_name: "王主管" } },
      { seq: 1, event_type: "negotiation.manager_rejected", note: "第一次服务费过高", created_at: "2026-11-14T02:00:00Z", actor: { display_name: "李主管" } },
    ], truncated: false });
    render(wrap(<ManagerReviewModal target={{ row: row({ status: "主管待审", review_opinion: null }), action: { state: "enabled" } }} onClose={() => {}} />));
    expect(await screen.findByText("第二次请确认档期")).toBeTruthy();
    expect(screen.getByText("第一次服务费过高")).toBeTruthy();
    expect(screen.getByText(/2026-11-16.*王主管/)).toBeTruthy();
    expect(screen.getByText(/2026-11-14.*李主管/)).toBeTruthy();
    expect(screen.queryByText("提交说明不应混作驳回")).toBeNull();
    expect(flow.getLineEvents).toHaveBeenCalledWith("l-1");
  });

  it("主管通过：意见可选", async () => {
    api.reviewNegotiation.mockResolvedValue(row({ status: "待老板审核" }));
    render(
      wrap(
        <ManagerReviewModal target={{ row: row({ status: "主管待审" }), action: { state: "enabled" } }} onClose={() => {}} />
      )
    );
    fireEvent.click(await screen.findByRole("button", { name: /确\s?认\s?通\s?过/ }));
    await waitFor(() =>
      expect(api.reviewNegotiation).toHaveBeenCalledWith("n-1", { action: "approve", review_opinion: null })
    );
  });

  it("老板退回要写意见；显示主管意见", async () => {
    api.finalReviewNegotiation.mockResolvedValue(row({ status: "老板退回" }));
    render(
      wrap(
        <FinalReviewModal
          target={{
            row: row({ status: "待老板审核", reviewer_name: "张主管", review_opinion: "可以" }),
            action: { state: "enabled" },
          }}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByText("主管意见（张主管）")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("退回"));
    expect(await screen.findByText("退回后 PR 改完重提，仍先过主管")).toBeTruthy();
    fireEvent.click(button("确认退回"));
    expect(await screen.findByText("退回要写意见")).toBeTruthy();
    expect(api.finalReviewNegotiation).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("退回意见"), { target: { value: "压价" } });
    fireEvent.click(button("确认退回"));
    await waitFor(() =>
      expect(api.finalReviewNegotiation).toHaveBeenCalledWith("n-1", { action: "return", opinion: "压价" })
    );
  });
});

describe("NegotiationReceiverModal", () => {
  const receiverUi = {
    actions: { receiver_save: { state: "enabled" as const }, receiver_confirm: { state: "enabled" as const } },
    fields: { receiver: { state: "edit" as const } },
  };

  it("未选款时可保留地址但不能直接生成推广单，提供补选款入口", async () => {
    const pending = row({status: "待补收货地址", selection_pending: true, style_id: null, items: [], ui: receiverUi,
      receiver_name: "张三", receiver_phone: "13800000000", receiver_address: "杭州"});
    api.getNegotiation.mockResolvedValue(pending);
    render(wrap(<NegotiationReceiverModal target={{row: pending, action: {state: "enabled"}}} onClose={() => {}} />));
    await screen.findByText("本份合作商品（单品或预设套装）");
    fireEvent.click(button("确认并生成推广单"));
    expect(await screen.findByText("请选择本份合作商品")).toBeTruthy();
    expect(api.confirmNegotiationReceiver).not.toHaveBeenCalled();
    expect(screen.getByRole("combobox", {name: "补选合作商品"})).toBeTruthy();
    expect(screen.queryByRole("combobox", {name: /销售|千牛/})).toBeNull();
  });

  it("带出收货建议；套装全部颜色尺码由录入人补齐后，二次确认生成推广单", async () => {
    useAuthStore.setState({
      user: { id: "u-mgr", username: "mgr", display_name: "张主管", email: null, status: "active", roles: ["pr_manager"] },
    });
    const pending = row({ status: "待补收货地址", ui: receiverUi, items: [item({sku_id: null, color: null, size: null})] });
    api.getNegotiation.mockResolvedValue({
      ...pending,
      receiver_suggestion: {
        receiver_name: "张三",
        receiver_phone: "13800000000",
        receiver_address: "上海市徐汇区",
        source: "promotion",
        source_label: "推广单 DE2610030A1 · 10-03",
      },
    });
    api.confirmNegotiationReceiver.mockResolvedValue(
      row({ status: "已定稿", promotion_id: "p-1", promotion_internal_code: "DE2610100B2" })
    );
    render(wrap(<NegotiationReceiverModal target={{ row: pending, action: { state: "enabled" } }} onClose={() => {}} />));
    expect(await screen.findByText("谈款 PR：王小美（由你代为确认）")).toBeTruthy();
    expect(await screen.findByText("已带出 推广单 DE2610030A1 · 10-03 的收货信息，请核对")).toBeTruthy();
    expect(screen.getByDisplayValue("张三")).toBeTruthy();
    expect(screen.queryByText("颜色尺码未选，推送仓库前补齐即可")).toBeNull();
    fireEvent.click(button("确认并生成推广单"));
    expect(await screen.findByText("请补齐每件衣服的颜色尺码")).toBeTruthy();
    expect(screen.getByText(/本份执行服务费：¥300.00/)).toBeTruthy();
    expect(await screen.findByText("请补齐 STYLE-1 飞狐短裙 的颜色尺码")).toBeTruthy();
    expect(api.confirmNegotiationReceiver).not.toHaveBeenCalled();
    fireEvent.mouseDown(await screen.findByRole("combobox", {name: "STYLE-1 飞狐短裙 颜色尺码"}));
    fireEvent.click(await screen.findByText("黑色 / M", {selector: ".ant-select-item-option-content"}));
    fireEvent.mouseDown(screen.getByRole("combobox", {name: "STYLE-2 飞狐上衣 颜色尺码"}));
    fireEvent.click(await screen.findByText("白色 / S", {selector: ".ant-select-item-option-content"}));

    fireEvent.click(button("确认并生成推广单"));
    expect(await screen.findByText("确认后生成推广单，之后改地址请到推广单上改")).toBeTruthy();
    expect(api.confirmNegotiationReceiver).not.toHaveBeenCalled();
    fireEvent.click(button("确认并生成推广单"));
    await waitFor(() =>
      expect(api.confirmNegotiationReceiver).toHaveBeenCalledWith("n-1", {
        receiver_name: "张三",
        receiver_phone: "13800000000",
        receiver_address: "上海市徐汇区",
        selection: {style_id: "s-1", goods_main_id: "g-1", items: [{style_id: "s-1", sku_id: "k-1"}, {style_id: "s-2", sku_id: "k-2"}]},
      })
    );
    expect(await screen.findByText("已生成推广单 DE2610100B2", { selector: ".ant-modal-confirm-title" })).toBeTruthy();
    expect(button("去推广管理")).toBeTruthy();
  });

  it("本人：不写代确认；三项没填全先标红，不弹二次确认；只有保存权限时不出确认按钮", async () => {
    useAuthStore.setState({
      user: { id: "u-pr", username: "pr", display_name: "王小美", email: null, status: "active", roles: ["pr"] },
    });
    const pending = row({ status: "待补收货地址", receiver_name: "李四", ui: receiverUi });
    api.getNegotiation.mockResolvedValue(pending);
    const view = render(
      wrap(<NegotiationReceiverModal target={{ row: pending, action: { state: "enabled" } }} onClose={() => {}} />)
    );
    expect(await screen.findByDisplayValue("李四")).toBeTruthy();
    expect(screen.queryByText(/由你代为确认/)).toBeNull();
    fireEvent.click(button("确认并生成推广单"));
    await waitFor(() => expect(screen.getAllByText("必填")).toHaveLength(2));
    expect(screen.queryByText("确认后生成推广单，之后改地址请到推广单上改")).toBeNull();
    view.unmount();

    const saveOnly = row({
      id: "n-2",
      status: "待补收货地址",
      ui: { actions: { receiver_save: { state: "enabled" } }, fields: { receiver: { state: "edit" } } },
    });
    api.getNegotiation.mockResolvedValue(saveOnly);
    render(wrap(<NegotiationReceiverModal target={{ row: saveOnly, action: { state: "enabled" } }} onClose={() => {}} />));
    expect(await screen.findByRole("button", { name: /保\s?存/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "确认并生成推广单" })).toBeNull();
  });
});
