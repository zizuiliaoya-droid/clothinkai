"""真实PG覆盖、补录证据、同批主图及原文件离线回归。"""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import PermissionDeniedError, ValidationError
from app.core.security.permissions import EffectivePermissions
from app.modules.importer.adapters.jst import JST_COLUMNS, parse_jst_row
from app.modules.importer.adapters.style_sku import StyleSkuImportAdapter
from app.modules.importer.models import ImportJob
from app.modules.importer.row_correction import correct_row
from app.modules.importer.schemas import ImportRowCorrection
from app.modules.importer.service import ImportService
from app.tasks.import_tasks import _parse_xlsx
from tests.integration.test_import_style_sku_8a import env as _env_fixture

env = _env_fixture

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
HEADERS = [*JST_COLUMNS, "商品名称", "颜色", "规格", "采购价", "市场|吊牌价"]


async def test_correction_scope_and_concurrent_submit(env):
    from app.modules.importer.exceptions import ImportBatchNotFoundError

    batch_id, _ = await env.run(
        [{"款式编码": env.sc("race"), "商品编码": env.kc("race")}], header=HEADERS
    )
    row = (await env.jobs(batch_id))[0]
    user = SimpleNamespace(id=env.user_id, tenant_id=env.tenant_id)
    perms = EffectivePermissions(str(env.user_id), frozenset({"product.import:write"}))
    payload = ImportRowCorrection(color="黑", size="M", reason="确认实物")
    async with env.Maker() as session:
        with pytest.raises(ImportBatchNotFoundError):
            await correct_row(
                ImportService(session),
                batch_id,
                row.row_number,
                payload,
                SimpleNamespace(id=env.user_id, tenant_id=uuid4()),
                perms,
            )
        with pytest.raises(PermissionDeniedError):
            await correct_row(
                ImportService(session),
                batch_id,
                row.row_number,
                payload,
                user,
                EffectivePermissions(str(env.user_id), frozenset({"importer.batch:read"})),
            )

    async def submit():
        async with env.Maker() as session:
            try:
                await correct_row(
                    ImportService(session), batch_id, row.row_number, payload, user, perms
                )
                return "success"
            except ValidationError:
                return "stale"

    assert sorted(await asyncio.gather(submit(), submit())) == ["stale", "success"]
    async with env.Maker() as session:
        job = (
            await session.execute(select(ImportJob).where(ImportJob.batch_id == batch_id))
        ).scalar_one()
        assert len(job.corrections) == 1 and job.attempt_count == 2


async def test_identical_product_file_returns_original_batch_without_enqueue(env, monkeypatch):
    import app.tasks.import_tasks as tasks
    from tests.integration.test_import_style_sku_8a import _xlsx

    queued = []
    monkeypatch.setattr(tasks.run_import_batch, "delay", lambda batch_id: queued.append(batch_id))
    content = _xlsx(HEADERS, [{"款式编码": env.sc("upload"), "商品编码": env.kc("upload")}])
    uploaded = []
    attachment = SimpleNamespace(
        upload_bytes=lambda *args, **kwargs: uploaded.append(kwargs["key"])
    )
    user = SimpleNamespace(id=env.user_id, tenant_id=env.tenant_id)
    async with env.Maker() as session:
        service = ImportService(session, attachment)
        first = await service.upload(
            content=content,
            filename="goods.xlsx",
            content_type=None,
            source="manual_style_sku",
            user=user,
        )
        env.batch_ids.append(first.id)
        second = await service.upload(
            content=content,
            filename="goods.xlsx",
            content_type=None,
            source="manual_style_sku",
            user=user,
        )
        assert second.id == first.id and len(uploaded) == 1 and len(queued) == 1


