import { useState } from "react";
import { Alert, Button, Form, Input, Modal, Popconfirm, Space, Table, Tag, Typography, message } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnsType } from "antd/es/table";
import { extractErrorMessage } from "@/services/apiClient";
import { useAuthStore } from "@/stores/authStore";
import { listTenantAdmins, resetTenantAdminPassword, unlockTenantAdmin, updateTenant } from "./api";
import type { TenantAdmin, TenantAdminPassword, TenantDetails, TenantItem } from "./api";

interface Props { tenant: TenantItem; viewerId: string; onClose: () => void }

export function TenantEditDialog({ tenant, viewerId, onClose }: Props) {
  const client = useQueryClient();
  const [form] = Form.useForm<TenantDetails>();
  const edit = useMutation({
    mutationFn: (values: TenantDetails) => updateTenant(tenant.id, values),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["tenants", viewerId] });
      void message.success("租户信息已保存");
      onClose();
    },
  });
  return <Modal title={`编辑租户 · ${tenant.name}`} open onCancel={() => { if (!edit.isPending) onClose(); }} onOk={() => form.submit()} okText="保存修改" cancelText="取消" confirmLoading={edit.isPending} destroyOnHidden>
    <Form form={form} layout="vertical" initialValues={{ name: tenant.name, code: tenant.code }} onFinish={(values) => edit.mutate(values)} disabled={edit.isPending}>
      <Form.Item name="name" label="租户名称" rules={[{ required: true, whitespace: true, max: 128, message: "请输入租户名称（最多128字）" }]}><Input /></Form.Item>
      <Form.Item name="code" label="租户代码" normalize={(value: string) => value.trim()} extra={tenant.code === "default" ? "default 代码固定，不能修改。" : "修改后旧登录链接失效，请将新链接交给客户。"} rules={[{ required: true, max: 64, pattern: /^[a-zA-Z0-9_-]+$/, message: "请输入1-64位字母、数字、下划线或短横线" }]}><Input disabled={tenant.code === "default" || edit.isPending} /></Form.Item>
      {edit.isError && <Alert type="error" showIcon message={extractErrorMessage(edit.error, "保存失败，请核对租户代码是否已存在")} />}
    </Form>
  </Modal>;
}

export function TenantAdminsDialog({ tenant, viewerId, onClose }: Props) {
  const client = useQueryClient();
  const [credentials, setCredentials] = useState<TenantAdminPassword | null>(null);
  const queryKey = ["tenant-admins", viewerId, tenant.id];
  const admins = useQuery({ queryKey, queryFn: () => listTenantAdmins(tenant.id), retry: false });
  const reset = useMutation({
    mutationFn: (userId: string) => resetTenantAdminPassword(tenant.id, userId),
    gcTime: 0,
    onSuccess: (result) => {
      if (useAuthStore.getState().user?.id !== viewerId) return;
      setCredentials(result);
      void client.invalidateQueries({ queryKey });
    },
    onError: (error) => void message.error(extractErrorMessage(error, "重置密码失败")),
  });
  const unlock = useMutation({
    mutationFn: (userId: string) => unlockTenantAdmin(tenant.id, userId),
    onSuccess: () => {
      void message.success("账号锁定与失败次数已清除；停用状态保持不变");
      void client.invalidateQueries({ queryKey });
    },
    onError: (error) => void message.error(extractErrorMessage(error, "解锁失败")),
  });
  const busy = reset.isPending || unlock.isPending;
  function closeCredentials() { setCredentials(null); reset.reset(); }
  const columns: ColumnsType<TenantAdmin> = [
    { title: "管理员账号", dataIndex: "username", render: (value: string, row) => <Space direction="vertical" size={0}><Typography.Text>{value}</Typography.Text>{row.display_name && <Typography.Text type="secondary">{row.display_name}</Typography.Text>}</Space> },
    { title: "状态", render: (_, row) => <Space wrap><Tag color={row.status === "active" ? "green" : "default"}>{row.status === "active" ? "启用" : "停用"}</Tag>{row.locked_at && <Tag color="red">已锁定</Tag>}{row.password_must_change && <Tag color="orange">待修改密码</Tag>}</Space> },
    { title: "登录失败次数", dataIndex: "failed_login_count", width: 120 },
    { title: "操作", width: 190, render: (_, row) => <Space wrap>
      <Popconfirm title={`重置“${row.username}”的密码？`} description={`目标租户：${tenant.name}（${tenant.code}）。原登录将失效，首次登录须改密。账号锁定及停用状态不变。`} okText="确认重置" cancelText="取消" disabled={busy} onConfirm={() => reset.mutate(row.id)}>
        <Button type="link" disabled={busy} loading={reset.isPending && reset.variables === row.id}>重置密码</Button>
      </Popconfirm>
      <Popconfirm title={`解锁“${row.username}”？`} description="只清除锁定及登录失败次数，密码、角色和停用状态保持不变。IP 登录限流最多需等待15分钟。" okText="确认解锁" cancelText="取消" disabled={busy} onConfirm={() => unlock.mutate(row.id)}>
        <Button type="link" disabled={busy || (!row.locked_at && row.failed_login_count === 0)} loading={unlock.isPending && unlock.variables === row.id}>解锁</Button>
      </Popconfirm>
    </Space> },
  ];
  return <>
    <Modal title={`管理员维护 · ${tenant.name}（${tenant.code}）`} open width={900} onCancel={() => { if (!busy && !credentials) { reset.reset(); onClose(); } }} footer={<Button disabled={busy || credentials !== null} onClick={onClose}>关闭</Button>} destroyOnHidden>
      <Alert type="info" showIcon message="仅维护该租户现有的业务管理员，不包含平台账号" description="重置密码后请私密交付临时密码。解锁不会启用停用账号；租户停用时管理员仍不能登录。" style={{ marginBottom: 16 }} />
      {admins.isError && <Alert type="error" showIcon message={extractErrorMessage(admins.error, "管理员加载失败")} action={<Button onClick={() => void admins.refetch()}>重试</Button>} />}
      <Table rowKey="id" columns={columns} dataSource={admins.data?.items ?? []} loading={admins.isLoading} scroll={{ x: 650 }} pagination={{ pageSize: 10 }} locale={{ emptyText: "该租户暂无业务管理员" }} />
    </Modal>
    <Modal title="管理员密码已重置" open={credentials !== null} onCancel={closeCredentials} onOk={closeCredentials} okText="已保存，关闭" cancelButtonProps={{ style: { display: "none" } }} maskClosable={false} destroyOnHidden>
      {credentials && <>
        <Alert type="warning" showIcon message="临时密码仅本次显示，关闭后不能再次查看" description="请私密交付给客户，首次登录必须修改密码；已锁定的账号需要另行解锁。" style={{ marginBottom: 16 }} />
        <Typography.Paragraph>租户代码：<Typography.Text>{tenant.code}</Typography.Text></Typography.Paragraph>
        <Typography.Paragraph>管理员账号：<Typography.Text>{credentials.username}</Typography.Text></Typography.Paragraph>
        <Typography.Paragraph>临时密码：<Typography.Text copyable code>{credentials.temporary_password}</Typography.Text></Typography.Paragraph>
        <Typography.Paragraph>登录链接：<Typography.Text copyable>{`${window.location.origin}/login?tenant=${encodeURIComponent(tenant.code)}`}</Typography.Text></Typography.Paragraph>
      </>}
    </Modal>
  </>;
}
