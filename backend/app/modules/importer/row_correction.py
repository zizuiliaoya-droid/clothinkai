"""补齐单行：批次锁与重试互斥，原始文件证据永久保留。"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from app.core.security.permissions import EffectivePermissions
from app.modules.auth.models import User
from app.modules.importer.schemas import ImportRowCorrection

if TYPE_CHECKING:
    from app.modules.importer.service import ImportService

from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.modules.importer import access
from app.modules.importer.adapters.jst import is_jst_row, parse_jst_row, seed_images
from app.modules.importer.adapters.style_sku import StyleSkuImportAdapter
from app.modules.importer.exceptions import ImportBatchBusyError
from app.modules.importer.models import ImportBatch, ImportJob
from app.modules.importer.outcome import BatchSeen, ImportRowContext


async def correct_row(
    service: "ImportService",
    batch_id: UUID,
    row_number: int,
    payload: ImportRowCorrection,
    user: User,
    perms: EffectivePermissions,
) -> ImportBatch:
    batch = await service.get_batch(batch_id, user, perms)
    access.require_write(perms, batch.source)
    session = service._session
    batch = (
        await session.execute(
            select(ImportBatch)
            .where(ImportBatch.id == batch_id, ImportBatch.tenant_id == user.tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if batch.status == "processing":
        raise ImportBatchBusyError(batch_id)
    job = (
        await session.execute(
            select(ImportJob)
            .where(
                ImportJob.batch_id == batch_id,
                ImportJob.row_number == row_number,
                ImportJob.tenant_id == user.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if (
        batch.source != "manual_style_sku"
        or job is None
        or job.status != "failed"
        or not is_jst_row(job.raw_data)
    ):
        raise ValidationError("仅可处理聚水潭导入失败行，请刷新结果")
    from app.tasks.import_tasks import _JOB_STATUS, _job_notes, _recount_from_jobs

    parsed = parse_jst_row(job.raw_data)
    before = {name: parsed.get(name) for name in ("color", "size")}
    if payload.action == "skip":
        job.status = "skipped"
        job.notes = {"warnings": [f"已明确跳过非实物行：{payload.reason}"]}
    else:
        parsed["color"], parsed["size"] = payload.color, payload.size
        adapter = StyleSkuImportAdapter()
        errors = adapter.validate(parsed)
        if errors:
            raise ValidationError("；".join(errors))
        seen = BatchSeen()
        await seed_images(session, batch_id, seen)
        outcome = await adapter.upsert_with_context(
            parsed,
            session=session,
            ctx=ImportRowContext(
                tenant_id=user.tenant_id,
                source=batch.source,
                batch_id=batch_id,
                row_number=row_number,
                actor_id=user.id,
                batch_seen=seen,
            ),
        )
        job.status = _JOB_STATUS[outcome.kind]
        job.target_resource_id = outcome.resource_id
        job.notes = _job_notes(outcome)
    record = {
        "action": payload.action,
        "reason": payload.reason,
        "color": payload.color,
        "size": payload.size,
        "actor_id": str(user.id),
        "at": datetime.now(UTC).isoformat(),
    }
    job.corrections = [*(job.corrections or []), record]
    job.error_detail = None
    job.attempt_count += 1
    await service._audit.log(
        action="import.row.correct",
        resource="import_job",
        resource_id=job.id,
        before=before,
        after=record,
        user_id=user.id,
    )
    await session.flush()
    counts = await _recount_from_jobs(session, batch_id)
    for field in (
        "imported",
        "failed",
        "filled",
        "skipped",
        "conflicted",
        "warning_count",
        "filled_objects",
    ):
        setattr(batch, field, getattr(counts, field))
    batch.status = (
        "completed"
        if not counts.failed
        else ("failed" if counts.failed == counts.total_rows else "partial")
    )
    batch.error_summary = f"{counts.failed} 行失败" if counts.failed else None
    await session.commit()
    return batch
