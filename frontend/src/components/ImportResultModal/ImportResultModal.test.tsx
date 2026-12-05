import "@testing-library/jest-dom/vitest";
// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import * as api from "@/features/import/api";
import type { ImportBatch, ImportJobNote } from "@/features/import/types";
import { ImportResultModal } from "./ImportResultModal";

vi.mock("@/features/import/api", () => ({
  correctImportRow: vi.fn(),
  getImportBatch: vi.fn(),
  getImportBatchNotes: vi.fn(),
}));

beforeAll(() => {
  const getStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (element: Element) => getStyle(element);
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false, media: query, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});

beforeEach(() => { vi.clearAllMocks(); });
afterEach(cleanup);

function show(items: ImportJobNote[]) {
  vi.mocked(api.getImportBatch).mockResolvedValue({
    id: "batch1", source: "manual_style_sku", original_filename: "商品.xlsx", status: "failed",
    total_rows: items.length, imported: 0, failed: items.filter((row) => row.status === "failed").length,
    filled: 0, skipped: 0, conflicted: 0, warning_count: 0, filled_objects: 0, pending_conflicts: 0,
  } as ImportBatch);
  vi.mocked(api.getImportBatchNotes).mockResolvedValue({
    items, total: items.length, page: 1, page_size: 10,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ImportResultModal open batchId="batch1" onClose={() => {}} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it("六行失败都显示具体原因，主图未找到款式只作为另列的附加结果", async () => {
  const items: ImportJobNote[] = Array.from({ length: 6 }, (_, index) => ({
    row_number: index + 1, status: "failed", error_detail: "RowValidationError: 商品编码为必填项",
    warnings: [], filled: [], image: index === 0 || index === 3
      ? { status: "skipped", style_code: index === 0 ? "TEST-A" : "TEST-B", reason: "未找到款式" }
      : null,
  }));
  show(items);
  const reasons = await screen.findAllByText("商品编码为必填项");
  expect(reasons).toHaveLength(6);
  expect(screen.queryByText(/RowValidationError:/)).toBeNull();
  expect(screen.getByRole("columnheader", { name: "失败原因" })).toBeTruthy();
  expect(screen.getAllByText("未找到款式")).toHaveLength(2);
  for (const [index, reason] of reasons.entries()) {
    const row = within(reason.closest("tr")!);
    expect(row.getByText(String(index + 1))).toBeTruthy();
    expect(row.getByText("失败")).toBeTruthy();
    expect(row.queryAllByText("未找到款式")).toHaveLength(index === 0 || index === 3 ? 1 : 0);
  }
});

it("失败原因为空时明确提示，成功补空行保留提示和补空明细", async () => {
  show([
    { row_number: 1, status: "failed", error_detail: null, warnings: [], filled: [], image: null },
    {
      row_number: 2, status: "filled", error_detail: null, warnings: ["已有主图保留"],
      filled: [{ object_type: "sku", object_label: "SKU-1", fields: ["base_price"] }], image: null,
    },
  ]);
  expect(await screen.findByText("未记录具体原因")).toBeTruthy();
  expect(screen.getByText("已有主图保留")).toBeTruthy();
  expect(screen.getByText(/SKU-1：/)).toBeTruthy();
  expect(screen.getByText("仅补空")).toBeTruthy();
});

it("旧批次零行失败且未存摘要时仍明确告知未读到数据", async () => {
  show([]);
  expect(await screen.findByText("未读取到有效数据。请检查工作表和表头，或到导入记录查看并重试。")).toBeTruthy();
  expect(screen.getByText("批次处理失败原因")).toBeTruthy();
});

it("补齐只提交选中失败行，失败响应保留输入并可重试", async () => {
  show([{ row_number: 8, status: "failed", error_detail: "规格不能为空", warnings: [], filled: [], image: null,
    correction: { style_code: "S1", sku_code: "K8", color: "蓝", size: null, can_correct: true } }]);
  fireEvent.click(await screen.findByRole("button", { name: "补齐 / 跳过" }));
  fireEvent.change(screen.getByLabelText("尺码"), { target: { value: "L" } });
  vi.mocked(api.correctImportRow).mockRejectedValueOnce(new Error("网络失败"));
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() => expect(api.correctImportRow).toHaveBeenCalledWith("batch1", 8,
    { action: "correct", color: "蓝", size: "L", reason: "补齐真实颜色/尺码" }));
  expect(screen.getByLabelText("尺码")).toHaveValue("L");
  await waitFor(() => expect(screen.getByRole("button", { name: /保\s*存/ })).not.toBeDisabled());
  vi.mocked(api.correctImportRow).mockResolvedValueOnce({} as ImportBatch);
  fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));
  await waitFor(() => expect(api.correctImportRow).toHaveBeenCalledTimes(2));
});