@pytest.mark.parametrize("original_source", ["upload", "external"])
async def test_consecutive_external_images_preserve_retained_fallback(env, original_source):
    original_url = "https://original.example/a.jpg" if original_source == "external" else None
    original_key = "original/upload-a.jpg" if original_source == "upload" else None
    style_id = await env.style("retained", url=original_url)
    if original_key:
        await env._exec(
            "UPDATE style SET main_image_key=:key WHERE id=:id", key=original_key, id=style_id
        )
    # 后端只校验URL语法，不抓图；B/C均假定在浏览器加载失败。
    for next_url in ("https://unavailable.example/b.jpg", "https://unavailable.example/c.jpg"):
        _, result = await env.run(
            [
                {
                    "款式编码": env.sc("retained"),
                    "商品编码": env.kc("retained"),
                    "颜色及规格": "蓝;M",
                    "图片": next_url,
                }
            ],
            header=HEADERS,
        )
        assert result["failed"] == 0
        style = await env.one("SELECT * FROM style WHERE id=:id", id=style_id)
        assert style.external_image_url == next_url and style.main_image_key is None
        assert style.previous_image_key == original_key
        assert style.previous_image_url == original_url


async def test_jst_overwrite_whitelist_first_image_zero_and_cost_preservation(env):
    style_id = await env.style("a", url="https://old.example/a.jpg")
    await env._exec("UPDATE style SET main_image_key='old/upload.jpg' WHERE id=:id", id=style_id)
    await env.sku("a", style_id, cost_price=12)
    first = {
        "款式编码": env.sc("a"),
        "商品编码": env.kc("a"),
        "颜色及规格": "红;M",
        "商品简称": "新简称",
        "成本价": 0,
        "基本售价": 0,
        "图片": "https://new.example/a b.jpg?x=中文&sig=%2F",
        "商品名称": "禁读",
        "颜色": "禁读",
        "规格": "禁读",
        "采购价": "非法值",
        "市场|吊牌价": "非法值",
        "其它属性1": "属性",
        "其它属性2": "属性二",
        "其它属性3": "属性三",
        "供应商名称": "供应商文本",
    }
    batch_id, result = await env.run(
        [first, {**first, "商品编码": env.kc("b"), "图片": "https://last.example/z.jpg"}],
        header=HEADERS,
    )
    assert result["failed"] == 0
    row = await env.one("SELECT * FROM style WHERE id=:id", id=style_id)
    assert row.style_name == "新简称" and row.main_image_key is None
    assert row.previous_image_key == "old/upload.jpg"
    assert row.external_image_url == "https://new.example/a%20b.jpg?x=%E4%B8%AD%E6%96%87&sig=%2F"
    sku = await env.one("SELECT * FROM sku WHERE sku_code=:c", c=env.kc("a"))
    assert sku.color == "红" and sku.size == "M" and sku.cost_price == 0
    assert sku.supplier_name == "供应商文本" and sku.other_attribute_3 == "属性三"
    goods = await env.goods_row(env.sc("a"))
    await env._exec(
        "UPDATE goods_style_item SET single_goods_cost=99 WHERE goods_main_id=:id", id=goods.id
    )
    _, result = await env.run(
        [{**first, "商品简称": None, "图片": "javascript:bad", "成本价": 25, "供应商名称": None}],
        header=HEADERS,
    )
    assert result["failed"] == 0
    assert (await env.style_row("a")).style_name == "新简称"
    assert (await env.goods_items(goods.id))[0].single_goods_cost == 99
    assert (
        await env.one("SELECT supplier_name FROM sku WHERE sku_code=:c", c=env.kc("a"))
    ).supplier_name == "供应商文本"
    assert (await env.jobs(batch_id))[0].notes["image"]["status"] == "set"


