import { Form, Input } from "antd";
import { safeHomepageUrl } from "./display";

export function DouyinCreatorField({ platform }: { platform?: string }) {
  if (platform !== "抖音") return null;
  return <Form.Item name="douyin_creator_url" label="抖音后台主页（抖音指数）"
    extra="可选，复制抖音创作者中心的完整达人详情地址；与公开主页分别保存。"
    rules={[{ validator: (_, value: string | undefined) => !value?.trim() || safeHomepageUrl(value)
      ? Promise.resolve() : Promise.reject(new Error("请填写有效的 http/https 完整地址")) }]}>
    <Input maxLength={1024} placeholder="https://…" />
  </Form.Item>;
}
