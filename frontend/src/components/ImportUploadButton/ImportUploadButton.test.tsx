// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { downloadImportTemplate, uploadImportFile } from "@/features/import/api";
import { ImportUploadButton } from "./ImportUploadButton";

vi.mock("@/features/import/api", () => ({
  downloadImportTemplate: vi.fn(),
  uploadImportFile: vi.fn(),
}));

function show(source: string, templateVariant?: "jst") {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <ImportUploadButton source={source} templateVariant={templateVariant} />
    </QueryClientProvider>
  );
}

describe("空白导入模板", () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  const templateCases: [string, "jst" | undefined][] = [
    ["manual_style_sku", undefined], ["manual_blogger", undefined],
    ["manual_promotion", undefined], ["manual_blogger_work", undefined],
    ["manual_blogger_audience", undefined], ["manual_style_sku", "jst"],
  ];
  it.each(templateCases)("%s / %s 下载明确来源和模板类型的文件", async (source, templateVariant) => {
    vi.mocked(downloadImportTemplate).mockResolvedValue(new Blob(["xlsx"]));
    const create = vi.fn().mockReturnValue("blob:template");
    const revoke = vi.fn();
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    show(source, templateVariant);
    fireEvent.click(screen.getByRole("button", { name: templateVariant === "jst" ? /下载聚水潭空模板/ : /下载空模板/ }));
    await waitFor(() => expect(downloadImportTemplate).toHaveBeenCalledWith(source, templateVariant));
    expect(downloadImportTemplate).toHaveBeenCalledOnce();
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(click.mock.contexts[0]).toHaveAttribute("download", templateVariant === "jst"
      ? "聚水潭商品资料-空模板.xlsx" : `${source}-template.xlsx`);
    expect(revoke).toHaveBeenCalledWith("blob:template");
    click.mockRestore();
  });

  it("第三方原文件来源不提供人工模板", () => {
    show("huitun_douyin");
    expect(screen.queryByRole("button", { name: /下载空模板/ })).toBeNull();
  });

  it("下载失败显示错误并恢复按钮", async () => {
    vi.mocked(downloadImportTemplate).mockRejectedValue(new Error("没有模板下载权限"));
    show("manual_blogger");
    fireEvent.click(screen.getByRole("button", { name: /下载空模板/ }));
    await waitFor(() => expect(screen.getByText("没有模板下载权限")).toBeTruthy());
    expect(screen.getByRole("button", { name: /下载空模板/ })).not.toHaveClass("ant-btn-loading");
  });

  it("未接已有批次回调的页面保持原重复文件报错，不触发上传成功回调", async () => {
    const onUploaded = vi.fn();
    vi.mocked(uploadImportFile).mockRejectedValue({
      response: { status: 409, data: {
        code: "IMPORT_DUPLICATE_FILE", message: "该文件已导入（测试重复批次）",
        details: { existing_batch_id: "batch-existing" },
      } },
    });
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <ImportUploadButton source="manual_style_sku" onUploaded={onUploaded} />
      </QueryClientProvider>,
    );
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [new File(["data"], "商品.xlsx")] },
    });
    expect(await screen.findByText("该文件已导入（测试重复批次）")).toBeTruthy();
    expect(onUploaded).not.toHaveBeenCalled();
  });
});

