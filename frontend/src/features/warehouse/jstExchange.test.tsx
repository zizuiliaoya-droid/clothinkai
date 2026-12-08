// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { BatchShipPushButton, JstExportButton, JstImportButton } from "./components/JstExchange";
import { batchShipPush, exportJst, getJstSettings, importJst } from "./jstApi";

vi.mock("./jstApi", () => ({batchShipPush: vi.fn(), exportJst: vi.fn(), getJstSettings: vi.fn(), importJst: vi.fn()}));
beforeAll(() => {
  const style = window.getComputedStyle.bind(window);
  window.getComputedStyle = elt => style(elt);
  window.matchMedia = vi.fn().mockImplementation(query => ({matches: false, media: query, addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn()}));
  URL.createObjectURL = vi.fn().mockReturnValue("blob:synthetic");
  URL.revokeObjectURL = vi.fn();
});
beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);
function show(ui: React.ReactElement) {
  return render(<QueryClientProvider client={new QueryClient({defaultOptions: {queries: {retry: false}}})}>{ui}</QueryClientProvider>);
}

it("导出首次不默认金额或已付款，必须明确填写配置", async () => {
  vi.mocked(getJstSettings).mockResolvedValue(null);
  show(<JstExportButton ids={["p1"]} />);
  fireEvent.click(screen.getByRole("button", {name: /导出聚水潭订单/}));
  fireEvent.click(await screen.findByRole("button", {name: /导出 XLS/}));
  await waitFor(() => expect(screen.getAllByText(/Please|请选择|请输入/).length).toBeGreaterThan(0));
  expect(exportJst).not.toHaveBeenCalled();
  expect(screen.queryByText("实际付款时间")).toBeNull();
});

it("已保存的租户配置带出，付款时间仍须本次填写", async () => {
  vi.mocked(getJstSettings).mockResolvedValue({shop_name: "合成店", buyer_prefix: "寄样", price_mode: "sku_base_price", payment_state: "paid"});
  show(<JstExportButton ids={["p1"]} />);
  fireEvent.click(screen.getByRole("button", {name: /导出聚水潭订单/}));
  expect(await screen.findByDisplayValue("合成店")).toBeTruthy();
  expect(screen.getByText("实际付款时间")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", {name: /导出 XLS/}));
  await waitFor(() => expect(screen.getByText(/Please enter 实际付款时间|请输入实际付款时间/)).toBeTruthy());
  expect(exportJst).not.toHaveBeenCalled();
});

it("批量先预览，确认才推送，并显示失败行", async () => {
  vi.mocked(batchShipPush).mockResolvedValueOnce([
    {id: "p1", internal_code: "DE1", status: "ready", message: "资料齐全"},
    {id: "p2", internal_code: "DE2", status: "failed", message: "缺少尺码"},
  ]).mockResolvedValueOnce([{id: "p1", internal_code: "DE1", status: "success", message: "已推送"}]);
  const done = vi.fn();
  show(<BatchShipPushButton ids={["p1", "p2"]} onDone={done} />);
  fireEvent.click(screen.getByRole("button", {name: /批量推送仓库/}));
  expect(await screen.findByText("缺少尺码")).toBeTruthy();
  expect(batchShipPush).toHaveBeenCalledWith(["p1", "p2"], true);
  expect(done).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: /确认推送 1 单/}));
  await waitFor(() => expect(batchShipPush).toHaveBeenLastCalledWith(["p1"], false));
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
});

it("回传默认仅登记单号，不自动确认已发货", async () => {
  vi.mocked(importJst).mockResolvedValue([{id: "p1", internal_code: "DE1", status: "success", message: "仅登记单号"}]);
  show(<JstImportButton couriers={["顺丰"]} />);
  fireEvent.click(screen.getByRole("button", {name: /导入聚水潭发货结果/}));
  const checkbox = screen.getByRole("checkbox", {name: /确认文件中的订单已经实际发货/});
  expect((checkbox as HTMLInputElement).checked).toBe(false);
  const file = new File(["synthetic"], "回传.xlsx");
  fireEvent.change(document.querySelector('input[type="file"]')!, {target: {files: [file]}});
  await waitFor(() => expect(screen.getByText("回传.xlsx")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", {name: /开始导入/}));
  await waitFor(() => expect(importJst).toHaveBeenCalledWith(expect.objectContaining({name: "回传.xlsx"}), undefined, false));
  expect(await screen.findByText("仅登记单号")).toBeTruthy();
});
