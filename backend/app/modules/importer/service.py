"""U06a 导入服务（ImportService）。

按 nfr-design-patterns.md P-U06a-03/04/05 实现：
- ``upload``：**DB 先行 + UNIQUE 原子去重 + R2 失败补偿**（NF-2）/ 三层大小防护 L2（NF-6）
- ``get_batch`` / ``list_batches``：读查询
- ``retry``：**原子 claim 互斥**（NF-3）+ **两类失败分流**（FB-E）
- ``download_errors``：失败明细 CSV（**csv_safe injection 防护**）

关键设计：
- 用 U01 R2 helper（``upload_bytes`` / ``get_object_bytes``），**不碰 Attachment ORM**（FB-A）
- source 白名单校验（``ImportAdapterRegistry.sources()``）
- run_import_batch 懒导入（避免 service ↔ task 循环依赖）
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Iterable, Sequence
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.attachment import BucketKind
from app.core.attachment import attachment_service as _default_attachment_service
from app.core.audit import AuditService
from app.core.config import settings
from app.core.exceptions import PermissionDeniedError, ValidationError
from app.core.metrics import (
    import_file_size_bytes,
    import_retry_total,
)
from app.core.security.field_permissions import build_field_perm_context
from app.core.security.permissions import EffectivePermissions
from app.modules.auth.models import User
from app.modules.auth.repository import PermissionRepository, RoleRepository
from app.modules.importer import access
from app.modules.importer.conflicts import ImportConflictRepository
from app.modules.importer.domain import compute_sha256, csv_safe, safe_filename
from app.modules.importer.exceptions import (
    ImportBatchBusyError,
    ImportBatchNotFoundError,
    ImportDuplicateFileError,
    ImportFileTooLargeError,
    ImportFormatUnsupportedError,
    ImportMappingVersionNotFoundError,
    ImportRetryExhaustedError,
    ImportSourceUnknownError,
    ImportStorageError,
)
from app.modules.importer.masking import mask_raw_data, masked_source_columns
from app.modules.importer.models import ImportBatch, ImportJob
from app.modules.importer.registry import ImportAdapterRegistry
from app.modules.importer.repository import (
    FieldMappingRepository,
    ImportBatchListFilters,
    ImportBatchRepository,
    ImportJobRepository,
)
from app.modules.importer.schemas import (
    ImportImageSummary,
    ImportJobFilledItem,
    ImportJobImageNote,
    ImportJobNoteItem,
)

log = logging.getLogger(__name__)

# 文件格式白名单（扩展名 + MIME，P-U06a-05）
_ALLOWED_EXT = (".csv", ".xlsx", ".xls")
_ALLOWED_MIME = frozenset(
    {
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",  # 部分浏览器对 csv 用此 MIME
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",  # 兜底（以扩展名为准）
    }
)


class ImportService:
    """统一导入服务。"""

    def __init__(self, session, attachment_service=None) -> None:  # type: ignore[no-untyped-def]
        self._session = session
        self._repo = ImportBatchRepository(session)
        self._job_repo = ImportJobRepository(session)
        self._audit = AuditService(session)
        self._attachment = attachment_service or _default_attachment_service

    # ============================================================
    # upload（DB 先行 + UNIQUE 原子去重 + R2 补偿，NF-2）
    # ============================================================

    async def upload(
        self,
        *,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        source: str,
        user: User,
        mapping_version: int | None = None,
        claim_work_wechat_id: UUID | None = None,
    ) -> ImportBatch:
        """上传导入文件，创建 batch（status=processing）并异步触发解析。

        Args:
            content: 已读入内存的文件字节（handler 负责读取，L2 大小兜底在此校验）。
            filename / content_type: 原始文件名与 MIME（格式白名单校验）。
            source: 导入来源（须在 ImportAdapterRegistry 白名单内）。
            mapping_version: 指定字段映射版本；None → 用 active 版本（可为空）。

        Raises:
            ImportSourceUnknownError(422) / ImportFormatUnsupportedError(422) /
            ImportFileTooLargeError(422) / ImportMappingVersionNotFoundError(422) /
            ImportDuplicateFileError(409) / ImportStorageError(500)
        """
        access.require_new_input(source)
        # 0. source 白名单（NF：upload 时拒未注册）
        if source not in ImportAdapterRegistry.sources():
            raise ImportSourceUnknownError(source)
        from app.modules.blogger.claim_service import BloggerClaimService
        from app.modules.importer.adapters.blogger import BloggerImportAdapter

        if isinstance(ImportAdapterRegistry.get(source), BloggerImportAdapter):
            claims = BloggerClaimService(self._session)
            claim_access = await claims.access(user)
            if claim_work_wechat_id is not None or (
                claim_access.enabled and claim_access.can_self_claim and not claim_access.manager
            ):
                await claims.validate_work_wechat(claim_work_wechat_id, user)
        elif claim_work_wechat_id is not None:
            raise ValidationError("仅博主导入可指定认领工作微信")

        # 1. 格式白名单（扩展名 + MIME）
        self._assert_format(filename, content_type)

        # 2. L2 大小兜底（NF-6）+ 流式 hash
        size_bytes = len(content)
        if size_bytes > settings.IMPORT_MAX_FILE_MB * 1024 * 1024:
            raise ImportFileTooLargeError()
        file_hash, _ = compute_sha256(io.BytesIO(content))
        import_file_size_bytes.labels(source=source).observe(size_bytes)

        # 捕获主键/租户为本地变量（避免后续 SAVEPOINT 回滚后再触发 ORM 懒加载）
        tenant_id = user.tenant_id
        actor_id = user.id

        # 3. 解析 mapping_version（指定 → 校验存在；None → 用 active）
        resolved_version = await self._resolve_mapping_version(source, mapping_version, tenant_id)

        # 4. NF-2 DB 先行：INSERT batch，靠 UNIQUE(tenant,source,hash) 原子拦并发
        batch_id = uuid4()
        r2_key = f"imports/{tenant_id}/{batch_id}/{safe_filename(filename)}"
        batch = ImportBatch(
            id=batch_id,
            tenant_id=tenant_id,
            source=source,
            file_hash=file_hash,
            original_filename=safe_filename(filename),
            file_r2_key=r2_key,
            file_bucket=settings.IMPORT_BUCKET,
            mapping_version=resolved_version,
            claim_work_wechat_id=claim_work_wechat_id,
            status="processing",
            created_by=actor_id,
        )
        # NF-2：INSERT + R2 写入同处于一个 SAVEPOINT —— 任一失败仅回滚该 savepoint，
        # 不污染请求事务其余部分；用 SAVEPOINT 而非 session.rollback()（后者会丢弃整个事务）。
        try:
            async with self._session.begin_nested():
                self._repo.add(batch)
                await self._session.flush()  # UNIQUE 冲突在此抛 IntegrityError

                # 5. flush 成功才写 R2（key 含 batch_id，并发不互相覆盖）
                try:
                    self._attachment.upload_bytes(
                        content,
                        bucket=cast(BucketKind, settings.IMPORT_BUCKET),
                        key=r2_key,
                        content_type=content_type or "application/octet-stream",
                    )
                except Exception as exc:
                    # NF-2 补偿：R2 写失败 → 抛出触发 savepoint 回滚（batch 行被撤销，无孤儿）
                    log.exception(
                        "import_upload_r2_failed",
                        extra={"batch_id": str(batch_id), "source": source},
                    )
                    raise ImportStorageError() from exc
        except IntegrityError as exc:
            existing = await self._repo.find_by_hash(tenant_id, source, file_hash)
            if source == "manual_style_sku" and existing is not None:
                return existing
            raise ImportDuplicateFileError(batch_id=existing.id if existing else None) from exc

        await self._audit.log(
            action="import.upload",
            resource="import_batch",
            resource_id=batch_id,
            after={"source": source, "file_hash": file_hash},
            user_id=actor_id,
        )
        await self._session.commit()
        await self._session.refresh(batch)

        # 6. 异步触发（懒导入避免循环依赖）
        from app.tasks.import_tasks import run_import_batch

        run_import_batch.delay(str(batch_id))
        return batch

    # ============================================================
    # upload_for_crawler（U13 系统 actor 入口，无 HTTP User）
    # ============================================================

    async def upload_for_crawler(
        self,
        *,
        content: bytes,
        source: str,
        tenant_id: UUID,
        filename: str,
        content_type: str = "text/csv",
        mapping_version: int | None = None,
    ) -> tuple[ImportBatch, bool]:
        """采集 Worker 创建或幂等复用批次，返回 ``(batch, should_enqueue)``。

        与 ``upload`` 共用核心逻辑，但 actor_id=None（audit actor_type=worker），
        tenant_id 由调用方（CrawlerTaskService，system_context）显式传入。
        source 已由 platform 映射，不再校验白名单失败时静默（缺 adapter → batch.failed）。
        """
        access.require_new_input(source)
        if source not in ImportAdapterRegistry.sources():
            raise ImportSourceUnknownError(source)
        self._assert_format(filename, content_type)
        if not content:
            raise ImportFormatUnsupportedError("导入文件不能为空")

        size_bytes = len(content)
        if size_bytes > settings.IMPORT_MAX_FILE_MB * 1024 * 1024:
            raise ImportFileTooLargeError()
        file_hash, _ = compute_sha256(io.BytesIO(content))
        import_file_size_bytes.labels(source=source).observe(size_bytes)

        resolved_version = await self._resolve_mapping_version(source, mapping_version, tenant_id)
        batch_id = uuid4()
        r2_key = f"imports/{tenant_id}/{batch_id}/{safe_filename(filename)}"
        batch = ImportBatch(
            id=batch_id,
            tenant_id=tenant_id,
            source=source,
            file_hash=file_hash,
            original_filename=safe_filename(filename),
            file_r2_key=r2_key,
            file_bucket=settings.IMPORT_BUCKET,
            mapping_version=resolved_version,
            status="processing",
            created_by=None,
        )
        try:
            async with self._session.begin_nested():
                self._repo.add(batch)
                await self._session.flush()
                try:
                    self._attachment.upload_bytes(
                        content,
                        bucket=cast(BucketKind, settings.IMPORT_BUCKET),
                        key=r2_key,
                        content_type=content_type,
                    )
                except Exception as exc:
                    log.exception(
                        "crawler_import_upload_r2_failed",
                        extra={"batch_id": str(batch_id), "source": source},
                    )
                    raise ImportStorageError() from exc
        except IntegrityError as exc:
            existing = await self._repo.find_by_hash(tenant_id, source, file_hash)
            if existing is None:
                raise ImportDuplicateFileError() from exc
            should_enqueue = False
            if existing.status == "failed":
                # 仅允许观察到该 failed generation 的请求原子 claim。updated_at
                # 作为版本栅栏，避免另一个迟到事务覆盖已重新执行后的终态。
                claimed_id = (
                    await self._session.execute(
                        text(
                            "UPDATE import_batch SET status='processing', "
                            "error_summary=NULL, mapping_version=:mapping_version, "
                            "updated_at=NOW() WHERE id=:id AND status='failed' "
                            "AND updated_at=:observed_updated_at RETURNING id"
                        ),
                        {
                            "id": str(existing.id),
                            "mapping_version": resolved_version,
                            "observed_updated_at": existing.updated_at,
                        },
                    )
                ).scalar_one_or_none()
                should_enqueue = claimed_id is not None
                await self._session.refresh(existing)
            await self._audit.log(
                action="import.reuse_via_crawler",
                resource="import_batch",
                resource_id=existing.id,
                after={
                    "source": source,
                    "file_hash": file_hash,
                    "mapping_version": existing.mapping_version,
                    "should_enqueue": should_enqueue,
                },
                actor_type="worker",
            )
            return existing, should_enqueue

        await self._audit.log(
            action="import.upload_via_crawler",
            resource="import_batch",
            resource_id=batch_id,
            after={"source": source, "file_hash": file_hash},
            actor_type="worker",
        )
        # 由 CrawlerTaskService 与任务终态、凭据副作用在同一事务提交；
        # 提交后再投递导入任务，避免并发结果回传重复建批次。
        return batch, True

    # ============================================================
    # retry（原子 claim 互斥 NF-3 + 两类失败分流 FB-E）
    # ============================================================

    async def retry(self, batch_id: UUID, user: User, perms: EffectivePermissions) -> ImportBatch:
        """重试导入批次（仅 partial / failed 可重试，retry_count<3）。

        FB-E 两类分流：
        - partial（有 failed 行）→ only_failed=True，仅重跑失败行（原地更新 attempt_count）
        - failed（解析失败 / 全行失败，无 failed 行）→ only_failed=False，整文件重跑

        NF-3 原子 claim：``claim_for_retry`` UPDATE WHERE status IN(partial,failed)
        RETURNING 保证同一 batch 同时只有一个 runner（防并发 retry / 重复点击）。

        来源级权限（8a-7）：看不到该来源 → 404（不暴露存在性）；能看但没有该来源的写权限 → 403。

        Raises:
            ImportBatchNotFoundError(404) / PermissionDeniedError(403) /
            ImportRetryExhaustedError(409) / ImportBatchBusyError(409)
        """
        batch = await self._repo.get_by_id(batch_id)
        if batch is None or not access.can_view(perms, batch.source):
            raise ImportBatchNotFoundError(batch_id)
        access.require_write(perms, batch.source)

        claimed = await self._repo.claim_for_retry(batch_id, user.tenant_id)
        if claimed is None:
            # 区分耗尽 vs 忙碌（claim 返回 0 行的两种原因）
            if batch.retry_count >= 3:
                raise ImportRetryExhaustedError(batch_id)
            raise ImportBatchBusyError(batch_id)

        await self._audit.log(
            action="import.retry",
            resource="import_batch",
            resource_id=batch_id,
            after={"retry_count": claimed.retry_count},
            user_id=user.id,
        )
        await self._session.commit()
        import_retry_total.labels(source=claimed.source).inc()

        # FB-E 两类分流：有 failed 行 → 仅重跑失败行；否则整文件重跑
        only_failed = claimed.failed > 0
        countdown = {1: 1, 2: 5, 3: 30}.get(claimed.retry_count, 30)

        from app.tasks.import_tasks import run_import_batch

        run_import_batch.apply_async(
            args=[str(batch_id)],
            kwargs={"only_failed": only_failed},
            countdown=countdown,
        )
        return claimed

    # ============================================================
    # Read
    # ============================================================

    async def get_batch(
        self, batch_id: UUID, user: User, perms: EffectivePermissions
    ) -> ImportBatch:
        """取批次；不存在、跨租户或查看者看不到该来源 → 404（8a-7，不暴露存在性）。"""
        batch = await self._repo.get_by_id(batch_id)
        if (
            batch is None
            or batch.tenant_id != user.tenant_id
            or not access.can_view(perms, batch.source)
        ):
            raise ImportBatchNotFoundError(batch_id)
        return batch

    async def list_batches(
        self,
        *,
        filters: ImportBatchListFilters,
        page: int,
        page_size: int,
        user: User,
        perms: EffectivePermissions,
    ) -> tuple[Sequence[ImportBatch], int]:
        """批次列表，只含查看者可见的来源（8a-7）。

        Raises:
            PermissionDeniedError(403)：一个可见来源都没有，或指定了不可见的 ``source``。
        """
        sources = access.visible_sources(perms)
        if sources is not None:
            if not sources:
                raise PermissionDeniedError(
                    "缺少权限 importer.batch:read",
                    details={"required_scope": "importer.batch", "required_action": "read"},
                )
            if filters.source and filters.source not in sources:
                access.require_view(perms, filters.source)
        return await self._repo.list_with_filters(
            tenant_id=user.tenant_id,
            filters=filters,
            page=page,
            page_size=page_size,
            sources=sources,
        )

    async def pending_conflicts(self, batch_ids: Iterable[UUID]) -> dict[UUID, int]:
        """一页批次各自仍待处理的冲突条数（一条 GROUP BY，8a-6）。"""
        return await ImportConflictRepository(self._session).pending_by_batch(batch_ids)

    async def image_summaries(self, batch_ids: Iterable[UUID]) -> dict[UUID, ImportImageSummary]:
        """一页批次各自的内嵌图补主图款数（一条 GROUP BY）；没读过内嵌图的批次不在结果里。"""
        known = ImportImageSummary.model_fields
        counts = await self._job_repo.image_summary_by_batch(batch_ids)
        return {
            batch_id: ImportImageSummary(**{k: n for k, n in by_status.items() if k in known})
            for batch_id, by_status in counts.items()
        }

    async def batch_notes(
        self,
        batch_id: UUID,
        user: User,
        perms: EffectivePermissions,
        *,
        page: int,
        page_size: int,
    ) -> tuple[list[ImportJobNoteItem], int]:
        """失败或有附加明细的行；失败原因复用 runner 的安全文案，不返回原始数据。"""
        batch = await self.get_batch(batch_id, user, perms)
        jobs, total = await self._job_repo.list_with_notes(batch.id, page=page, page_size=page_size)
        items: list[ImportJobNoteItem] = []
        for job in jobs:
            notes = job.notes or {}
            items.append(
                ImportJobNoteItem(
                    kind=notes.get("kind"),
                    correction=(self._correction_info(batch, job, perms)),
                    corrections=job.corrections or [],
                    row_number=job.row_number,
                    status=job.status,
                    error_detail=job.error_detail if job.status == "failed" else None,
                    warnings=[str(w) for w in notes.get("warnings") or []],
                    filled=[ImportJobFilledItem(**f) for f in notes.get("filled") or []],
                    image=ImportJobImageNote(**notes["image"]) if notes.get("image") else None,
                )
            )
        return items, total

    def _correction_info(
        self, batch: ImportBatch, job: ImportJob, perms: EffectivePermissions
    ) -> dict[str, Any] | None:
        from app.modules.importer.adapters.jst import is_jst_row, parse_jst_row

        if batch.source != "manual_style_sku" or not is_jst_row(job.raw_data):
            return None
        parsed = parse_jst_row(job.raw_data)
        return {
            "style_code": parsed.get("style_code"),
            "sku_code": parsed.get("sku_code"),
            "color": parsed.get("color"),
            "size": parsed.get("size"),
            "can_correct": job.status == "failed" and access.can_write(perms, batch.source),
        }

    # ============================================================
    # download_errors（失败明细 CSV + csv_safe injection 防护）
    # ============================================================

    async def build_error_csv(
        self, batch_id: UUID, user: User, perms: EffectivePermissions
    ) -> bytes:
        """生成失败明细 CSV（UTF-8 BOM + csv_safe 危险前缀转义）。

        列：row_number / error_detail / attempt_count / raw_data(JSON)。
        raw_data 各值与 error_detail 经 ``csv_safe`` 防 Excel 公式注入。
        raw_data 里受保护字段（成本价、采购价、博主报价 / 微信 / 手机）对应的列按查看者的
        字段读权限遮成「***」（8a-7，``importer/masking.py``）；error_detail 由 runner 保证
        不含 SQL 参数（``_row_error_detail``），只过 ``csv_safe``。
        """
        batch = await self.get_batch(batch_id, user, perms)  # 404 + 租户 + 来源可见性
        failed_jobs = await self._job_repo.list_failed(batch.id)

        field_ctx = await build_field_perm_context(
            user.id, RoleRepository(self._session), PermissionRepository(self._session)
        )
        from app.modules.blogger.claim_access import contact_field_context, load_blogger_access

        # 失败行未必解析成功，不能猜目标博主；启用后普通 PR 的联系方式保守遮罩。
        field_ctx = contact_field_context(await load_blogger_access(self._session, user, []), None)
        adapter = ImportAdapterRegistry.get(batch.source)
        columns = await self._batch_mapping_columns(batch)
        masked = masked_source_columns(adapter, columns, field_ctx)

        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM（Excel 中文不乱码）
        writer = csv.writer(buf)
        writer.writerow(["row_number", "error_detail", "attempt_count", "raw_data"])
        for job in failed_jobs:
            raw = mask_raw_data(job.raw_data, masked)
            writer.writerow(
                [
                    job.row_number,
                    csv_safe(job.error_detail),
                    job.attempt_count,
                    csv_safe(json.dumps(raw, ensure_ascii=False)),
                ]
            )
        return buf.getvalue().encode("utf-8")

    async def _batch_mapping_columns(self, batch: ImportBatch) -> list[dict[str, Any]] | None:
        """批次所用映射版本的 columns；没有版本（用内置默认）→ None。"""
        if batch.mapping_version is None:
            return None
        mapping = await FieldMappingRepository(self._session).get_by_version(
            batch.tenant_id, batch.source, batch.mapping_version
        )
        if mapping is None:
            return None
        columns = (mapping.mapping_config or {}).get("columns")
        return list(columns) if isinstance(columns, list) else None

    # ============================================================
    # Private helpers
    # ============================================================

    @staticmethod
    def _assert_format(filename: str | None, content_type: str | None) -> None:
        """扩展名 + MIME 双白名单（P-U06a-05）。"""
        name = (filename or "").lower()
        if not name.endswith(_ALLOWED_EXT):
            raise ImportFormatUnsupportedError()
        if content_type and content_type.lower() not in _ALLOWED_MIME:
            raise ImportFormatUnsupportedError()

    async def _resolve_mapping_version(
        self, source: str, mapping_version: int | None, tenant_id: UUID
    ) -> int | None:
        """解析映射版本：指定 → 校验存在；None → 用 active（可为空）。"""
        from app.modules.importer.repository import FieldMappingRepository

        repo = FieldMappingRepository(self._session)
        if mapping_version is not None:
            mapping = await repo.get_by_version(tenant_id, source, mapping_version)
            if mapping is None:
                raise ImportMappingVersionNotFoundError()
            return mapping_version
        active = await repo.get_active(tenant_id, source)
        return active.version if active else None


__all__ = ["ImportService"]
