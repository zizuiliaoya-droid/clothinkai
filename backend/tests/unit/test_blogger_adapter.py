"""U06c BloggerImportAdapter 单元测试（parse_row + validate，纯函数无 DB）。"""

from __future__ import annotations

from decimal import Decimal

from app.modules.importer.adapters.blogger import (
    BloggerImportAdapter,
    _split_tags,
    _to_decimal,
    to_int,
)


def _adapter() -> BloggerImportAdapter:
    return BloggerImportAdapter()


# ---------------------------------------------------------------------------
# _split_tags
# ---------------------------------------------------------------------------


def test_split_tags_multiple_separators():
    assert _split_tags("美妆;护肤,穿搭；日常，通勤") == [
        "美妆",
        "护肤",
        "穿搭",
        "日常",
        "通勤",
    ]


def test_split_tags_strip_and_dedupe_empty():
    assert _split_tags(" 美妆 ; ; 护肤 ") == ["美妆", "护肤"]


def test_split_tags_empty():
    assert _split_tags(None) == []
    assert _split_tags("") == []
    assert _split_tags("   ") == []


def test_split_tags_single():
    assert _split_tags("美妆") == ["美妆"]


# ---------------------------------------------------------------------------
# to_int / _to_decimal
# ---------------------------------------------------------------------------


def test_to_int_thousands():
    assert to_int("12,500") == 12500
    assert to_int("1000") == 1000


def test_to_int_empty():
    assert to_int("") is None
    assert to_int(None) is None


def test_to_int_invalid_keeps_raw():
    assert to_int("abc") == "abc"
    assert to_int("12.5") == "12.5"  # float 串非 int → 原串


def test_to_decimal_no_float():
    result = _to_decimal("500.00")
    assert isinstance(result, Decimal)
    assert not isinstance(result, float)


def test_to_decimal_thousands():
    assert _to_decimal("1,299.50") == Decimal("1299.50")


def test_to_decimal_invalid_keeps_raw():
    assert _to_decimal("xyz") == "xyz"


# ---------------------------------------------------------------------------
# parse_row
# ---------------------------------------------------------------------------


def test_parse_row_default_mapping():
    row = {
        "小红书ID": "xhs001",
        "昵称": "小美",
        "粉丝数": "12,500",
        "报价": "500.00",
        "类目标签": "美妆;护肤",
        "质量标签": "优质",
    }
    parsed = _adapter().parse_row(row, None)
    assert parsed["xiaohongshu_id"] == "xhs001"
    assert parsed["nickname"] == "小美"
    assert parsed["follower_count"] == 12500
    assert parsed["quote"] == Decimal("500.00")
    assert parsed["category_tags"] == ["美妆", "护肤"]
    # 8b D5：质量标签只读，不取值，只记「文件给了」（非 spec 字段，只给整批提示用）
    assert "quality_tags" not in parsed
    assert parsed["quality_tags_present"] is True
    assert parsed["platform"] is None  # 缺列留空，由 validate 给出补平台提示


class _FakeMapping:
    def __init__(self, columns):
        self.mapping_config = {"columns": columns}


def test_parse_row_custom_mapping():
    mapping = _FakeMapping(
        [
            {"source_col": "博主ID", "target_field": "xiaohongshu_id", "type": "str"},
            {"source_col": "粉丝量", "target_field": "follower_count", "type": "int"},
            {"source_col": "标签", "target_field": "category_tags", "type": "list"},
        ]
    )
    parsed = _adapter().parse_row({"博主ID": "x9", "粉丝量": "8000", "标签": "A,B"}, mapping)
    assert parsed["xiaohongshu_id"] == "x9"
    assert parsed["follower_count"] == 8000
    assert parsed["category_tags"] == ["A", "B"]


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def _valid() -> dict:
    return {
        "xiaohongshu_id": "xhs001",
        "nickname": "小美",
        "platform": "小红书",
        "follower_count": 12500,
        "quote": Decimal("500.00"),
        "category_tags": ["美妆"],
    }


