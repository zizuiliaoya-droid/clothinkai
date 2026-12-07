// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReportTimeRangeFilter, useReportTimeRange } from "./ReportTimeRangeFilter";

describe("主动选择自定义", () => {
  it("未选日期时停用请求并明确提示", () => {
    expect(useReportTimeRange("custom", null).enabled).toBe(false);
    render(<ReportTimeRangeFilter preset="custom" range={null} onRangeChange={vi.fn()} onPresetChange={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toContain("请选择起止日期后查询");
  });
});
