// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { apiClient } from "@/services/apiClient";
import { HistoryImportButton } from "./HistoryImportButton";

beforeAll(() => {
  const style = window.getComputedStyle.bind(window);
  window.getComputedStyle = element => style(element);
  window.matchMedia = vi.fn().mockImplementation(() => ({
    matches: false, addListener: vi.fn(), removeListener: vi.fn(),
    addEventListener: vi.fn(), removeEventListener: vi.fn(),
  }));
});
afterEach(() => { vi.restoreAllMocks(); });

it("only commits checked eligible rows after a separate confirmation", async () => {
  const line = { blogger_name: "博主", product_name: "测试款", pr: "PR", existing_codes: [], reason: "", action: "继续跟进" };
  const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce({ data: {
    preview_token: "test-preview", counts: { ready: 1, conflict: 1 }, rows: [
      { ...line, source_id: "WIN-1", row_number: 6, disposition: "ready" },
      { ...line, source_id: "WIN-2", row_number: 7, disposition: "conflict" },
    ],
  } }).mockResolvedValueOnce({ data: { created: 1, skipped: 0, filled: 0 } });
  render(<QueryClientProvider client={new QueryClient()}><HistoryImportButton /></QueryClientProvider>);
  fireEvent.click(screen.getByText("导入历史合作"));
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  const file = new File(["fixture"], "history.xlsx");
  fireEvent.change(input, { target: { files: [file] } });
  await screen.findByText("WIN-2");
  expect(post).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("选中全部可录入项"));
  fireEvent.click(screen.getByText("确认所选（1）"));
  expect(post).toHaveBeenCalledTimes(1);
  fireEvent.click(await screen.findByText("确认录入"));
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  const form = post.mock.calls[1][1] as FormData;
  expect(form.get("selected_ids")).toBe('["WIN-1"]');
  expect(form.get("preview_token")).toBe("test-preview");
});

