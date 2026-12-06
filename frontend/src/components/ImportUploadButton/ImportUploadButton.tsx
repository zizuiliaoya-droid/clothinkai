import { useState } from "react";
import { Button, Modal, Space, Upload, message } from "antd";
import { DownloadOutlined, UploadOutlined } from "@ant-design/icons";
import type { UploadProps } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { downloadImportTemplate, uploadImportFile } from "@/features/import/api";
import { importUploadErrorMessage } from "@/features/import/uploadError";
import { extractErrorMessage, isApiError } from "@/services/apiClient";

interface Props {
  /** 后端 importer adapter source（如 manual_style_sku / qianniu / wanxiangtai）。 */
  source: string;
  claimWorkWechatId?: string;
  requireWorkWechat?: boolean;
  /** 按钮文案，默认「导入 Excel」。 */
  label?: string;
  /** 上传成功后需要刷新的 react-query key（该模块列表）。 */
  invalidateKeys?: (string | number)[][];
  /** 模板列名提示（可选，展示在弹窗里帮助用户对齐表头）。 */
  templateColumns?: string[];
  templateVariant?: "jst";
  /** 列说明弹窗里的提示语（可选；不传保留原文案）。 */
  columnsNote?: string;
  /** 上传成功后回调（可选），参数为新建的批次 id。 */
  onUploaded?: (batchId: string) => void;
  /** 重复文件时查看已有批次；未提供时保留原报错行为。 */
  onExistingBatch?: (batchId: string) => void;
  /** 文件超过大小上限时接在报错后的提示（可选，如商品资料的「请分批导出」）。 */
  tooLargeHint?: string;
  /** 上传成功提示后面接的一句（可选，如结款页的「结果在『系统管理 → 导入记录』里看」）。 */
  successHint?: string;
  size?: "small" | "middle" | "large";
}

const DEFAULT_COLUMNS_NOTE = "上传文件首行需包含以下任一列名（多余列会原样保留）：";

/**
 * 通用「上传 Excel/CSV 导入」按钮 —— 复用于各业务模块。
 * 内部统一调 POST /api/imports/upload，按 source 路由到对应 adapter，
 * 兼容各平台导出的 .xlsx/.xls/.csv。
 */
export function ImportUploadButton({
  source,
  claimWorkWechatId,
  requireWorkWechat = false,
  label = "导入 Excel",
  invalidateKeys = [],
  templateColumns,
  templateVariant,
  columnsNote = DEFAULT_COLUMNS_NOTE,
  onUploaded,
  onExistingBatch,
  tooLargeHint,
  successHint,
  size = "middle",
}: Props) {
  const qc = useQueryClient();
  const [uploading, setUploading] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const downloadTemplate = async () => {
    setDownloading(true);
    try {
      const blob = await downloadImportTemplate(source, templateVariant);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = templateVariant === "jst" ? "聚水潭商品资料-空模板.xlsx" : `${source}-template.xlsx`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      message.error(extractErrorMessage(err, "模板下载失败，请稍后重试"));
    } finally {
      setDownloading(false);
    }
  };

  const refresh = () => {
    for (const key of invalidateKeys) {
      void qc.invalidateQueries({ queryKey: key });
    }
    void qc.invalidateQueries({ queryKey: ["import-batches"] });
  };

  const uploadProps: UploadProps = {
    beforeUpload: async (file) => {
      if (requireWorkWechat && !claimWorkWechatId) {
        message.warning("请先选择本批认领使用的工作微信");
        return false;
      }
      setUploading(true);
      try {
        const resp = claimWorkWechatId
          ? await uploadImportFile(source, file as File, undefined, claimWorkWechatId)
          : await uploadImportFile(source, file as File);
        message.success(`上传成功，已创建导入批次，解析中…${successHint ?? ""}`);
        refresh();
        onUploaded?.(resp.batch_id);
      } catch (err) {
        const existingBatchId = isApiError(err) && err.response.data.code === "IMPORT_DUPLICATE_FILE"
          ? err.response.data.details?.existing_batch_id
          : undefined;
        if (onExistingBatch && typeof existingBatchId === "string" && existingBatchId) {
          message.info("该文件已有导入记录，正在查看处理结果");
          onExistingBatch(existingBatchId);
        } else {
          message.error(importUploadErrorMessage(err, tooLargeHint));
        }
      } finally {
        setUploading(false);
      }
      return false; // 阻止 antd 默认上传
    },
    showUploadList: false,
    accept: ".csv,.xlsx,.xls",
  };

  const showTemplate = () => {
    if (!templateColumns?.length) return;
    Modal.info({
      title: "支持的表头列（兼容各平台导出 Excel/CSV）",
      width: 560,
      content: (
        <div style={{ maxHeight: 320, overflow: "auto" }}>
          <p style={{ color: "#475569", marginBottom: 8 }}>{columnsNote}</p>
          <div>{templateColumns.join("、")}</div>
        </div>
      ),
    });
  };

  return (
    <Space wrap>
      <Upload {...uploadProps}>
        <Button icon={<UploadOutlined />} loading={uploading} size={size}>
          {label}
        </Button>
      </Upload>
      {["manual_style_sku", "manual_blogger", "manual_promotion", "manual_blogger_work", "manual_blogger_audience"].includes(source) && (
        <Button icon={<DownloadOutlined />} size={size} loading={downloading} onClick={() => void downloadTemplate()}>
          {templateVariant === "jst" ? "下载聚水潭空模板" : "下载空模板"}
        </Button>
      )}
      {templateColumns?.length ? (
        <Button type="link" size={size} onClick={showTemplate}>
          列说明
        </Button>
      ) : null}
    </Space>
  );
}
