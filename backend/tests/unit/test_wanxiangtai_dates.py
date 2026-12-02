from datetime import date, datetime

import pytest

from app.modules.importer.adapters.wanxiangtai import WanxiangtaiImportAdapter


@pytest.mark.parametrize(
    "value",
    [
        "20261201",
        "2026-12-01",
        "2026/12/01",
        "20261201至20261201",
        "2026-12-01 00:00:00",
        date(2026, 12, 1),
        datetime(2026, 12, 1),
    ],
)
def test_single_day_export_dates(value):
    adapter = WanxiangtaiImportAdapter()
    parsed = adapter.parse_row({"主体ID": "TEST", "日期": value, "花费": "30"}, None)
    assert parsed["date"] == date(2026, 12, 1)
    assert not adapter.validate(parsed)


def test_multiple_day_total_is_rejected_without_moving_money_to_one_day():
    adapter = WanxiangtaiImportAdapter()
    parsed = adapter.parse_row({"主体ID": "TEST", "日期": "20261130至20261201", "花费": "30"}, None)
    assert parsed["date"] == "20261130至20261201"
    assert "按日明细导出" in adapter.validate(parsed)[0]


@pytest.mark.parametrize("value", ["20260230", "2026-13-01", "", None])
def test_invalid_date_still_rejected(value):
    adapter = WanxiangtaiImportAdapter()
    assert adapter.validate(adapter.parse_row({"主体ID": "TEST", "日期": value}, None))
