import { Space, Typography } from "antd";
import type { Promotion } from "../types";

/** 账号记录优先；主表链接只为未迁移的历史单兜底，不按平台合并账号。 */
export function PromotionPublishLinks({ promotion }: { promotion: Promotion }) {
  const primaryId = promotion.account_snapshot?.primary_account_id;
  const posts = (promotion.platform_posts ?? []).filter(
    (post) => post.publish_url && /^https?:\/\//i.test(post.publish_url),
  );
  const links = posts.map((post) => ({
    key: post.id,
    url: post.publish_url!,
    label: [post.platform, post.nickname, post.account].filter(Boolean).join(" · "),
  }));
  const hasPrimary = posts.some((post) => post.is_primary || (primaryId && post.account_id === primaryId));
  const legacyAlreadyShown = posts.some((post) => !post.account_id
    && post.platform === promotion.platform && post.publish_url === promotion.publish_url);
  if (!hasPrimary && !legacyAlreadyShown && promotion.publish_url && /^https?:\/\//i.test(promotion.publish_url)) {
    links.unshift({
      key: "legacy-primary",
      url: promotion.publish_url,
      label: [promotion.platform, promotion.blogger_nickname, promotion.blogger_account].filter(Boolean).join(" · "),
    });
  }
  if (!links.length) return null;
  return <Space direction="vertical" size={0}>
    {links.map((link) => <Typography.Link key={link.key} href={link.url}
      target="_blank" rel="noopener noreferrer" onClick={(event) => event.stopPropagation()}
      style={{ overflowWrap: "anywhere" }}>
      {link.label || "查看发文"}
    </Typography.Link>)}
  </Space>;
}
