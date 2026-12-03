import { useState } from "react";
import { Alert, Button, Form, Input, Radio, Select, Typography, message } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BloggerSelect } from "@/components/RemoteSelect/BloggerSelect";
import { PLATFORMS } from "@/features/common/platforms";
import { extractErrorMessage } from "@/services/apiClient";
import { createBlogger, getBlogger } from "./api";
import { linkAccount, type AccountGroupData } from "./accounts";
import { listWorkWechats } from "./claims";
import { extractHomepageUrl, safeHomepageUrl } from "./display";
import { DouyinCreatorField } from "./DouyinCreatorField";
import type { BloggerCreate } from "./types";

export function AddCooperationAccount({primaryId, data, onLinked}: {
  primaryId: string;
  data: AccountGroupData;
  onLinked: (view: AccountGroupData, accountId: string) => void;
}) {
  const qc = useQueryClient();
  const [form] = Form.useForm<BloggerCreate>();
  const platform = Form.useWatch("platform", form);
  const [mode, setMode] = useState<"existing" | "new">("existing");
  const [candidateId, setCandidateId] = useState<string>();
  const [createdId, setCreatedId] = useState<string>();
  const candidate = useQuery({queryKey: ["blogger", candidateId], queryFn: () => getBlogger(candidateId!), enabled: !!candidateId});
  const work = useQuery({queryKey: ["blogger-work-wechats"], queryFn: listWorkWechats, enabled: mode === "new" && data.new_account_requires_work_wechat});
  const candidateReason = candidate.data ? !candidate.data.is_active ? "账号已停用，请先恢复后再关联" : !data.can_manage && !candidate.data.claimed_by_me ? "请先到博主库认领该账号，再返回添加" : null : null;
  const finish = (view: AccountGroupData, accountId: string) => {
    for (const key of ["blogger-account-group", "account-quote", "bloggers"]) void qc.invalidateQueries({queryKey: [key]});
    message.success("合作账号已添加");
    setCreatedId(undefined);
    setCandidateId(undefined);
    form.resetFields();
    onLinked(view, accountId);
  };
  const link = useMutation({
    mutationFn: (id: string) => linkAccount(primaryId, id),
    onSuccess: (view, id) => finish(view, id),
    onError: e => {void message.error(extractErrorMessage(e));},
  });
  const create = useMutation({
    mutationFn: async (values: BloggerCreate) => {
      const account = await createBlogger({...values, ...(values.platform !== "抖音" ? {douyin_creator_url: null} : {}), xiaohongshu_id: values.xiaohongshu_id.trim(), nickname: values.nickname.trim()});
      setCreatedId(account.id);
      const view = await linkAccount(primaryId, account.id);
      return {view, id: account.id};
    },
    onSuccess: ({view, id}) => finish(view, id),
    onError: e => {void message.error(extractErrorMessage(e));},
  });
  const pending = create.isPending || link.isPending;
  return <section aria-label="添加合作账号" style={{marginTop: 16}}>
    <Typography.Title level={5}>添加合作账号</Typography.Title>
    <Typography.Paragraph type="secondary">添加同一位博主的真实账号。普通 PR 只能追加本人已认领的账号；不会修改已有合作或全局报价。</Typography.Paragraph>
    {createdId ? <>
      <Alert type={create.isPending ? "info" : "warning"} showIcon message={create.isPending ? "账号已创建，正在关联…" : "账号已创建，但关联尚未完成"} description="无需重复新建；可重试关联，或到博主库查看账号。" />
      <Button style={{marginTop: 8}} loading={pending} onClick={() => link.mutate(createdId)}>关联已创建账号</Button>
    </> : <>
      <Radio.Group value={mode} onChange={e => setMode(e.target.value)} options={[{value: "existing", label: "选择已有账号"}, ...(data.can_create_account ? [{value: "new", label: "快捷新建账号"}] : [])]} />
      <Form name="add-cooperation-account" form={form} layout="vertical" initialValues={{platform: "抖音"}} style={{marginTop: 12}} onFinish={values => {
        if (mode === "new") create.mutate(values);
        else if (candidateId && candidate.data && !candidateReason) link.mutate(candidateId);
      }}>
        <Form.Item name="platform" label="其他账号平台" rules={[{required: true, message: "请选择平台"}]}><Select options={PLATFORMS.map(value => ({value, label: value}))} onChange={() => {setCandidateId(undefined); form.setFieldValue("douyin_creator_url", null);}} /></Form.Item>
        {mode === "existing" ? <>
          <Form.Item label="已有合作账号"><BloggerSelect platform={platform} value={candidateId} onChange={id => setCandidateId(id)} placeholder="搜索昵称、平台账号或网页ID" /></Form.Item>
          {candidateReason && <Alert type="warning" showIcon message={candidateReason} />}
          {candidate.isError && <Alert type="error" message={extractErrorMessage(candidate.error)} />}
          <Typography.Paragraph><a href="/bloggers" target="_blank" rel="noopener noreferrer">前往博主库认领账号</a>{candidateId && <Button type="link" loading={candidate.isFetching} onClick={() => {void candidate.refetch();}}>已认领，刷新状态</Button>}</Typography.Paragraph>
          <Button type="primary" disabled={!candidateId || !candidate.data || !!candidateReason} loading={pending} onClick={() => candidateId && link.mutate(candidateId)}>添加所选账号</Button>
        </> : <>
          <Form.Item name="xiaohongshu_id" label="平台账号ID" rules={[{required: true, whitespace: true, message: "请输入真实平台账号ID"}, {pattern: /^[A-Za-z0-9_.\-]+$/, message: "账号只能包含字母、数字、_ . -"}]} extra="填写平台显示的真实账号ID；仅有昵称或分享短链不能识别账号。"><Input maxLength={64} /></Form.Item>
          <Form.Item name="nickname" label="博主名称" rules={[{required: true, whitespace: true, message: "请输入博主名称"}]}><Input maxLength={128} /></Form.Item>
          <Form.Item name="homepage_url" label="账号主页（可选）" normalize={value => extractHomepageUrl(value ?? "") ?? value} rules={[{validator: (_, value) => !value || safeHomepageUrl(value) ? Promise.resolve() : Promise.reject(new Error("请填写有效的 http/https 主页链接"))}]}><Input placeholder="可粘贴主页链接或分享文案" /></Form.Item>
          <DouyinCreatorField platform={platform} />
          {data.new_account_requires_work_wechat && <Form.Item name="claim_work_wechat_id" label="认领主工作微信" rules={[{required: true, message: "请选择认领使用的工作微信"}]} extra="创建成功后自动认领；没有可选工作微信请主管先维护。"><Select loading={work.isLoading} options={(work.data?.items ?? []).filter(item => item.is_active).map(item => ({value: item.id, label: item.value}))} /></Form.Item>}
          {work.isError && <Alert type="error" message={extractErrorMessage(work.error)} />}
          <Button type="primary" htmlType="submit" loading={pending}>新建并添加账号</Button>
        </>}
      </Form>
    </>}
  </section>;
}