async def test_jst_correct_only_one_row_preserves_raw_and_rejects_stale(env):
    first = {
        "款式编码": env.sc("c"),
        "商品编码": env.kc("c"),
        "颜色及规格": "蓝;M",
        "图片": "https://first.example/a.jpg",
    }
    failed = {
        **first,
        "商品编码": env.kc("d"),
        "颜色及规格": "蓝",
        "图片": "https://second.example/a.jpg",
    }
    batch_id, result = await env.run(
        [first, failed, {**failed, "商品编码": env.kc("e")}], header=HEADERS
    )
    assert result["failed"] == 2
    user = SimpleNamespace(id=env.user_id, tenant_id=env.tenant_id)
    perms = EffectivePermissions(str(env.user_id), frozenset({"product.import:write"}))
    async with env.Maker() as session:
        service = ImportService(session)
        notes, _ = await service.batch_notes(batch_id, user, perms, page=1, page_size=10)
        assert notes[0].status == "failed" and notes[0].correction["size"] is None
        row_number = notes[0].row_number
        payload = ImportRowCorrection(color="蓝", size="L", reason="核对实物")
        await correct_row(service, batch_id, row_number, payload, user, perms)
        job = (
            await session.execute(
                select(ImportJob).where(
                    ImportJob.batch_id == batch_id, ImportJob.row_number == row_number
                )
            )
        ).scalar_one()
        assert job.raw_data["颜色及规格"] == "蓝"
        assert job.corrections[0]["size"] == "L" and job.attempt_count == 2
        with pytest.raises(ValidationError):
            await correct_row(service, batch_id, row_number, payload, user, perms)
    assert (await env.style_row("c")).external_image_url == first["图片"]
    remaining = [j for j in await env.jobs(batch_id) if j.status == "failed"]
    assert len(remaining) == 1
    async with env.Maker() as session:
        batch = await correct_row(
            ImportService(session),
            batch_id,
            remaining[0].row_number,
            ImportRowCorrection(action="skip", reason="非实物补差价"),
            user,
            perms,
        )
        assert batch.failed == 0 and batch.status == "completed"


async def test_actual_export_offline_1326_rows(env):
    path = os.getenv("JST_SAMPLE_PATH")
    if not path:
        pytest.skip("用户原文件只通过本地只读挂载提供")
    rows = _parse_xlsx(Path(path).read_bytes())
    assert len(rows) == 1326
    parsed = [parse_jst_row(raw) for _, raw in rows]
    adapter = StyleSkuImportAdapter()
    assert sum(bool(p.get("external_image_url")) for p in parsed) == 1317
    assert sum(not p.get("goods_short_name") for p in parsed) == 162
    assert sum(not p.get("size") for p in parsed) == 10
    assert sum(not p.get("color") for p in parsed) == 4
    assert sum(bool(adapter.validate(p)) for p in parsed) == 10
    # 独立数据库运行真实行内容；只为测试清理追加唯一编码后缀，不修改用户文件。
    raw_rows = [
        {
            **raw,
            "款式编码": str(raw["款式编码"]) + env.suffix,
            "商品编码": str(raw["商品编码"]) + env.suffix,
        }
        for _, raw in rows
    ]
    batch_id, result = await env.run(raw_rows, header=list(rows[0][1]))
    assert result["failed"] == 10 and result["imported"] == 1316

    user = SimpleNamespace(id=env.user_id, tenant_id=env.tenant_id)
    perms = EffectivePermissions(str(env.user_id), frozenset({"product.import:write"}))
    failed = [job for job in await env.jobs(batch_id) if job.status == "failed"]
    for job in failed:
        async with env.Maker() as session:
            await correct_row(
                ImportService(session),
                batch_id,
                job.row_number,
                ImportRowCorrection(
                    color="测试补录颜色", size="测试补录尺码", reason="离线验收人工补录"
                ),
                user,
                perms,
            )
    assert (await env.batch(batch_id)).failed == 0
    async with env.Maker() as session:
        corrected = (
            (
                await session.execute(
                    select(ImportJob).where(
                        ImportJob.batch_id == batch_id,
                        ImportJob.row_number.in_([job.row_number for job in failed]),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(corrected) == 10
        assert all(
            len(job.corrections) == 1 and not parse_jst_row(job.raw_data)["size"]
            for job in corrected
        )
