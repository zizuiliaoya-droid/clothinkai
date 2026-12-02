// U04 promotion feature API 调用层。

import { apiClient } from "@/services/apiClient";
import type {
  GoodsItemIn,
  PlatformPostInput,
  Promotion,
  PromotionCancelRequest,
  PromotionCreate,
  PromotionListFilters,
  PromotionPage,
  PromotionStageCounts,
  PromotionPublishRequest,
  PromotionRecallStartRequest,
  PromotionRecallSuccessRequest,
  PromotionAmountLog,
  PromotionResubmitRequest,
  PromotionReviewRequest,
  PromotionSettlementResubmitRequest,
  PromotionShipPushRequest,
  PromotionShipWithdrawRequest,
  PromotionUpdate,
  Retrospective,
} from "./types";

export async function listPromotions(
  filters: PromotionListFilters = {}
): Promise<PromotionPage> {
  const resp = await apiClient.get<PromotionPage>("/api/promotions/", {
    params: filters,
  });
  return resp.data;
}

export async function getPromotionStageCounts(filters: PromotionListFilters = {}): Promise<PromotionStageCounts> {
  return (await apiClient.get<PromotionStageCounts>("/api/promotions/stage-counts", { params: filters })).data;
}

export interface PromotionGoodsOption { id: string; display_name: string }
export interface PromotionFilterOptions {
  items: PromotionGoodsOption[];
  total: number;
  page: number;
  page_size: number;
  selected: PromotionGoodsOption | null;
  seasons: string[];
}

export async function getPromotionFilterOptions(params: {
  keyword?: string; page?: number; page_size?: number; selected_id?: string;
}): Promise<PromotionFilterOptions> {
  return (await apiClient.get<PromotionFilterOptions>("/api/promotions/filter-options", { params })).data;
}

/** 推广详情的 query key：在 ["promotions"] 前缀下，列表页弹窗成功 invalidate ["promotions"] 时一起重拉。 */
export function promotionDetailKey(promotionId: string) {
  return ["promotions", "detail", promotionId] as const;
}

export async function getPromotion(
  promotionId: string
): Promise<Promotion> {
  const resp = await apiClient.get<Promotion>(
    `/api/promotions/${promotionId}`
  );
  return resp.data;
}

export async function createPromotion(
  payload: PromotionCreate
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>("/api/promotions/", payload);
  return resp.data;
}

export async function updatePromotion(
  promotionId: string,
  payload: PromotionUpdate
): Promise<Promotion> {
  const resp = await apiClient.patch<Promotion>(
    `/api/promotions/${promotionId}`,
    payload
  );
  return resp.data;
}

export interface PaymentQrUploadInit {
  attachment_id: string;
  presigned_url: string;
  expires_in_seconds: number;
}

export async function replacePlatformPosts(id: string, rows: PlatformPostInput[]): Promise<Promotion> {
  return (await apiClient.put<Promotion>(`/api/promotions/${id}/platform-posts`, rows)).data;
}

export async function initPaymentQrUpload(
  promotionId: string,
  payload: { filename?: string; mime_type: string; size_bytes: number }
): Promise<PaymentQrUploadInit> {
  const resp = await apiClient.post<PaymentQrUploadInit>(
    `/api/promotions/${promotionId}/payment-qr/upload-init`, payload
  );
  return resp.data;
}

export async function bindPaymentQr(
  promotionId: string, attachmentId: string
): Promise<Promotion> {
  const resp = await apiClient.put<Promotion>(
    `/api/promotions/${promotionId}/payment-qr`,
    { payment_qr_attachment_id: attachmentId }
  );
  return resp.data;
}

export async function uploadPaymentQrFile(
  promotionId: string, file: File
): Promise<Promotion> {
  const formData = new FormData();
  formData.append("file", file, file.name);
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/payment-qr/upload`,
    formData
  );
  return resp.data;
}

export async function removePaymentQr(promotionId: string): Promise<void> {
  await apiClient.delete(`/api/promotions/${promotionId}/payment-qr`);
}

// ---------------------------------------------------------------------------
// 发货（流程线 3.3 / 7.3）：三个动作都返回动作之后的整张推广单（带 ui）
// ---------------------------------------------------------------------------

/** 纳入发货：历史单（发货为空、未发布、未召回）→ 待发货。管理员或 PR 主管。 */
export async function shipInclude(promotionId: string): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/ship/include`
  );
  return resp.data;
}

/**
 * 确认推送仓库：待发货 → 待打单。管理员或 PR 主管。
 * 弹窗里补的颜色尺码 / 收件信息同一事务写入；写完仍有缺项 → 422 FLOW_GATE_MISSING（整笔回滚）。
 */
export async function shipPush(
  promotionId: string,
  payload: PromotionShipPushRequest = {}
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/ship/push`,
    payload
  );
  return resp.data;
}

/** 撤回推送：待打单 → 待发货，原因必填。 */
export async function shipWithdraw(
  promotionId: string,
  payload: PromotionShipWithdrawRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/ship/withdraw`,
    payload
  );
  return resp.data;
}

/** 整组替换颜色尺码明细（不换商品）。能不能改看 `ui.edits` 是否含 goods_items，不是「改」→ 403。 */
export async function putItems(
  promotionId: string,
  items: GoodsItemIn[]
): Promise<Promotion> {
  const resp = await apiClient.put<Promotion>(
    `/api/promotions/${promotionId}/items`,
    items
  );
  return resp.data;
}

export async function deletePromotion(promotionId: string): Promise<void> {
  await apiClient.delete(`/api/promotions/${promotionId}`);
}

