import {expect, it} from "vitest";
import {cooperationPlatforms, publicationProgressText} from "./publication";
import type {Promotion} from "./types";

it("平台展示去重不合并同平台具体账号", () => {
  const row = {platform: "抖音", extra_platforms: ["小红书", "抖音"], account_snapshot: {accounts: [
    {account_id: "a", platform: "抖音"}, {account_id: "b", platform: "小红书"}, {account_id: "c", platform: "抖音"},
  ]}} as Promotion;
  expect(cooperationPlatforms(row)).toEqual(["抖音", "小红书"]);
  expect(row.account_snapshot!.accounts).toHaveLength(3);
  expect(cooperationPlatforms({...row, account_snapshot: null})).toEqual(["抖音", "小红书"]);
});
it("缺项显示具体账号，已齐全明确完成数", () => {
  expect(publicationProgressText({fulfillment: {total: 2, completed: 1, complete: false, missing_accounts: [{account_id: "b", nickname: "乙", account: "b-id", platform: "小红书"}]}})).toBe("发布 1/2，待补 小红书 · 乙（b-id）");
  expect(publicationProgressText({fulfillment: {total: 2, completed: 2, complete: true, missing_accounts: []}})).toBe("发布 2/2，已齐全");
});
