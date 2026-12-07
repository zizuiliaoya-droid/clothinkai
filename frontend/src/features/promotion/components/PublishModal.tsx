import { accountLabel } from "@/features/blogger/accounts";
import { ScreenshotUpload } from "@/components/ScreenshotUpload/ScreenshotUpload";
import { LINE_EVENTS_ALL } from "@/features/flow/api";
import { useEffect, useRef, useState } from "react";
import { Alert, Card, DatePicker, Form, Input, InputNumber, Modal, Space, Spin, Tag, Typography, message } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs, { type Dayjs } from "dayjs";
import { getPromotion, promotionDetailKey, publishPromotion, uploadBrandComment } from "@/features/promotion/api";
import type { Promotion, PromotionPublishRequest } from "@/features/promotion/types";
import { disableFutureDate } from "@/features/promotion/listConstants";
import { extractErrorMessage } from "@/services/apiClient";
import { publicationProgressText } from "../publication";

type Props = { open: boolean; target: Promotion | null; onCancel: () => void; onDone: () => void };
type Values = { publish_url?: string; actual_publish_date?: Dayjs; rows: {publish_url?: string | null; actual_publish_date?: Dayjs | null; like_count?: number | null}[] };

/** 从详情加载完整账号事实；主、附账号通过同一个发布请求原子保存。 */
export function PublishModal({ open, target, onCancel, onDone }: Props) {
  const qc = useQueryClient();
  const [form] = Form.useForm<Values>();
  const initialized = useRef<string | null>(null);
  const [brandCommentFile, setBrandCommentFile] = useState<File | null>(null);
  const detail = useQuery({ queryKey: promotionDetailKey(target?.id ?? ""), queryFn: () => getPromotion(target!.id), enabled: open && !!target,
    staleTime: 0, refetchOnMount: "always", refetchOnWindowFocus: false });
  const data = detail.data;
  useEffect(() => {
    initialized.current = null; form.resetFields(); setBrandCommentFile(null);
  }, [open, target?.id, form]);
  useEffect(() => {
    if (!open || !data || detail.isFetching || initialized.current === data.id) return;
    initialized.current = data.id;
    form.setFieldsValue({ publish_url: data.publish_url ?? undefined, actual_publish_date: data.actual_publish_date ? dayjs(data.actual_publish_date) : dayjs(),
      rows: data.account_snapshot?.accounts.map(account => {
        const post = data.platform_posts?.find(post => post.account_id === account.account_id);
        return {publish_url: post?.publish_url ?? null, actual_publish_date: post?.actual_publish_date ? dayjs(post.actual_publish_date) : null, like_count: post?.like_count ?? null};
      }) ?? [] });
  }, [open, data, detail.isFetching, form]);
  const save = useMutation({
    mutationFn: async ({id, payload, file}: {id: string; payload: PromotionPublishRequest; file: File | null}) => {
      if (file) await uploadBrandComment(id, file);
      return publishPromotion(id, payload);
    },
    onSuccess: saved => {
      message.success(saved.fulfillment && !saved.fulfillment.complete ? `已保存，${publicationProgressText(saved)}` : "发布记录已保存");
      onDone();
      void qc.invalidateQueries({queryKey: ["promotions"]});
      void qc.invalidateQueries({queryKey: LINE_EVENTS_ALL});
    },
    onError: error => message.error(extractErrorMessage(error)),
  });
  const accounts = data?.account_snapshot?.accounts;
  const firstPublish = data?.publish_status !== "已发布";
  const urlRule = {validator: async (_: unknown, value: string | null | undefined) => {
    if (!value?.trim()) return;
    try {const url = new URL(value.trim()); if (["http:", "https:"].includes(url.protocol)) return;} catch { /* show field error */ }
    throw new Error("请输入有效的 http/https 发文链接");
  }};
  return <Modal title="登记发布" open={open} onCancel={onCancel} onOk={() => form.submit()} okText="保存发布记录"
    confirmLoading={save.isPending} okButtonProps={{disabled: !data || detail.isFetching || detail.isError}} width={720} destroyOnHidden>
    {detail.isError ? <Alert type="error" message="发布资料读取失败" description={extractErrorMessage(detail.error)} /> : !data || detail.isFetching ? <Spin /> : <>
      {data.fulfillment && <Alert style={{marginBottom: 12}} type={data.fulfillment.complete ? "success" : "info"} showIcon message={publicationProgressText(data)}
        description="可保存已实际发布的部分；全部约定账号登记完整后才能进入主管审核及业务费流程。" />}
      <Form form={form} layout="vertical" onFinish={values => {
        if (!data) return;
        let payload: PromotionPublishRequest;
        let primaryComplete = true;
        if (accounts) {
          const rows = accounts.map((account, i) => ({account_id: account.account_id, platform: account.platform,
            publish_url: values.rows[i]?.publish_url?.trim() || null, actual_publish_date: values.rows[i]?.actual_publish_date?.format("YYYY-MM-DD") ?? null,
            like_count: values.rows[i]?.like_count ?? null}));
          const primary = rows.find(row => row.account_id === data.account_snapshot?.primary_account_id);
          primaryComplete = !!primary?.publish_url && !!primary.actual_publish_date;
          payload = {account_posts: rows};
        } else {
          payload = {publish_url: values.publish_url!.trim(), actual_publish_date: values.actual_publish_date!.format("YYYY-MM-DD")};
        }
        if (firstPublish && primaryComplete && !data.brand_comment_attachment_id && !brandCommentFile) {
          message.error("登记主账号发布前请上传品牌词评论截图"); return;
        }
        save.mutate({id: data.id, payload, file: brandCommentFile});
      }}>
        {accounts ? accounts.map((account, i) => <Card key={account.account_id} size="small" style={{marginBottom: 12}}
          title={<>{accountLabel(account)}{account.account_id === data.account_snapshot?.primary_account_id && <Tag style={{marginLeft: 8}}>主账号</Tag>}</>}>
          <Form.Item name={["rows", i, "publish_url"]} label="发布链接" rules={[urlRule]}><Input maxLength={512} placeholder="该账号本次发文的真实链接；未发布可留空" /></Form.Item>
          <Form.Item name={["rows", i, "actual_publish_date"]} label="实际发布日期" extra="可补录历史日期，请按该账号实际发文日期填写"><DatePicker disabledDate={disableFutureDate} /></Form.Item>
          <Form.Item name={["rows", i, "like_count"]} label="账号点赞（选填）" extra="仅作该账号发布记录，报表仍使用主单的7天数据。"><InputNumber min={0} max={2147483647} precision={0} /></Form.Item>
        </Card>) : <>
          <Form.Item name="publish_url" label="发布链接" rules={[{required: true, message: "请输入发布链接"}, urlRule]}><Input maxLength={512} placeholder="https://…" /></Form.Item>
          <Form.Item name="actual_publish_date" label="实际发布日期" extra="可补录历史日期，请按实际发文日期填写" rules={[{required: true, message: "请选择发布日期"}]}><DatePicker disabledDate={disableFutureDate} /></Form.Item>
        </>}
        {firstPublish && <Form.Item label="品牌词评论截图" extra={data.brand_comment_attachment_id ? "已有截图，无需重复上传。" : "登记主账号发布时必需；仅保存其他账号的部分记录可以稍后补图。"}>
          {data.brand_comment_attachment_id ? <Typography.Text type="secondary">已上传品牌词评论截图</Typography.Text>
            : <ScreenshotUpload value={brandCommentFile} onChange={setBrandCommentFile} disabled={save.isPending} label="选择截图" />}
        </Form.Item>}
      </Form>
      <Space><Typography.Text type="secondary">发文链接与账号主页不同；保存不会更改约定账号、合作费用或报表口径。</Typography.Text></Space>
    </>}
  </Modal>;
}
