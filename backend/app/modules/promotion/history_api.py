"""历史导入不使用普通推广单上传者代替原 PR。"""

import json
from typing import Annotated
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import APIRouter, File, Form, UploadFile
from openpyxl.utils.exceptions import InvalidFileException

from app.core.exceptions import AppException, PermissionDeniedError
from app.modules.auth.deps import CurrentActiveUser, SessionDep
from app.modules.promotion.history_service import ImportResult, Preview, commit, preview
from app.modules.promotion.history_workbook import MAX_BYTES
from app.modules.promotion.service import PromotionService

router = APIRouter(prefix="/api/promotions/history-import", tags=["historical-cooperation"])
_INPUT_ERRORS = (ValueError, TypeError, KeyError, BadZipFile, ParseError, InvalidFileException)


async def authorized_file(session: SessionDep, user: CurrentActiveUser, file: UploadFile) -> bytes:
    try:
        if not await PromotionService(session).can_import_history(user):
            raise PermissionDeniedError("历史合作导入需推广建单、历史款项及跨 PR 的访问权限")
        if not (file.filename or "").lower().endswith(".xlsx"):
            raise ValueError("请上传标准 XLSX 模板")
        raw = await file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("文件超过12MB，请分批整理")
        return raw
    finally:
        await file.close()


@router.post("/preview", response_model=Preview)
async def preview_history(
    session: SessionDep, user: CurrentActiveUser, file: Annotated[UploadFile, File()]
) -> Preview:
    try:
        raw = await authorized_file(session, user, file)
        return await preview(session, user, raw)
    except _INPUT_ERRORS as exc:
        raise AppException(
            str(exc) if isinstance(exc, ValueError) else "无法解析标准工作簿",
            code="HISTORY_INVALID",
            status_code=422,
        ) from exc


@router.post("/commit", response_model=ImportResult)
async def commit_history(
    session: SessionDep,
    user: CurrentActiveUser,
    file: Annotated[UploadFile, File()],
    preview_token: Annotated[str, Form(min_length=64, max_length=64)],
    selected_ids: Annotated[str, Form(max_length=2000000)],
) -> ImportResult:
    try:
        raw = await authorized_file(session, user, file)
        selected = json.loads(selected_ids)
        if not isinstance(selected, list) or not all(isinstance(key, str) for key in selected):
            raise ValueError("勾选记录格式不正确")
        result = await commit(session, user, raw, preview_token, selected)
        await session.commit()
        return result
    except _INPUT_ERRORS as exc:
        await session.rollback()
        raise AppException(
            str(exc) if isinstance(exc, ValueError) else "无法解析标准工作簿",
            code="HISTORY_INVALID",
            status_code=422,
        ) from exc
