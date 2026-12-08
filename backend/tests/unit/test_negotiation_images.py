"""谈款及共用成员图片读取必须与商品资料采用相同优先级。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.attachment import attachment_service
from app.modules.negotiation.service import NegotiationService, _item_responses
from app.modules.promotion.service import PromotionService

EXT = "https://img.example.invalid/coat.jpg"


class FakeSigner:
    def generate_presigned_url(self, _op, **kw):
        return f"https://fake-r2.invalid/{kw['Params']['Key']}"


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    monkeypatch.setattr(attachment_service, "_client", FakeSigner())


def item_view(key=None, external=None):
    return SimpleNamespace(
        id=uuid4(),
        style_id=uuid4(),
        style_code="COAT",
        component_key="",
        style_name="香芋紫双排扣呢外套",
        style_short_name=None,
        sku_id=uuid4(),
        color="香芋紫",
        size="M",
        style_main_image_key=key,
        style_external_image_url=external,
    )


@pytest.mark.parametrize("kind", ["negotiation", "promotion"])
@pytest.mark.parametrize(
    "key,external,expected",
    [
        (None, EXT, EXT),
        ("uploaded/coat.jpg", None, "https://fake-r2.invalid/uploaded/coat.jpg"),
        ("uploaded/coat.jpg", EXT, "https://fake-r2.invalid/uploaded/coat.jpg"),
        (None, None, None),
    ],
)
def test_item_image_matches_product(kind, key, external, expected):
    views = [item_view(key, external)]
    response = (
        _item_responses(views)
        if kind == "negotiation"
        else PromotionService(AsyncMock())._item_responses(views)
    )
    assert response[0].style_main_image_url == expected
    assert response[0].style_id == views[0].style_id


@pytest.mark.parametrize("kind", ["negotiation", "promotion"])
def test_sign_failure_uses_external(kind, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("signing unavailable")

    monkeypatch.setattr(attachment_service, "get_signed_url", fail)
    views = [item_view("uploaded/coat.jpg", EXT)]
    response = (
        _item_responses(views)
        if kind == "negotiation"
        else PromotionService(AsyncMock())._item_responses(views)
    )
    assert response[0].style_main_image_url == EXT


@pytest.mark.asyncio
async def test_goods_members_keep_order_and_use_external_images():
    service = NegotiationService(AsyncMock())
    first, second = uuid4(), uuid4()
    service._repo.style_exists = AsyncMock(return_value=True)
    service._resolve_goods = AsyncMock(return_value=None)
    service._items_repo.members_of = AsyncMock(return_value=[first, second])
    service._items_repo.style_names = AsyncMock(
        return_value={
            first: ("外套", None, None, EXT),
            second: ("裙子", None, None, None),
        }
    )
    result = await service.goods_members(style_id=first, goods_main_id=None)
    assert [(x.style_id, x.style_main_image_url) for x in result.members] == [
        (first, EXT),
        (second, None),
    ]
    promotion_members = PromotionService(AsyncMock())._goods_member_responses(
        SimpleNamespace(style_short_name_snapshot="历史快照"),
        [first, second],
        service._items_repo.style_names.return_value,
    )
    assert [(x.style_id, x.style_main_image_url) for x in promotion_members] == [
        (first, EXT),
        (second, None),
    ]
