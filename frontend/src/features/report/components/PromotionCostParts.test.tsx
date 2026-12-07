// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { PromotionCostParts } from "./PromotionCostParts";

it("显示已有三项与缺失提示，不将总额重复当一个分项", () => {
  render(<PromotionCostParts parts={{promo_service_fee:"550.00",promo_sample_cost:"120.00",promo_return_shipping:"5.00",promo_missing_cost_count:1}} />);
  expect(screen.getByText("服务费 ¥550.00")).toBeTruthy();
  expect(screen.getByText("衣服成本 ¥120.00")).toBeTruthy();
  expect(screen.getByText("寄回运费 ¥5.00")).toBeTruthy();
  expect(screen.getByText(/1 单衣服成本待补/)).toBeTruthy();
});