// 状态推进 6 个

export async function publishPromotion(
  promotionId: string,
  payload: PromotionPublishRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/publish`,
    payload
  );
  return resp.data;
}

export async function cancelPromotion(
  promotionId: string,
  payload: PromotionCancelRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/cancel`,
    payload
  );
  return resp.data;
}

export async function startRecallPromotion(
  promotionId: string,
  payload: PromotionRecallStartRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/recall/start`,
    payload
  );
  return resp.data;
}

export async function recallSuccessPromotion(
  promotionId: string,
  payload: PromotionRecallSuccessRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/recall/success`,
    payload
  );
  return resp.data;
}

export async function recallFailurePromotion(
  promotionId: string,
  payload: { remark?: string | null } = {}
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/recall/failure`,
    payload
  );
  return resp.data;
}

export async function uploadRecallWaybillFile(promotionId: string, file: File): Promise<Promotion> {
  const form = new FormData();
  form.append("file", file, file.name);
  return (await apiClient.post<Promotion>(`/api/promotions/${promotionId}/recall/waybill`, form, { timeout: 120_000 })).data;
}

export async function reviewPromotion(
  promotionId: string,
  payload: PromotionReviewRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/review`,
    payload
  );
  return resp.data;
}

/** 驳回后重新提交（已驳回 → 待核查）。只带改了的链接 / 日期。 */
export async function resubmitPromotion(
  promotionId: string,
  payload: PromotionResubmitRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/resubmit`,
    payload
  );
  return resp.data;
}

/**
 * 结款重提（R7）：财务驳回结款单后，推广单 结款驳回 → 待付款，结款单回到待付款、实付与调整说明清空。
 * 要有收款码（缺 → 422 FLOW_GATE_MISSING）；与 7a 的 resubmitPromotion（推广被主管驳回）是两回事。
 */
export async function resubmitSettlement(
  promotionId: string,
  payload: PromotionSettlementResubmitRequest
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/settlement/resubmit`,
    payload
  );
  return resp.data;
}

/** 上传结款聊天截图（R9）：财务付款后（推广单 = 已付款），提交即记为已结款。后端代传。 */
export async function uploadSettlementChat(
  promotionId: string,
  file: File
): Promise<Promotion> {
  const form = new FormData();
  form.append("file", file, file.name);
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/settlement-chat`,
    form
  );
  return resp.data;
}

/**
 * 上传博主寄回衣服单号。寄拍模式审核通过的前提 —— 没有单号后端会拒绝过审。
 * 与仓库发货单号是两个方向：那个寄给博主，这个博主寄回来。
 */
export async function setReturnWaybill(
  promotionId: string,
  returnWaybill: string,
  freight?: { return_shipping_fee: string; return_shipping_payer: "博主垫付" | "到付" }
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/return-waybill`,
    { return_waybill: returnWaybill, ...freight }
  );
  return resp.data;
}

// ---------------------------------------------------------------------------
// 复盘（PRD V1.4 改动 4）
// ---------------------------------------------------------------------------

/**
 * 录发布满 7 天的数据（只录一次）。已结款且满 7 天才能录，没到日子 422 带可录日期。
 *
 * 走 multipart 是因为截图必传 —— 三个指标和图得在同一个请求里，分两步会出现
 * 「数字录了图没传」的中间态。要求单据已结款。
 */
export async function recordMetrics(
  promotionId: string,
  metrics: {
    like_count: number;
    collect_count: number;
    comment_count: number;
  },
  screenshot: File
): Promise<Promotion> {
  const form = new FormData();
  form.append("like_count", String(metrics.like_count));
  form.append("collect_count", String(metrics.collect_count));
  form.append("comment_count", String(metrics.comment_count));
  form.append("screenshot", screenshot);
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/metrics`,
    form
  );
  return resp.data;
}

/** 主管写完即完成，管理员可追加修订版本。 */
export async function writeRetrospective(
  promotionId: string,
  content: string
): Promise<Promotion> {
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/retrospective`,
    { content }
  );
  return resp.data;
}

/** 某博主的历史复盘，倒序。只返回主管确认过的。 */
export async function bloggerRetrospectives(
  bloggerId: string,
  limit = 20
): Promise<Retrospective[]> {
  const resp = await apiClient.get<Retrospective[]>(
    `/api/bloggers/${bloggerId}/retrospectives`,
    { params: { limit } }
  );
  return resp.data;
}

// ---------------------------------------------------------------------------
// 品牌词评论截图 + 金额时间线（PRD 改动 5 / 第 10 节第 14 条）
// ---------------------------------------------------------------------------

/**
 * 上传品牌词评论截图。不限状态，发布前后都能传。
 *
 * 没有这张图 publish 会 422 —— 后端的硬门槛，不是前端提示。
 */
export async function uploadBrandComment(
  promotionId: string,
  file: File
): Promise<Promotion> {
  const form = new FormData();
  form.append("file", file);
  const resp = await apiClient.post<Promotion>(
    `/api/promotions/${promotionId}/brand-comment`,
    form
  );
  return resp.data;
}

/**
 * 金额变更时间线。
 *
 * 后端按字段级权限门控（看不到金额的角色会 403），所以调用方要兜 403 ——
 * 不是所有有推广读权限的人都能看这个。
 */
export async function promotionAmountLog(
  promotionId: string,
  limit = 100
): Promise<PromotionAmountLog[]> {
  const resp = await apiClient.get<PromotionAmountLog[]>(
    `/api/promotions/${promotionId}/amount-log`,
    { params: { limit } }
  );
  return resp.data;
}
