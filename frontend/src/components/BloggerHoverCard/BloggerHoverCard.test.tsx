// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { bloggerCooperationHistory } from "@/features/negotiation/api";
import { bloggerRetrospectives } from "@/features/promotion/api";
import type { BloggerCooperationHistory } from "@/features/negotiation/types";
import type { Retrospective } from "@/features/promotion/types";
import { BloggerHoverCard } from "./BloggerHoverCard";

vi.mock("@/features/negotiation/api", () => ({ bloggerCooperationHistory: vi.fn() }));
vi.mock("@/features/promotion/api", () => ({ bloggerRetrospectives: vi.fn() }));
vi.mock("@/features/blogger/CooperationAccountLinks", () => ({ CooperationAccountLinks: () => <div>合作账号主页</div> }));
vi.mock("./BloggerWorks", () => ({ BloggerWorks: () => <div>作品与采集记录</div> }));
vi.mock("./BloggerAudience", () => ({ BloggerAudience: () => <div>粉丝画像</div> }));
vi.mock("./NegotiationRejections", () => ({ NegotiationRejections: () => null }));
const clients: QueryClient[] = [];
beforeAll(() => {
  const style = window.getComputedStyle.bind(window); window.getComputedStyle = el => style(el);
  Object.defineProperty(window, "matchMedia", { writable: true, value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }) });
});
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(bloggerCooperationHistory).mockResolvedValue({ total_cooperations: 1, items: [{ promotion_id: "p1", style_code: "TEST-A", cooperation_date: "2026-12-01", publish_status: "已发布", like_count: 120, cpl: "2.50" }] } as BloggerCooperationHistory);
  vi.mocked(bloggerRetrospectives).mockResolvedValue([]);
});
afterEach(() => { cleanup(); clients.splice(0).forEach(client => client.clear()); });
function show(hideHistoryMetrics = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } }); clients.push(client);
  render(<QueryClientProvider client={client}><BloggerHoverCard bloggerId="a" hideHistoryMetrics={hideHistoryMetrics}>博主资料</BloggerHoverCard></QueryClientProvider>);
}
it.each([true, false])("点击展开资料，谈款精简=%s仅影响历史合作指标，不影响作品入口", async hidden => {
  show(hidden);
  const trigger = screen.getByRole("button", { name: "博主资料" });
  fireEvent.mouseEnter(trigger);
  expect(bloggerCooperationHistory).not.toHaveBeenCalled();
  expect(bloggerRetrospectives).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.click(trigger);
  await screen.findByText("TEST-A");
  const table = screen.getByRole("table");
  expect(within(table).queryByRole("columnheader", { name: "点赞" }) !== null).toBe(!hidden);
  expect(within(table).queryByRole("columnheader", { name: "单赞成本" }) !== null).toBe(!hidden);
  expect(within(screen.getByRole("dialog")).getByText("作品与采集记录")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(trigger);
  expect(await screen.findByText("TEST-A")).toBeInTheDocument();
});
it("复盘按具体账号展示快照链接；旧记录说明当前登记来源，缺失不伪造链接", async () => {
  const base = { blogger_id: "a", promotion_id: "p", created_at: "2026-12-03T00:00:00Z" };
  vi.mocked(bloggerRetrospectives).mockResolvedValue([
    { ...base, id: "r1", content: "双账号复盘", publish_links_source: "snapshot", publish_links: [
      { account_id: "a", platform: "抖音", account: "dy-a", nickname: "甲", is_primary: true, publish_url: "https://example.com/then-a" },
      { account_id: "b", platform: "抖音", account: "dy-b", nickname: "乙", is_primary: false, publish_url: "https://example.com/then-b" },
    ] },
    { ...base, id: "r2", content: "历史复盘", publish_links_source: "current", publish_links: [{ account_id: null, platform: "小红书", account: "xhs", nickname: null, is_primary: true, publish_url: "https://example.com/current" }] },
    { ...base, id: "r3", content: "未登记复盘", publish_links_source: "missing", publish_links: [] },
  ] as Retrospective[]);
  show(true); fireEvent.click(screen.getByRole("button", { name: "博主资料" }));
  expect(await screen.findByRole("link", { name: "抖音发文 · 甲（dy-a）" })).toHaveAttribute("href", "https://example.com/then-a");
  expect(screen.getByRole("link", { name: "抖音发文 · 乙（dy-b）" })).toHaveAttribute("href", "https://example.com/then-b");
  expect(screen.getByText("当前登记链接")).toBeInTheDocument();
  expect(screen.getByText("发文链接未登记")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "小红书发文 · xhs" })).toHaveAttribute("target", "_blank");
});
