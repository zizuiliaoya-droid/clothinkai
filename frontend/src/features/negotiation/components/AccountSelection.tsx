import { useEffect, useState } from "react";
import { Alert, Button, Form, Select, Typography, type FormInstance } from "antd";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { accountLabel, getAccountGroup, resolveAccountQuote, type AccountSnapshot } from "@/features/blogger/accounts";
import { AccountGroupModal } from "@/features/blogger/AccountGroupModal";
import { CooperationAccountLinks } from "@/features/blogger/CooperationAccountLinks";
import { extractErrorMessage } from "@/services/apiClient";
import type { NegotiationFormValues } from "../negotiationForm";

export function AccountSelection({form, enabled, snapshot, legacy, preserveSnapshot = false, onSelectionChange, onReference, onPermissions}: {
  form: FormInstance<NegotiationFormValues>;
  enabled: boolean;
  snapshot?: AccountSnapshot | null;
  legacy: boolean;
  preserveSnapshot?: boolean;
  onSelectionChange: () => void;
  onReference: (amount: string | null) => void;
  onPermissions: (write: boolean, ready: boolean) => void;
}) {
  const qc = useQueryClient();
  const bloggerId = Form.useWatch("blogger_id", form) as string | undefined;
  const selected = Form.useWatch("account_ids", form) as string[] | undefined;
  const [groupTarget, setGroupTarget] = useState<{id: string; nickname: string} | null>(null);
  const group = useQuery({queryKey: ["blogger-account-group", bloggerId], queryFn: () => getAccountGroup(bloggerId!), enabled: enabled && !!bloggerId});
  const ids = selected?.length ? selected : bloggerId ? [bloggerId] : [];
  const quote = useQuery({queryKey: ["account-quote", bloggerId, [...ids].sort()], queryFn: () => resolveAccountQuote(bloggerId!, ids), enabled: enabled && !!bloggerId && !legacy && !preserveSnapshot && !!group.data});
  useEffect(() => { onPermissions(!!group.data?.can_write_amount, group.isSuccess); }, [enabled, bloggerId, group.data?.can_write_amount, group.isSuccess, onPermissions]);
  useEffect(() => {
    if (quote.data) onReference(quote.data.reference_amount);
  }, [quote.data, onReference]);
  useEffect(() => {
    if (legacy || !bloggerId || !group.data) return;
    if (!form.getFieldValue("account_ids")?.length) form.setFieldValue("account_ids", [bloggerId]);
    const primary = preserveSnapshot ? snapshot?.accounts.find(a => a.account_id === bloggerId) : group.data.accounts.find(a => a.id === bloggerId) ?? snapshot?.accounts.find(a => a.account_id === bloggerId);
    if (primary && form.getFieldValue("platform") !== primary.platform) form.setFieldValue("platform", primary.platform);
  }, [group.data, bloggerId, legacy, preserveSnapshot, form, snapshot]);
  if (!bloggerId) return null;
  if (group.isError) return <Alert type="error" showIcon message="账号权限暂时无法读取" description={extractErrorMessage(group.error)} />;
  if (legacy) return <><CooperationAccountLinks bloggerId={bloggerId} options={group.data?.accounts} enabled={enabled && group.isSuccess} /><Alert type="info" showIcon style={{marginBottom: 12}}
    message="本单沿用原单账号约定"
    description={<><div>双平台或多个账号一起合作，可在谈款阶段补充约定账号，再确认本次成交金额。</div>
      <Button style={{marginTop: 8}} onClick={() => {
        form.setFieldValue("account_ids", [bloggerId]);
        onSelectionChange();
      }}>补充双平台 / 多账号</Button></>} /></>;
  const preview = preserveSnapshot && snapshot ? {
    matched: snapshot.reference_amount != null,
    reference_amount: snapshot.reference_amount,
    can_read_quote: group.data?.can_read_quote ?? false,
  } : quote.data;
  const current = (group.data?.accounts ?? []).map(a => ({value: a.id, label: `${accountLabel(a)}${!a.available_for_new_cooperation && !ids.includes(a.id) ? `（${a.unavailable_reason ?? "当前不可合作"}）` : ""}`, disabled: !a.available_for_new_cooperation && !ids.includes(a.id)}));
  const options = [...current, ...(snapshot?.accounts ?? []).filter(a => !current.some(c => c.value === a.account_id)).map(a => ({value: a.account_id, label: `${accountLabel(a)}（原约定）`, disabled: !ids.includes(a.account_id)}))];
  const selectedAccounts = ids.flatMap(id => {
    const original = snapshot?.accounts.find(account => account.account_id === id);
    const live = group.data?.accounts.find(account => account.id === id);
    if (preserveSnapshot && original) return [original];
    return live ? [{account_id: live.id, platform: live.platform, account: live.account, nickname: live.nickname}] : original ? [original] : [];
  });
  return <>
    <Form.Item name="account_ids" label="约定发布账号（支持双平台 / 多账号）" extra="选择同一人的具体发布账号，可跨平台或同平台多账号；全部约定账号完成发布后才能结款。" rules={[{type: "array", min: 1, max: 10, required: true, message: "请选择1到10个约定账号"}]}>
      <Select aria-label="约定发布账号" mode="multiple" placeholder="选择本次合作需要发布的账号" loading={group.isLoading} options={options} onChange={(next: string[]) => {
        onSelectionChange();
        if (next.length && !next.includes(bloggerId)) form.setFieldValue("blogger_id", next[0]);
      }} />
    </Form.Item>
    {!!group.data && <CooperationAccountLinks bloggerId={bloggerId} accounts={selectedAccounts} options={group.data.accounts} enabled={enabled} />}
    {!!group.data && <Typography.Paragraph>
      {!group.data.group && <Typography.Text type="secondary">双平台合作可直接添加同一位博主的其他真实账号。</Typography.Text>}
      <Button type="link" onClick={() => setGroupTarget({id: bloggerId, nickname: group.data.accounts.find(a => a.id === bloggerId)?.nickname ?? "博主"})}>
        {group.data.can_link_accounts || group.data.can_manage ? "＋添加合作账号 / 管理关联" : "查看同人账号 / 添加条件"}
      </Button>
      {group.data.accounts.some(a => !a.available_for_new_cooperation && a.unavailable_reason?.includes("认领")) && <a href="/bloggers" target="_blank" rel="noopener noreferrer">前往博主库认领缺少的账号</a>}
    </Typography.Paragraph>}
    <Form.Item label="主账号" extra="一张合作单仍计一篇；主账号用于归属和主发布记录。">
      <Select aria-label="主账号" value={bloggerId} options={options.filter(o => ids.includes(o.value))} onChange={id => {onSelectionChange(); form.setFieldValue("blogger_id", id);}} />
    </Form.Item>
    {!preserveSnapshot && quote.isError ? <Alert type="error" showIcon message="暂未取得组合报价" description={extractErrorMessage(quote.error)} /> : !preserveSnapshot && quote.isFetching ? <Typography.Paragraph type="secondary">正在查询本次组合报价…</Typography.Paragraph> : preview && <Alert style={{marginBottom: 12}} showIcon type={preview.matched ? "info" : "warning"}
      message={!preview.can_read_quote ? "当前权限不可查看参考标价" : preview.matched && preview.reference_amount != null ? `${preserveSnapshot ? "约定时参考标价" : "本次参考标价"} ¥${preview.reference_amount}` : preserveSnapshot ? "约定时未设置参考标价，成交金额保持不变" : group.data?.group ? "尚未设置此组合报价，请填写本次成交金额" : "档案尚无报价，请填写本次成交金额"}
      description="成交金额以本次保存为准；未设置组合标价时不会把单账号价格自动相加。" />}
    {groupTarget && <AccountGroupModal target={groupTarget} onClose={() => setGroupTarget(null)} onAccountAdded={(view, accountId) => {
      qc.setQueryData(["blogger-account-group", bloggerId], view);
      form.setFieldValue("account_ids", [...new Set([...ids, accountId])]);
      onSelectionChange();
      setGroupTarget(null);
    }} />}
  </>;
}
