// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { getBlogger } from "./api";
import { CooperationAccountLinks } from "./CooperationAccountLinks";
import type { AccountIdentity } from "./accounts";
import type { Blogger } from "./types";

vi.mock("./api", () => ({ getBlogger: vi.fn() }));
const clients: QueryClient[] = [];
afterEach(() => { cleanup(); clients.splice(0).forEach(client => client.clear()); });
beforeEach(() => vi.clearAllMocks());
const accounts: AccountIdentity[] = [
  { account_id: "a", platform: "抖音", account: "douyin-a", nickname: "原约定甲" },
  { account_id: "b", platform: "小红书", account: "xhs-b", nickname: "原约定乙" },
];
function show(props: Partial<React.ComponentProps<typeof CooperationAccountLinks>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } }); clients.push(client);
  const tree = (enabled: boolean) => <QueryClientProvider client={client}><CooperationAccountLinks bloggerId="a" accounts={accounts} {...props} enabled={enabled} /></QueryClientProvider>;
  return { ...render(tree(false)), tree };
}
it("只在展开后读本单约定账号的当前主页，账号改名或同人关联不改变旧身份", async () => {
  vi.mocked(getBlogger).mockImplementation(async id => ({ id, platform: id === "a" ? "抖音" : "小红书", nickname: "后改昵称", xiaohongshu_id: id,
    homepage_url: `https://example.com/current-${id}`, douyin_creator_url: "https://creator.douyin.com/detail/a" } as Blogger));
  const view = show(); expect(getBlogger).not.toHaveBeenCalled();
  view.rerender(view.tree(true));
  await waitFor(() => expect(screen.getAllByRole("link", { name: "打开主页" })).toHaveLength(2));
  expect(screen.getByText("抖音 · 原约定甲 · douyin-a")).toBeInTheDocument();
  expect(screen.queryByText(/后改昵称/)).toBeNull();
  expect(vi.mocked(getBlogger).mock.calls.map(([id]) => id)).toEqual(["a", "b"]);
  expect(screen.getAllByRole("link", { name: "打开主页" }).map(link => link.getAttribute("href"))).toEqual(["https://example.com/current-a", "https://example.com/current-b"]);
  const creator = screen.getByRole("link", { name: "抖音指数 / 达人详情" });
  expect(creator).toHaveAttribute("href", "https://creator.douyin.com/detail/a");
  expect(creator).toHaveAttribute("target", "_blank");
});
it("没有快照的旧单只查询原博主，缺少或无效链接显示未填写", async () => {
  vi.mocked(getBlogger).mockResolvedValue({ id: "a", platform: "抖音", nickname: "甲", xiaohongshu_id: "dy-a", homepage_url: "javascript:alert(1)", douyin_creator_url: null } as Blogger);
  const view = show({ accounts: undefined }); view.rerender(view.tree(true));
  expect(await screen.findByText("抖音 · 甲 · dy-a")).toBeInTheDocument();
  expect(screen.queryAllByRole("link")).toHaveLength(0);
  expect(screen.getAllByText("未填写")).toHaveLength(2);
  expect(getBlogger).toHaveBeenCalledTimes(1);
});
it("表单已有账号选项直接显示主页，不额外读取也不显示未选账号", () => {
  const options = [
    ...accounts.map(a => ({ ...a, id: a.account_id, available_for_new_cooperation: true, homepage_url: `https://example.com/${a.account_id}` })),
    { id: "c", platform: "抖音", account: "c", nickname: "后加账号", available_for_new_cooperation: true, homepage_url: "https://example.com/c" },
  ];
  const view = show({ options }); view.rerender(view.tree(true));
  expect(within(screen.getByLabelText("合作账号主页")).getAllByRole("link")).toHaveLength(2);
  expect(screen.queryByText(/后加账号/)).toBeNull();
  expect(getBlogger).not.toHaveBeenCalled();
});
