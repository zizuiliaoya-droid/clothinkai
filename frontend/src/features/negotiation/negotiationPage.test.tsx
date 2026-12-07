// @vitest-environment jsdom
// 谈款页列表：状态 Tab +「超时 N」、列、操作菜单按 row.ui、新建按页级 ui、超时行高亮。
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { UiState } from "@/features/flow/keys";
import type { Negotiation, NegotiationItem, NegotiationPage as NegotiationPageData } from "./types";
import type { NegotiationFormTarget } from "./components/NegotiationFormModal";
vi.mock("@/features/negotiation/components/NegotiationFormModal", () => ({
  NegotiationFormModal: ({ target }: { target: NegotiationFormTarget | null }) =>
    target ? <div aria-label="谈款编辑目标">{target.editing?.id ?? "新建"}</div> : null,
}));

const listMock = vi.fn();
const countsMock = vi.fn();
const submitMock = vi.fn();
const detailMock = vi.fn();
vi.mock("@/features/negotiation/api", () => ({
  listNegotiations: (...args: unknown[]) => listMock(...args),
  getNegotiation: (...args: unknown[]) => detailMock(...args),
  negotiationStatusCounts: (...args: unknown[]) => countsMock(...args),
  submitNegotiation: (...args: unknown[]) => submitMock(...args),
  createNegotiation: vi.fn(),
  updateNegotiation: vi.fn(),
  bloggerCooperationHistory: vi.fn().mockResolvedValue({ total_cooperations: 0, items: [], total_rejections: 0, rejections: [] }),
}));

vi.mock("@/features/blogger/api", async (original) => ({
  ...await original<typeof import("@/features/blogger/api")>(),
  getBlogger: vi.fn().mockResolvedValue({ id: "b-1", nickname: "小美", platform: "小红书", xiaohongshu_id: "xiaomei" }),
}));
vi.mock("@/features/promotion/api", async (original) => ({
  ...await original<typeof import("@/features/promotion/api")>(),
  bloggerRetrospectives: vi.fn().mockResolvedValue([]),
}));

const lineEventsMock = vi.fn();
vi.mock("@/features/flow/api", () => ({
  LINE_EVENTS_ALL: ["line-events"],
  lineEventsKey: (id: string | null) => ["line-events", id],
  getLineEvents: (...args: unknown[]) => lineEventsMock(...args),
  postLineComment: vi.fn(),
}));

import { NegotiationPage } from "@/pages/NegotiationPage";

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

// 花括号不能省：beforeEach 返回的函数会被当成清理函数
beforeEach(() => {
  listMock.mockReset();
  countsMock.mockReset();
  submitMock.mockReset();
  detailMock.mockReset();
  detailMock.mockResolvedValue(row());
  lineEventsMock.mockReset();
  countsMock.mockResolvedValue({});
  lineEventsMock.mockResolvedValue({
    line_id: "l-1",
    negotiation: { id: "n-1", status: "主管待审" },
    promotion: null,
    next_step: { text: "等主管审核谈款", who: "PR 主管" },
    events: [],
    hidden_segments: [],
    legacy: [],
    truncated: false,
    ui: { actions: {} },
  });
});
afterEach(cleanup);

const GOODS_CODE = "GM-20261001";
const SKU_CODE = "SKU-7788-BLK-M";

function item(over: Partial<NegotiationItem> = {}): NegotiationItem {
  return {
    id: "i-1",
    style_id: "s-1",
    style_code: "ST-001",
    display_short_name: "飞狐短裙",
    goods_title: "2026秋冬法式复古高腰A字半身裙",
    sku_id: "k-1",
    color: "黑色",
    size: "M",
    style_main_image_url: null,
    ...over,
  };
}

const PR_UI: UiState = {
  actions: { edit: { state: "enabled" }, submit: { state: "enabled" } },
  edits: ["basic"],
};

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
    goods_title: "2026秋冬法式复古高腰A字半身裙",
    goods_is_suit: false,
    pr_id: "u-pr",
    pr_name: "王小美",
    promotion_id: null,
    promotion_internal_code: null,
    cooperation_mode: "寄拍",
    platform: "小红书",
    scheduled_publish_date: "2026-10-20",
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
    display_short_name: "飞狐短裙",
    items: [item()],
    overdue: false,
    overdue_hours: null,
    receiver_suggestion: null,
    others_in_progress: null,
    ui: PR_UI,
    created_at: "2026-10-10T08:00:00+08:00",
    updated_at: "2026-10-10T08:00:00+08:00",
    ...over,
  };
}

function pageOf(rows: Negotiation[], ui: UiState = { actions: { create: { state: "enabled" } } }): NegotiationPageData {
  return { items: rows, total: rows.length, page: 1, page_size: 20, ui };
}

