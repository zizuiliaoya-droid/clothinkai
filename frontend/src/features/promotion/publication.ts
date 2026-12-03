import type { Promotion } from "./types";

export function cooperationPlatforms(row: Pick<Promotion, "platform" | "extra_platforms" | "account_snapshot">): string[] {
  return [...new Set(row.account_snapshot?.accounts.map(account => account.platform) ?? [row.platform, ...(row.extra_platforms ?? [])])];
}

export function publicationProgressText(row: Pick<Promotion, "fulfillment">): string {
  const progress = row.fulfillment;
  if (!progress) return "登记发布";
  const missing = progress.missing_accounts.map(account => `${account.platform} · ${account.nickname}（${account.account}）`).join("、");
  return `发布 ${progress.completed}/${progress.total}${progress.complete ? "，已齐全" : missing ? `，待补 ${missing}` : "，请核对账号记录"}`;
}

export function canRegisterPublication(row: Pick<Promotion, "ui">): boolean {
  return row.ui?.actions?.publish?.state === "enabled" || row.ui?.fields?.platform_posts?.state === "edit" || !!row.ui?.edits?.includes("platform_posts");
}
