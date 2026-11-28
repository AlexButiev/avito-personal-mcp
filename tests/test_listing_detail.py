import pytest

from avito_personal_mcp.listing_detail import (
    ListingDetailError,
    extract_listing_id,
    fetch_listing_images,
    image_format_from_content_type,
    normalize_detail,
    normalize_image_urls,
    resolve_listing_url,
)


def test_extract_listing_id_from_integer():
    assert extract_listing_id(7873932069) == 7873932069


def test_extract_listing_id_from_numeric_string():
    assert extract_listing_id("7873932069") == 7873932069


def test_extract_listing_id_from_url():
    url = "https://www.avito.ru/city/category/example_7873932069"
    assert extract_listing_id(url) == 7873932069


def test_extract_listing_id_rejects_invalid_reference():
    with pytest.raises(ListingDetailError, match="Could not extract"):
        extract_listing_id("https://www.avito.ru/profile")


def test_normalize_detail():
    raw = {
        "title": "  Example listing  ",
        "price": "1 200 ₽",
        "description": "  Example   description ",
        "params": ["Condition: used", "  Brand: Example  "],
        "seller_name": " Seller ",
        "expired": True,
        "can_activate": True,
    }

    assert normalize_detail(raw, 1234567890, "https://www.avito.ru/x_1234567890") == {
        "id": 1234567890,
        "url": "https://www.avito.ru/x_1234567890",
        "title": "Example listing",
        "price": "1 200 ₽",
        "description": "Example description",
        "params": ["Condition: used", "Brand: Example"],
        "seller_name": "Seller",
        "state": "inactive",
        "reserved": False,
        "delivery_available": False,
        "image_urls": [],
    }


def test_normalize_detail_reports_reserve_delivery_and_images():
    raw = {
        "title": "Disk",
        "reserved": True,
        "delivery_button": True,
        "images": [
            {
                "1280x960": "https://10.img.avito.st/image/1/big-a",
                "640x480": "https://10.img.avito.st/image/1/mid-a",
            },
            {"640x480": "https://20.img.avito.st/image/1/mid-b"},
            "https://30.img.avito.st/image/1/dom-c",
        ],
    }

    detail = normalize_detail(raw, 1, "https://www.avito.ru/x_1")

    assert detail["reserved"] is True
    assert detail["delivery_available"] is True
    assert detail["image_urls"] == [
        "https://10.img.avito.st/image/1/big-a",
        "https://20.img.avito.st/image/1/mid-b",
        "https://30.img.avito.st/image/1/dom-c",
    ]


def test_normalize_detail_treats_truthy_non_bool_flags_as_false():
    detail = normalize_detail(
        {"reserved": "yes", "delivery_button": 1}, 1, "https://www.avito.ru/x_1"
    )
    assert detail["reserved"] is False
    assert detail["delivery_available"] is False


@pytest.mark.parametrize(
    "url",
    [
        "http://10.img.avito.st/image/1/a",  # not https
        "https://evil.example/image.jpg",
        "https://avito.st.evil.example/a.jpg",
        "https://img.avito.ru/a.jpg",
        "javascript:alert(1)",
        "",
    ],
)
def test_normalize_image_urls_rejects_non_avito_hosts(url):
    assert normalize_image_urls([url, {"1280x960": url}]) == []


def test_normalize_image_urls_deduplicates_and_caps():
    urls = [f"https://10.img.avito.st/image/1/{i}" for i in range(40)]
    result = normalize_image_urls(urls + urls)
    assert result == urls[:30]


def test_normalize_image_urls_ignores_non_list():
    assert normalize_image_urls(None) == []
    assert normalize_image_urls({"1280x960": "https://10.img.avito.st/a"}) == []


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("image/jpeg", "jpeg"),
        ("image/webp; charset=binary", "webp"),
        ("IMAGE/PNG", "png"),
        ("image/svg+xml", None),
        ("text/html", None),
        (None, None),
    ],
)
def test_image_format_from_content_type(content_type, expected):
    assert image_format_from_content_type(content_type) == expected


class _FakeResponse:
    def __init__(self, ok=True, content_type="image/jpeg", body=b"\xff\xd8jpeg"):
        self.ok = ok
        self.headers = {"content-type": content_type}
        self._body = body

    async def body(self):
        return self._body


class _FakeImagePage:
    def __init__(self, responses):
        self.responses = responses
        self.visited = []
        self.closed = False

    async def goto(self, url, wait_until=None):
        self.visited.append(url)
        return self.responses.get(url)

    async def wait_for_timeout(self, ms):
        return None

    async def close(self):
        self.closed = True


class _FakeContext:
    def __init__(self, image_page):
        self.image_page = image_page

    async def new_page(self):
        return self.image_page


class _FakeUserPage:
    def __init__(self, image_page):
        self.context = _FakeContext(image_page)


async def test_fetch_listing_images_uses_separate_tab_and_skips_bad_responses():
    good = "https://10.img.avito.st/image/1/good"
    html = "https://10.img.avito.st/image/1/html"
    missing = "https://10.img.avito.st/image/1/missing"
    extra = "https://10.img.avito.st/image/1/extra"
    image_page = _FakeImagePage(
        {
            good: _FakeResponse(),
            html: _FakeResponse(content_type="text/html"),
            missing: _FakeResponse(ok=False),
            extra: _FakeResponse(),
        }
    )

    result = await fetch_listing_images(
        _FakeUserPage(image_page),
        ["https://evil.example/x.jpg", good, html, missing, extra],
        max_images=3,
    )

    assert result == [(good, b"\xff\xd8jpeg", "jpeg")]
    assert image_page.visited == [good, html, missing]  # off-host URL never requested
    assert image_page.closed is True


async def test_fetch_listing_images_without_targets_opens_no_tab():
    image_page = _FakeImagePage({})
    assert await fetch_listing_images(_FakeUserPage(image_page), [], 5) == []
    assert image_page.visited == []
    assert image_page.closed is False


async def test_resolve_listing_url_uses_exact_public_url_without_own_listing_lookup(
    monkeypatch: pytest.MonkeyPatch,
):
    async def unexpected_lookup(*_args, **_kwargs):
        raise AssertionError("An explicit listing URL must not inspect own listings")

    monkeypatch.setattr(
        "avito_personal_mcp.listing_detail.discover_own_listings", unexpected_lookup
    )

    assert await resolve_listing_url(
        None,  # type: ignore[arg-type]
        "https://www.avito.ru",
        "https://www.avito.ru/city/category/exact_listing_1234567890?context=search",
    ) == (1234567890, "https://www.avito.ru/city/category/exact_listing_1234567890")


async def test_resolve_listing_url_resolves_bare_id_only_from_own_listings(
    monkeypatch: pytest.MonkeyPatch,
):
    async def own_listings(*_args, **_kwargs):
        return [{"id": 1234567890, "url": "https://www.avito.ru/own_1234567890"}]

    monkeypatch.setattr("avito_personal_mcp.listing_detail.discover_own_listings", own_listings)

    assert await resolve_listing_url(None, "https://www.avito.ru", 1234567890) == (
        1234567890,
        "https://www.avito.ru/own_1234567890",
    )


async def test_resolve_listing_url_rejects_unknown_bare_id_without_guessing_url(
    monkeypatch: pytest.MonkeyPatch,
):
    async def no_own_listings(*_args, **_kwargs):
        return []

    monkeypatch.setattr(
        "avito_personal_mcp.listing_detail.discover_own_listings", no_own_listings
    )

    with pytest.raises(ListingDetailError, match="URLs are never guessed from IDs"):
        await resolve_listing_url(None, "https://www.avito.ru", "1234567890")
