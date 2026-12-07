// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Promotion, PlatformPost } from "../types";
import { PromotionPublishLinks } from "./PromotionPublishLinks";

afterEach(cleanup);

const post = (id: string, platform = "抖音", url: string | null = `https://example.test/${id}`): PlatformPost => ({
  id, account_id: id, platform, account: `账号${id}`, nickname: `昵称${id}`, publish_url: url, is_primary: id === "a",
});
function row(over: Partial<Promotion> = {}): Promotion {
  return { platform: "抖音", publish_status: "未发布", publish_url: null, ...over } as Promotion;
}

describe("推广列表逐账号发文链接", () => {
  it("主表和主账号同一发文去重，同平台双账号保留", () => {
    render(<PromotionPublishLinks promotion={row({publish_url: "https://example.test/a", platform_posts: [post("a"), post("b")]})} />);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveAttribute("href", "https://example.test/a");
    expect(links[1]).toHaveAccessibleName("抖音 · 昵称b · 账号b");
  });
  it("跨平台分别显示，部分已发不依赖整单已发布状态", () => {
    const {rerender} = render(<PromotionPublishLinks promotion={row({platform_posts: [post("a", "小红书"), post("b", "抖音")]})} />);
    expect(screen.getAllByRole("link")).toHaveLength(2);
    rerender(<PromotionPublishLinks promotion={row({platform_posts: [post("a", "小红书", null), post("b", "抖音")]})} />);
    expect(screen.getAllByRole("link")).toHaveLength(1);
    expect(screen.getByRole("link")).toHaveAccessibleName("抖音 · 昵称b · 账号b");
  });
  it("旧主链接可点且不触发行抽屉", () => {
    const onRow = vi.fn();
    render(<div onClick={onRow}><PromotionPublishLinks promotion={row({publish_url: "https://example.test/legacy"})} /></div>);
    const link = screen.getByRole("link");
    fireEvent.click(link);
    expect(onRow).not.toHaveBeenCalled();
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });
  it("不同账号即使URL相同仍保留，非法协议不能点击", () => {
    const {rerender} = render(<PromotionPublishLinks promotion={row({platform_posts: [post("a"), post("b", "抖音", "https://example.test/a")]})} />);
    expect(screen.getAllByRole("link")).toHaveLength(2);
    rerender(<PromotionPublishLinks promotion={row({publish_url: "javascript:alert(1)", platform_posts: [post("a", "抖音", "javascript:alert(1)")]})} />);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});
