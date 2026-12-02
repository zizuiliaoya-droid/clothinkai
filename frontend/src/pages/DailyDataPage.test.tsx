// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import * as api from "@/features/import/api";
import type { ImportBatch } from "@/features/import/types";
import { DailyDataPage } from "./DailyDataPage";

vi.mock("@/features/import/api", () => ({
  uploadImportFile: vi.fn(), downloadImportTemplate: vi.fn(),
  getImportBatch: vi.fn(), getImportBatchNotes: vi.fn(),
}));

beforeAll(() => {
  const getStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (element: Element) => getStyle(element);
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false, media: query, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getImportBatchNotes).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 });
});
afterEach(() => { cleanup(); message.destroy(); });

const emptyPage = { items: [], total: 0, page: 1, page_size: 50 };
const processingBatch = {
  id: "batch1", source: "wanxiangtai", original_filename: "日报.xlsx", status: "processing",
  total_rows: 0, imported: 0, failed: 0, filled: 0, skipped: 0, conflicted: 0,
  warning_count: 0, filled_objects: 0, pending_conflicts: 0, error_summary: null,
} as ImportBatch;

function show(source = "wanxiangtai", queryKey = "ad-daily") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const fetchFn = vi.fn().mockResolvedValue(emptyPage);
  const view = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <DailyDataPage<{ id: string; platform_id: string }>
          title="日报" queryKey={queryKey} fetchFn={fetchFn} totalCols={72}
          typedColumns={[{ title: "主体ID", dataIndex: "platform_id" }]}
          importSource={source}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...view, client, fetchFn };
}

function upload(container: HTMLElement) {
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [new File(["data"], "日报.xlsx")] },
  });
}

it.each([["wanxiangtai", "ad-daily"], ["qianniu", "qianniu"]])(
  "%s 上传打开处理进度，完成后自动重新读取日报列表",
  async (source, queryKey) => {
    const batch = { ...processingBatch, source };
    vi.mocked(api.uploadImportFile).mockResolvedValue({ batch_id: batch.id, source, status: "processing" });
    vi.mocked(api.getImportBatch).mockResolvedValue(batch);
    const { container, client, fetchFn } = show(source, queryKey);
    await waitFor(() => expect(fetchFn).toHaveBeenCalledOnce());
    upload(container);
    await screen.findByText(/正在处理「日报.xlsx」/);
    expect(api.uploadImportFile).toHaveBeenCalledWith(source, expect.any(File));
    await waitFor(() => expect(fetchFn.mock.calls.length).toBeGreaterThanOrEqual(2));
    const beforeCompletion = fetchFn.mock.calls.length;
    fetchFn.mockResolvedValue({
      ...emptyPage, total: 1, items: [{ id: "row1", platform_id: "TEST-PRODUCT" }],
    });
    act(() => {
      client.setQueryData(["import-batches", "detail", batch.id], {
        ...batch, status: "completed", total_rows: 1, imported: 1,
      });
    });
    await screen.findByText("TEST-PRODUCT");
    expect(fetchFn.mock.calls.length).toBeGreaterThan(beforeCompletion);
  },
);

it("重复上传打开原失败批次，零行解析失败也显示具体摘要，不伪装成导入成功", async () => {
  const batchId = "existing-batch";
  const errorSummary = "没有找到『日期』表头，请上传万相台导出的原文件";
  vi.mocked(api.uploadImportFile).mockRejectedValue({
    response: { status: 409, data: {
      code: "IMPORT_DUPLICATE_FILE", message: "该文件已导入",
      details: { existing_batch_id: batchId },
    } },
  });
  vi.mocked(api.getImportBatch).mockResolvedValue({
    ...processingBatch, id: batchId, status: "failed", error_summary: errorSummary,
  });
  const { container } = show();
  upload(container);
  await screen.findByText(errorSummary);
  expect(api.getImportBatch).toHaveBeenCalledWith(batchId);
  expect(api.uploadImportFile).toHaveBeenCalledOnce();
  expect(screen.getByText("批次处理失败原因")).toBeTruthy();
  expect(screen.queryByText(/^上传成功/)).toBeNull();
});