function renderPage(url = "/negotiations") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[url]}>
      <QueryClientProvider client={client}>
        <NegotiationPage />
      </QueryClientProvider>
    </MemoryRouter>
  );
}

async function openMenu(index = 0): Promise<string[]> {
  const buttons = await screen.findAllByRole("button", { name: /操作/ });
  fireEvent.click(buttons[index]);
  const items = await screen.findAllByRole("menuitem");
  return items.map((el) => el.textContent ?? "");
}

describe("NegotiationPage", () => {
  it("已保存备注可从列表点击查看，抽屉读取完整多行文字且不改变发布状态", async () => {
    listMock.mockResolvedValue(pageOf([row({remark: "历史约稿：已发文", status: "已定稿", ui: {actions: {}}})]));
    const remark = "历史约稿：已发文\n仍需补发文链接 <script>不要执行</script>";
    detailMock.mockResolvedValue(row({remark, status: "已定稿", ui: {actions: {}}}));
    renderPage();
    expect(await screen.findByText("历史约稿：已发文")).toBeTruthy();
    const trigger = screen.getByRole("button", {name: "查看备注"});
    expect(trigger.tabIndex).toBe(0);
    fireEvent.click(trigger);
    const panel = await screen.findByRole("region", {name: "谈款备注"});
    await waitFor(() => expect(panel.textContent).toContain(remark));
    const text = panel.querySelector(".ant-typography:last-child") as HTMLElement;
    expect(text.style.whiteSpace).toBe("pre-wrap");
    expect(panel.querySelector("script")).toBeNull();
    expect(detailMock).toHaveBeenCalledWith("n-1");
    expect(submitMock).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", {name: /操作/})).toBeNull();
  });

  it("主线拒绝访问时不加载备注，空备注没有查看按钮", async () => {
    listMock.mockResolvedValue(pageOf([row({remark: "旧列表中的备注"}), row({id: "n-2", remark: "  \n "})]));
    lineEventsMock.mockRejectedValue({response: {status: 403}});
    renderPage();
    const triggers = await screen.findAllByRole("button", {name: "查看备注"});
    expect(triggers).toHaveLength(1);
    fireEvent.click(triggers[0]);
    expect(await screen.findByText(/看不到这条记录/)).toBeTruthy();
    expect(screen.queryByRole("region", {name: "谈款备注"})).toBeNull();
    expect(detailMock).not.toHaveBeenCalled();
  });

  it("备注详情加载失败时不在抽屉中回显旧行备注", async () => {
    listMock.mockResolvedValue(pageOf([row({remark: "旧列表备注"})]));
    detailMock.mockRejectedValue({response: {status: 403}});
    renderPage();
    fireEvent.click(await screen.findByRole("button", {name: "查看备注"}));
    const panel = await screen.findByRole("region", {name: "谈款备注"});
    expect(await within(panel).findByText("备注加载失败，请关闭后重试")).toBeTruthy();
    expect(panel.textContent).not.toContain("旧列表备注");
  });

  it("通知深链不依赖列表所在页，并把待跟进筛选传给接口", async () => {
    const id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    listMock.mockResolvedValue(pageOf([]));
    countsMock.mockResolvedValue({});
    detailMock.mockResolvedValue(row({ id }));
    renderPage(`/negotiations?id=${id}&needs_follow_up=true`);
    await waitFor(() => expect(detailMock).toHaveBeenCalledWith(id));
    await waitFor(() => expect(document.querySelector(".ant-drawer-open")).toBeTruthy());
    expect(listMock).toHaveBeenLastCalledWith(expect.objectContaining({ needs_follow_up: true }));
  });

  it("无权打开的通知目标不影响列表且不自动标读", async () => {
    const id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    listMock.mockResolvedValue(pageOf([])); countsMock.mockResolvedValue({});
    detailMock.mockRejectedValue({ response: { status: 403 } });
    renderPage(`/negotiations?id=${id}`);
    expect(await screen.findByText(/无法打开谈款详情/)).toBeTruthy();
    expect(document.querySelector(".ant-drawer-open")).toBeNull();
  });
  it("9 个 Tab（包含已取消），默认不带状态；「超时 N」= 主管待审 + overdue_only", async () => {
    listMock.mockResolvedValue(pageOf([row()]));
    countsMock.mockResolvedValue({ 主管待审: 5, 主管待审超时: 3, 草稿: 1 });
    renderPage();
    for (const label of ["全部", "主管待审", "待老板审核", "老板退回", "待补收货地址", "审批未通过", "已定稿", "已取消"]) {
      expect((await screen.findAllByText(label)).length).toBeGreaterThan(0);
    }
    expect(screen.getAllByText("草稿").length).toBeGreaterThan(0);
    expect(listMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ status: undefined, overdue_only: undefined, page: 1 })
    );

    fireEvent.click(await screen.findByRole("button", { name: /只看超 36 小时的主管待审（3 条）/ }));
    await waitFor(() =>
      expect(listMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "主管待审", overdue_only: true, page: 1 })
      )
    );
    expect(screen.getByText("只看主管待审超 36 小时")).toBeTruthy();
  });

  it("主管待审 Tab 的数字角标排在「超时 N」后面，不被它盖住", async () => {
    listMock.mockResolvedValue(pageOf([row()]));
    countsMock.mockResolvedValue({ 主管待审: 5, 主管待审超时: 3 });
    renderPage();
    const overdue = await screen.findByRole("button", { name: /只看超 36 小时的主管待审（3 条）/ });
    const tab = overdue.closest(".ant-tabs-tab") as HTMLElement;
    const count = tab.querySelector(".ant-badge-count") as HTMLElement;
    expect(count.getAttribute("title")).toBe("5");
    // 角标浮在包裹内容的右上角、向外溢出：只有「超时 N」也在包裹里，溢出才落进 Tab 间距而不是压在 Tag 上
    expect(count.closest(".ant-badge")?.contains(overdue)).toBe(true);
    expect(overdue.compareDocumentPosition(count) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("没有超时不出「超时」角标", async () => {
    listMock.mockResolvedValue(pageOf([row()]));
    countsMock.mockResolvedValue({ 主管待审: 2, 主管待审超时: 0 });
    renderPage();
    expect(await screen.findByText("小美")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /只看超 36 小时/ })).toBeNull();
  });

  it("商品列：简称 + 套装 Tag + 成员颜色尺码；状态 Tag 用界面文案；超时行有文字 Tag 与浅红底；不出编码", async () => {
    listMock.mockResolvedValue(
      pageOf([
        row({
          id: "n-suit",
          goods_is_suit: true,
          display_short_name: "飞狐套装",
          status: "主管待审",
          overdue: true,
          overdue_hours: 40,
          items: [
            item({ sku_id: SKU_CODE }),
            item({ id: "i-2", style_id: "s-2", display_short_name: "飞狐上衣", sku_id: null, color: null, size: null }),
          ],
          ui: { actions: {}, edits: [] },
        }),
        row({ id: "n-single", status: "审核驳回", ui: PR_UI }),
      ])
    );
    renderPage();
    expect(await screen.findByText("飞狐套装")).toBeTruthy();
    expect(screen.getByText("套装")).toBeTruthy();
    expect(screen.getByText("飞狐短裙 · 黑色 / M")).toBeTruthy();
    expect(screen.getByText("飞狐上衣 · 颜色尺码未选")).toBeTruthy();
    expect(screen.getByText("黑色 / M")).toBeTruthy();
    expect(screen.getByText("谈款中 · 主管待审")).toBeTruthy();
    expect(screen.getAllByText("审批未通过").length).toBeGreaterThan(0);

    const overdueTag = screen.getByText("超 36 小时");
    const tr = overdueTag.closest("tr");
    expect(tr?.className).toContain("negotiation-row-overdue");
    // 超时行同样可点开抽屉（行 className 与高亮叠加，不互相覆盖）
    expect(tr?.className).toContain("line-row");
    const single = screen.getByText("黑色 / M").closest("tr");
    expect(single?.className).not.toContain("negotiation-row-overdue");

    expect(document.body.textContent).not.toContain(GOODS_CODE);
    expect(document.body.textContent).not.toContain(SKU_CODE);
    expect(document.body.textContent).not.toContain("ST-001");
  });

  it("操作菜单只列 row.ui 里有的动作，按固定顺序；禁用项把原因写进文字", async () => {
    listMock.mockResolvedValue(
      pageOf([
        row({
          status: "主管待审",
          ui: {
            actions: {
              manager_review: { state: "disabled", reason: "第一级由 PR 主管审核，管理员不能代做" },
            },
            edits: [],
          },
        }),
      ])
    );
    renderPage();
    expect(await openMenu()).toEqual(["主管审核（第一级由 PR 主管审核，管理员不能代做）"]);
    const item = screen.getByRole("menuitem");
    expect(item.getAttribute("aria-disabled")).toBe("true");
  });

  it("草稿本人：编辑、提交审核；提交调接口", async () => {
    listMock.mockResolvedValue(pageOf([row()]));
    submitMock.mockResolvedValue(row({ status: "主管待审" }));
    renderPage();
    expect(await openMenu()).toEqual(["编辑", "提交审核"]);
    fireEvent.click(screen.getByText("提交审核"));
    await waitFor(() => expect(submitMock).toHaveBeenCalledWith("n-1"));
  });

  it("审批未通过只有原单修改重提入口，旧copy动作也不显示", async () => {
    listMock.mockResolvedValue(pageOf([row({ status: "审核驳回", review_opinion: "报价偏高", ui: { actions: { edit: { state: "enabled" }, submit: { state: "enabled" }, copy: { state: "enabled" } } } })]));
    renderPage();
    expect(await openMenu()).toEqual(["修改并重新提交"]);
    expect(screen.queryByText("复制为新谈款")).toBeNull();
    expect(screen.getByText("7 天内未重提自动取消")).toBeTruthy();
    fireEvent.click(screen.getByText("修改并重新提交"));
    expect(screen.getByLabelText("谈款编辑目标").textContent).toBe("n-1");
    expect(submitMock).not.toHaveBeenCalled();
  });

  it("已取消可筛选、查看历史，不能编辑或重新提交", async () => {
    listMock.mockResolvedValue(pageOf([row({ status: "已取消", review_opinion: "报价偏高", ui: { actions: {}, edits: [] } })]));
    lineEventsMock.mockResolvedValue({ line_id: "l-1", negotiation: { id: "n-1", status: "已取消" }, promotion: null, next_step: null,
      events: [{ seq: 1, event_type: "negotiation.manager_rejected", group: "谈款", created_at: "2026-11-09T02:00:00Z", actor: { display_name: "李主管" }, from_state: "主管待审", to_state: "审核驳回", note: "报价偏高", attachment: null, payload: {} }], hidden_segments: [], legacy: [], truncated: false, ui: { actions: {} } });
    renderPage();
    await screen.findByText("小美");
    expect(screen.queryByRole("button", { name: /操作/ })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "已取消" }));
    await waitFor(() => expect(listMock).toHaveBeenLastCalledWith(expect.objectContaining({ status: "已取消" })));
    fireEvent.click((await screen.findAllByText("飞狐短裙"))[0]);
    expect(await screen.findByText("报价偏高")).toBeTruthy();
    expect(submitMock).not.toHaveBeenCalled();
  });

  it("本页所有行都没有动作（财务、运营）：整列「操作」不显示", async () => {
    listMock.mockResolvedValue(
      pageOf([row({ ui: { actions: {}, edits: [] } }), row({ id: "n-2", ui: null })], { actions: {} })
    );
    renderPage();
    expect(await screen.findAllByText("小美")).toHaveLength(2);
    expect(screen.queryByText("操作")).toBeNull();
    expect(screen.queryByRole("button", { name: /操作/ })).toBeNull();
  });

  it("点一行开主线抽屉（按 line_id 拉时间线）；点操作列、博主不开；Enter 也能开", async () => {
    listMock.mockResolvedValue(pageOf([row({ status: "主管待审" })]));
    renderPage();
    const name = (await screen.findAllByText("飞狐短裙"))[0];
    const tr = name.closest("tr") as HTMLElement;
    expect(tr.className).toContain("line-row");
    expect(tr.tabIndex).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: /操作/ }));
    fireEvent.click(screen.getByText("小美"));
    expect(lineEventsMock).not.toHaveBeenCalled();
    const profile = screen.getByRole("dialog");
    expect(within(profile).getByText("小美")).toBeTruthy();
    expect(within(profile).getByRole("button", { name: "作品与采集记录" })).toBeTruthy();
    fireEvent.click(within(profile).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(name);
    await waitFor(() => expect(lineEventsMock).toHaveBeenCalledWith("l-1"));
    expect(await screen.findByText(/等主管审核谈款/)).toBeTruthy();
    expect(document.querySelector(".ant-drawer-open")).toBeTruthy();
    expect(document.body.textContent).not.toContain(GOODS_CODE);

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    lineEventsMock.mockClear();
    fireEvent.keyDown(tr, { key: "Enter" });
    await waitFor(() => expect(lineEventsMock).toHaveBeenCalledWith("l-1"));
  });

  it("新建谈款按页级 ui：可点 / 禁用 + 原因可见 / 不出现", async () => {
    listMock.mockResolvedValue(pageOf([row()]));
    const first = renderPage();
    const enabled = await screen.findByRole("button", { name: /新建谈款/ });
    expect((enabled as HTMLButtonElement).disabled).toBe(false);
    first.unmount();

    listMock.mockResolvedValue(
      pageOf([row()], { actions: { create: { state: "disabled", reason: "管理员建的谈款没人能定稿" } } })
    );
    const second = renderPage();
    const disabled = await screen.findByRole("button", { name: /新建谈款/ });
    expect((disabled as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("管理员建的谈款没人能定稿")).toBeTruthy();
    second.unmount();

    listMock.mockResolvedValue(pageOf([row()], { actions: {} }));
    renderPage();
    expect(await screen.findByText("小美")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /新建谈款/ })).toBeNull();
  });
});
