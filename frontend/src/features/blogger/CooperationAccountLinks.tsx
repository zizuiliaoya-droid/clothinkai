import { useQueries } from "@tanstack/react-query";
import { Space, Tag, Typography } from "antd";
import { getBlogger } from "./api";
import type { AccountIdentity, AccountOption } from "./accounts";
import { safeHomepageUrl } from "./display";

/** 身份来自本单约定，主页读取当前档案；不查询同人组来扩充历史合作。 */
export function CooperationAccountLinks({ bloggerId, accounts, primaryId = bloggerId, options, enabled = true }: {
  bloggerId: string;
  accounts?: AccountIdentity[];
  primaryId?: string;
  options?: AccountOption[];
  enabled?: boolean;
}) {
  const identities: (Pick<AccountIdentity, "account_id"> & Partial<AccountIdentity>)[] = accounts?.length ? accounts : [{ account_id: bloggerId }];
  const selected = identities.slice(0, 10).map(identity => ({
    identity,
    option: options?.find(option => option.id === identity.account_id),
  }));
  const queries = useQueries({ queries: selected.map(({ identity, option }) => ({
    queryKey: ["blogger-card-basic", identity.account_id],
    queryFn: () => getBlogger(identity.account_id),
    enabled: enabled && !option,
    staleTime: 60_000,
  })) });
  return <Space direction="vertical" size={10} style={{ width: "100%" }} aria-label="合作账号主页">
    {selected.map(({ identity, option }, index) => {
      const query = queries[index];
      const current = option ?? query.data;
      const platform = identity.platform ?? current?.platform;
      const nickname = identity.nickname ?? current?.nickname;
      const account = identity.account ?? option?.account ?? query.data?.xiaohongshu_id;
      const homepage = safeHomepageUrl(current?.homepage_url);
      const creator = platform === "抖音" ? safeHomepageUrl(current?.douyin_creator_url) : null;
      return <div key={identity.account_id}>
        <Space wrap size={4}>
          <Typography.Text>{[platform, nickname, account].filter(Boolean).join(" · ") || "博主账号"}</Typography.Text>
          {selected.length > 1 && identity.account_id === primaryId && <Tag>主账号</Tag>}
          {query.data?.follower_count != null && <Typography.Text type="secondary">粉丝 {query.data.follower_count}</Typography.Text>}
        </Space>
        {!option && query.isError ? <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>账号资料暂时无法读取</Typography.Paragraph>
          : !option && query.isFetching && !query.data ? <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>正在读取主页…</Typography.Paragraph>
          : <Space direction="vertical" size={0}>
            <span>公开主页：{homepage ? <a href={homepage} target="_blank" rel="noopener noreferrer">打开主页</a> : <Typography.Text type="secondary">未填写</Typography.Text>}</span>
            {platform === "抖音" && <span>抖音后台主页：{creator ? <a href={creator} target="_blank" rel="noopener noreferrer">抖音指数 / 达人详情</a> : <Typography.Text type="secondary">未填写</Typography.Text>}</span>}
          </Space>}
      </div>;
    })}
  </Space>;
}
