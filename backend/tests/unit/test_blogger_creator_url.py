import pytest
from pydantic import ValidationError

from app.modules.blogger.schemas import BloggerCreate, BloggerUpdate
from app.modules.importer.adapters.blogger import BloggerImportAdapter, effective_blogger_columns


def test_creator_url_normalizes_and_is_optional():
    assert BloggerCreate(xiaohongshu_id="a", nickname="A").douyin_creator_url is None
    assert BloggerUpdate(douyin_creator_url=" ").douyin_creator_url is None
    data = BloggerCreate(
        xiaohongshu_id="a",
        nickname="A",
        platform="抖音",
        douyin_creator_url=" https://creator.douyin.com/example ",
    )
    assert data.douyin_creator_url == "https://creator.douyin.com/example"


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "https://a.com/with space", "https://a.com/" + "x" * 1024]
)
def test_invalid_creator_url_rejected(url):
    with pytest.raises(ValidationError):
        BloggerUpdate(douyin_creator_url=url)


def test_non_douyin_create_rejects_creator_url():
    with pytest.raises(ValidationError, match="仅适用于抖音"):
        BloggerCreate(
            xiaohongshu_id="a", nickname="A", douyin_creator_url="https://creator.douyin.com/a"
        )


def test_template_and_manual_parser_include_optional_creator_url():
    columns = effective_blogger_columns(None)
    assert any(c["target_field"] == "douyin_creator_url" for c in columns)
    adapter = BloggerImportAdapter()
    parsed = adapter.parse_row(
        {
            "账号": "a",
            "博主昵称": "A",
            "平台": "抖音",
            "抖音后台主页": "https://creator.douyin.com/a",
        },
        None,
    )
    assert parsed["douyin_creator_url"] == "https://creator.douyin.com/a"


@pytest.mark.parametrize("schema", [BloggerCreate, BloggerUpdate])
@pytest.mark.parametrize("field", ["homepage_url", "douyin_creator_url"])
def test_blogger_profile_urls_do_not_use_image_space_encoding(schema, field):
    with pytest.raises(ValidationError):
        schema(
            xiaohongshu_id="a", nickname="A", platform="抖音", **{field: "https://a.com/with space"}
        )
