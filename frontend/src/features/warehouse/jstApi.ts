import { apiClient } from "@/services/apiClient";

export interface JstSettings {
  shop_name: string;
  buyer_prefix: string;
  price_mode: "sample_zero" | "sku_base_price";
  payment_state: "unpaid" | "paid";
}
export interface BatchResult {
  id: string;
  internal_code: string | null;
  status: "ready" | "success" | "skipped" | "failed";
  message: string;
}
export interface JstExportBody extends JstSettings {
  promotion_ids: string[];
  paid_at?: string;
  replace_changed: boolean;
  save_settings: boolean;
}
export async function getJstSettings(): Promise<JstSettings | null> {
  return (await apiClient.get<JstSettings | null>("/api/warehouse/jst/settings")).data;
}
export async function exportJst(body: JstExportBody): Promise<Blob> {
  return (await apiClient.post<Blob>("/api/warehouse/jst/export", body, { responseType: "blob", timeout: 120_000 })).data;
}
export async function importJst(file: File, courier: string | undefined, confirm: boolean): Promise<BatchResult[]> {
  const body = new FormData();
  body.append("file", file);
  if (courier) body.append("courier", courier);
  body.append("confirm_shipped", String(confirm));
  return (await apiClient.post<{items: BatchResult[]}>("/api/warehouse/jst/import", body, { timeout: 120_000 })).data.items;
}
export async function batchShipPush(ids: string[], preview: boolean): Promise<BatchResult[]> {
  return (await apiClient.post<{items: BatchResult[]}>("/api/promotions/ship/batch-push", { promotion_ids: ids, preview })).data.items;
}
