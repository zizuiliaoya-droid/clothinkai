// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {PromotionStageCell} from "./PromotionStages";
import type {Promotion} from "../types";

afterEach(cleanup);
const partial = {stage: "待补发布", badges: [], fulfillment: {total: 2, completed: 1, complete: false, missing_accounts: [{account_id: "b", platform: "小红书", account: "b", nickname: "乙"}]}} as unknown as Promotion;
it("部分发布直接显示缺少账号和补齐入口", () => {
  const register = vi.fn();
  render(<PromotionStageCell row={partial} onRegister={register} />);
  expect(screen.getByText("待补发布")).toBeInTheDocument();
  expect(screen.getByText("发布 1/2，待补 小红书 · 乙（b）")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", {name: "补齐发布记录"}));
  expect(register).toHaveBeenCalledOnce();
});
it("只读仍展示进度但不显示写入口", () => {
  render(<PromotionStageCell row={partial} />);
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
