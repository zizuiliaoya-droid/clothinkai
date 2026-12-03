import { useState } from "react";
import { Alert, Card, Space, Tag, Typography } from "antd";
import { FieldBlock } from "@/features/flow/FieldBlock";
import { accountLabel } from "@/features/blogger/accounts";
import type { Promotion } from "../types";
import { publicationProgressText } from "../publication";
import { PublishModal } from "./PublishModal";

export function AccountPostsEditor({promotion}: {promotion: Promotion}) {
  const [open, setOpen] = useState(false);
  const accounts = promotion.account_snapshot?.accounts ?? [];
  const facts = accounts.map(account => ({account, post: promotion.platform_posts?.find(p => p.account_id === account.account_id)}));
  return <>
    <FieldBlock ui={promotion.ui} group="platform_posts" title="约定账号发布" onEdit={() => setOpen(true)}>
      <Alert showIcon type={promotion.fulfillment?.complete ? "success" : "warning"} style={{marginBottom: 12}}
        message={publicationProgressText(promotion)} description="全部约定账号发布后才可结业务费；独立寄回运费仍按原流程处理。" />
      <Space direction="vertical" style={{width: "100%"}}>{facts.map(({account, post}) => <Card key={account.account_id} size="small" title={<>{accountLabel(account)}{account.account_id === promotion.account_snapshot?.primary_account_id && <Tag style={{marginLeft: 8}}>主账号</Tag>}</>}>
        <Space wrap><span>发布日期：{post?.actual_publish_date || "待填写"}</span><span>点赞：{post?.like_count ?? "—"}</span></Space>
        <div style={{overflowWrap: "anywhere"}}>{post?.publish_url && /^https?:\/\//i.test(post.publish_url) ? <Typography.Link href={post.publish_url} target="_blank" rel="noreferrer">{post.publish_url}</Typography.Link> : "待填写发布链接"}</div>
      </Card>)}</Space>
    </FieldBlock>
    <PublishModal open={open} target={promotion} onCancel={() => setOpen(false)} onDone={() => setOpen(false)} />
  </>;
}