def test_validate_pass():
    assert _adapter().validate(_valid()) == []


def test_validate_missing_xhs_id():
    p = _valid()
    p["xiaohongshu_id"] = None
    errs = _adapter().validate(p)
    assert any("账号" in e for e in errs)


def test_validate_missing_nickname():
    p = _valid()
    p["nickname"] = ""
    errs = _adapter().validate(p)
    assert any("昵称" in e for e in errs)


def test_validate_negative_follower():
    p = _valid()
    p["follower_count"] = -1
    errs = _adapter().validate(p)
    assert any("粉丝数" in e for e in errs)


def test_validate_non_int_follower():
    p = _valid()
    p["follower_count"] = "abc"  # parse_row 留下的非法原串
    errs = _adapter().validate(p)
    assert any("粉丝数" in e for e in errs)


def test_validate_negative_quote():
    p = _valid()
    p["quote"] = Decimal("-5")
    errs = _adapter().validate(p)
    assert any("报价" in e for e in errs)


def test_validate_length_limit():
    p = _valid()
    p["xiaohongshu_id"] = "X" * 65
    errs = _adapter().validate(p)
    assert any("xiaohongshu_id" in e and "长度" in e for e in errs)


def test_validate_optional_none_ok():
    # follower/quote/tags 空 → 通过
    p = {"xiaohongshu_id": "x", "nickname": "n", "platform": "小红书"}
    assert _adapter().validate(p) == []


# ---------------------------------------------------------------------------
# 8a-6 N17：占位符当没给值（设计 §5.5）
# ---------------------------------------------------------------------------


def _parse(**cells: str) -> dict:
    row = {"小红书ID": "xhs001", "昵称": "小美", "平台": "小红书", **cells}
    return _adapter().parse_row(row, None)


def test_placeholder_numbers_are_none_and_valid():
    parsed = _parse(粉丝数="-", 报价="--")
    assert parsed["follower_count"] is None
    assert parsed["quote"] is None
    assert _adapter().validate(parsed) == []


def test_placeholder_text_is_none():
    parsed = _parse(微信="—", 手机号="——", 备注=" - ")
    assert parsed["wechat"] is None
    assert parsed["phone"] is None
    assert parsed["remark"] is None


def test_placeholder_tags():
    assert _parse(类目标签="-")["category_tags"] is None
    assert _parse(类目标签="美妆;-")["category_tags"] == ["美妆"]
    assert "quality_tags" not in _parse(质量标签="—，优质")
    assert _split_tags("美妆;--;护肤") == ["美妆", "护肤"]


def test_placeholder_required_fails():
    parsed = _parse(小红书ID="-")
    assert parsed["xiaohongshu_id"] is None
    assert "账号不能为空" in _adapter().validate(parsed)
    parsed = _parse(昵称="--")
    assert "昵称不能为空" in _adapter().validate(parsed)


def test_compare_fields_declared():
    adapter = _adapter()
    names = adapter.compare_field_names()
    assert "xiaohongshu_id" not in names
    assert names == {
        "nickname",
        "platform",
        "wechat",
        "phone",
        "follower_count",
        "blogger_type",
        "gender_target",
        "category_tags",
        "quality_tags",
        "quote",
        "cooperation_history",
        "remark",
        "web_id",
        "homepage_url",
        "douyin_creator_url",
    }
    # 8b：平台是判重键、质量标签只读，只为读旧冲突留在 specs，不参与比较
    assert {s.name for s in adapter.compare_specs()} == names - {"platform", "quality_tags"}
    sensitive = {s.name: s.sensitive for s in adapter.compare_specs() if s.sensitive}
    assert sensitive == {
        "wechat": ("blogger", "wechat"),
        "phone": ("blogger", "phone"),
        "quote": ("blogger", "quote"),
    }
