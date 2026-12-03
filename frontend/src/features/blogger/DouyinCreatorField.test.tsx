// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { Form, Input } from "antd";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { DouyinCreatorField } from "./DouyinCreatorField";

beforeAll(() => {
  const style = window.getComputedStyle.bind(window); window.getComputedStyle = el => style(el);
  Object.defineProperty(window, "matchMedia", { writable: true, value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }) });
});
afterEach(cleanup);
it("抖音后台主页与公开主页分别保存，拒绝非网址，留空不阻塞", async () => {
  const save = vi.fn();
  render(<Form onFinish={save}><Form.Item name="homepage_url" initialValue="https://example.com/public"><Input aria-label="公开主页" /></Form.Item><DouyinCreatorField platform="抖音" /><button type="submit">保存</button></Form>);
  const field = screen.getByLabelText("抖音后台主页（抖音指数）");
  fireEvent.change(field, {target: {value: "不是网址"}}); fireEvent.click(screen.getByRole("button", {name: "保存"}));
  await screen.findByText("请填写有效的 http/https 完整地址"); expect(save).not.toHaveBeenCalled();
  fireEvent.change(field, {target: {value: "https://creator.douyin.com/detail/123?from=profile"}}); fireEvent.click(screen.getByRole("button", {name: "保存"}));
  await waitFor(() => expect(save).toHaveBeenCalledWith({homepage_url: "https://example.com/public", douyin_creator_url: "https://creator.douyin.com/detail/123?from=profile"}));
  fireEvent.change(field, {target: {value: ""}}); fireEvent.click(screen.getByRole("button", {name: "保存"}));
  await waitFor(() => expect(save).toHaveBeenLastCalledWith({homepage_url: "https://example.com/public", douyin_creator_url: ""}));
});
it("其他平台不展示抖音后台主页输入", () => {
  render(<Form><DouyinCreatorField platform="小红书" /></Form>);
  expect(screen.queryByLabelText("抖音后台主页（抖音指数）")).toBeNull();
});
