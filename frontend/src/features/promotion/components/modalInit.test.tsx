// @vitest-environment jsdom
// 弹窗从列表页拆出来后，打开时的表单初值改由弹窗自己按 target 填：这里钉住「打开就带出原值、换一条单就换值」。
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import dayjs from "dayjs";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { Promotion } from "@/features/promotion/types";
import { PublishModal } from "./PublishModal";
import { ResubmitModal } from "./ResubmitModal";
import { ReturnWaybillModal } from "./ReturnWaybillModal";
import { SourceExtraModal } from "./SourceExtraModal";

const api = vi.hoisted(() => ({ setReturnWaybill: vi.fn(async () => ({})), getPromotion: vi.fn(async () => ({id: "p1"})), promotionDetailKey: (id: string) => ["promotions", "detail", id] }));
vi.mock("@/features/promotion/api", () => api);
vi.mock("@/features/product/api", () => ({
  listSkusByStyle: () => Promise.resolve([]),
}));

beforeAll(() => {
  // Modal 量滚动条宽度时带伪元素参数调 getComputedStyle，jsdom 没实现这个参数，只会刷屏
  const getStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (elt: Element) => getStyle(elt);
  // antd 的响应式工具要 matchMedia，jsdom 没有
  if (!window.matchMedia) {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }),
    });
  }
});

afterEach(() => {cleanup(); vi.clearAllMocks();});

function wrap(node: ReactNode) {
  const qc = new QueryClient();
  return <QueryClientProvider client={qc}>{node}</QueryClientProvider>;
}

function promo(over: Partial<Promotion>): Promotion {
  return {
    id: "p1",
    internal_code: "PR-001",
    style_id: "s1",
    source_extra: {},
    ...over,
  } as unknown as Promotion;
}

describe("拆出的弹窗按 target 填初值", () => {
  it("寄回信息先要求运费，明确填写0后一起保存", async () => {
    render(wrap(<ReturnWaybillModal target={promo({return_waybill: "SF001"})} onClose={() => {}} />));
    fireEvent.submit(document.querySelector(".ant-modal-body form")!);
    expect(await screen.findByText("请填写寄回运费，无运费填0")).toBeTruthy();
    expect(api.setReturnWaybill).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("寄回运费"), {target: {value: "0"}});
    fireEvent.submit(document.querySelector(".ant-modal-body form")!);
    await waitFor(() => expect(api.setReturnWaybill).toHaveBeenCalledWith("p1", "SF001", {
      return_shipping_fee: "0", return_shipping_payer: "博主垫付",
    }));
  });

  it("已有付款单据只修改单号，不覆盖锁定运费", async () => {
    render(wrap(<ReturnWaybillModal target={promo({return_waybill: "SF001", existing_settlement_status: "已付款", return_shipping_fee: "18"})} onClose={() => {}} />));
    expect((screen.getByLabelText("寄回运费") as HTMLInputElement).disabled).toBe(true);
    fireEvent.submit(document.querySelector(".ant-modal-body form")!);
    await waitFor(() => expect(api.setReturnWaybill).toHaveBeenCalledWith("p1", "SF001", undefined));
  });
  it("寄回单号：打开带出原单号，换一条单换成它的", async () => {
    const { rerender } = render(
      wrap(<ReturnWaybillModal target={promo({ return_waybill: "SF001" })} onClose={() => {}} />)
    );
    expect(await screen.findByDisplayValue("SF001")).toBeTruthy();
    rerender(wrap(<ReturnWaybillModal target={null} onClose={() => {}} />));
    rerender(
      wrap(
        <ReturnWaybillModal
          target={promo({ id: "p2", return_waybill: "YT002" })}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByDisplayValue("YT002")).toBeTruthy();
  });

  it("录入信息：带出 source_extra 里的人工源列", async () => {
    render(
      wrap(
        <SourceExtraModal
          target={promo({ source_extra: { 订单号: "ORD-9", 负责PR: "小王" } })}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByDisplayValue("ORD-9")).toBeTruthy();
    expect(screen.getByDisplayValue("小王")).toBeTruthy();
  });

  it("重新提交：预填当前发布链接", async () => {
    render(
      wrap(
        <ResubmitModal
          target={promo({
            publish_url: "https://www.xiaohongshu.com/x",
            review_reason_category: "延迟发文",
          })}
          onClose={() => {}}
        />
      )
    );
    expect(await screen.findByDisplayValue("https://www.xiaohongshu.com/x")).toBeTruthy();
  });

  it("标记发布：打开时实际发布日期默认今天", async () => {
    render(
      wrap(
        <PublishModal open target={promo({})} onCancel={() => {}} onDone={() => {}} />
      )
    );
    expect(await screen.findByDisplayValue(dayjs().format("YYYY-MM-DD"))).toBeTruthy();
  });
});
