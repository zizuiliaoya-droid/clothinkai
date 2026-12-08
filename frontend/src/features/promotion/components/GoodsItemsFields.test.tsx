// @vitest-environment jsdom
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {QueryClient, QueryClientProvider} from "@tanstack/react-query";
import {Form} from "antd";
import {afterEach, beforeAll, expect, it, vi} from "vitest";
import {GoodsItemsFields} from "./GoodsItemsFields";
import {itemsPayload} from "./goodsItemsForm";

const members = [
  {style_id: "260607", component_key: "上衣", allowed_sku_ids: ["MY-M"], display_short_name: "套装", goods_title: "同款套装"},
  {style_id: "260607", component_key: "半裙", allowed_sku_ids: ["BQ-L"], display_short_name: "套装", goods_title: "同款套装"},
];
vi.mock("@/features/product/api", () => ({listSkusByStyle: () => Promise.resolve([
  {id: "MY-M", color: "粉色上衣", size: "M"}, {id: "BQ-L", color: "粉色半裙", size: "L"},
])}));
beforeAll(() => {
  const style = window.getComputedStyle.bind(window);
  window.getComputedStyle = element => style(element);
  Object.defineProperty(window, "matchMedia", {writable: true, value: () => ({matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}})});
});
afterEach(cleanup);

it("同款上衣与半裙显示独立尺码选项并同时提交", async () => {
  const save = vi.fn();
  function Harness() {
    const [form] = Form.useForm();
    return <Form form={form} onFinish={values => save(itemsPayload(members, values.items))}>
      <GoodsItemsFields form={form} members={members} legacy={null} />
      <button type="submit">保存选码</button>
    </Form>;
  }
  render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}><Harness /></QueryClientProvider>);
  fireEvent.mouseDown(screen.getByRole("combobox", {name: "上衣 颜色尺码"}));
  fireEvent.click(await screen.findByText("粉色上衣 / M"));
  expect(screen.queryByText("粉色半裙 / L")).toBeNull();
  fireEvent.mouseDown(screen.getByRole("combobox", {name: "半裙 颜色尺码"}));
  fireEvent.click(await screen.findByText("粉色半裙 / L"));
  fireEvent.click(screen.getByText("保存选码"));
  await waitFor(() => expect(save).toHaveBeenCalledWith([
    {style_id: "260607", component_key: "上衣", sku_id: "MY-M"},
    {style_id: "260607", component_key: "半裙", sku_id: "BQ-L"},
  ]));
});
