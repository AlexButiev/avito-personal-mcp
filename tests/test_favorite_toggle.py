import pytest

import avito_personal_mcp.favorite_toggle as ft
from avito_personal_mcp.favorite_toggle import (
    FavoriteToggleError,
    consume_favorite_confirmation,
    create_favorite_confirmation,
    parse_favorite_state,
    set_listing_favorite,
    validate_favorite_request,
)

ORIGIN = "https://www.avito.ru"
URL = "https://www.avito.ru/moskva/tovary_dlya_kompyutera/disk_8486493620"


@pytest.fixture(autouse=True)
def _clear_pending():
    ft._PENDING.clear()
    yield
    ft._PENDING.clear()


def test_validate_favorite_request_accepts_url_and_bool():
    assert validate_favorite_request(URL, True) == (8486493620, True)
    assert validate_favorite_request(8486493620, False) == (8486493620, False)


@pytest.mark.parametrize("favorite", ["true", 1, None])
def test_validate_favorite_request_rejects_non_bool_state(favorite):
    with pytest.raises(FavoriteToggleError, match="true or false"):
        validate_favorite_request(URL, favorite)


def test_validate_favorite_request_rejects_bad_reference():
    with pytest.raises(FavoriteToggleError):
        validate_favorite_request("https://www.avito.ru/profile", True)
    with pytest.raises(FavoriteToggleError):
        validate_favorite_request(True, True)


def test_confirmation_is_one_time_and_bound_to_listing_and_state():
    token, ttl = create_favorite_confirmation(1, True)
    assert ttl == 120

    with pytest.raises(FavoriteToggleError, match="listing"):
        consume_favorite_confirmation(token, 2, True)
    # A mismatched attempt consumes the token, like message confirmations.
    with pytest.raises(FavoriteToggleError, match="invalid, expired"):
        consume_favorite_confirmation(token, 1, True)

    token, _ = create_favorite_confirmation(1, True)
    with pytest.raises(FavoriteToggleError, match="state"):
        consume_favorite_confirmation(token, 1, False)

    token, _ = create_favorite_confirmation(1, True)
    consume_favorite_confirmation(token, 1, True)
    with pytest.raises(FavoriteToggleError, match="already used"):
        consume_favorite_confirmation(token, 1, True)


def test_confirmation_expires(monkeypatch):
    token, _ = create_favorite_confirmation(1, True)
    later = ft.time.monotonic() + 121
    monkeypatch.setattr(ft.time, "monotonic", lambda: later)
    with pytest.raises(FavoriteToggleError, match="expired"):
        consume_favorite_confirmation(token, 1, True)


@pytest.mark.parametrize(("value", "expected"), [("true", True), ("false", False)])
def test_parse_favorite_state(value, expected):
    assert parse_favorite_state(value) is expected


@pytest.mark.parametrize("value", [None, "", "1", "TRUE"])
def test_parse_favorite_state_fails_closed(value):
    with pytest.raises(FavoriteToggleError):
        parse_favorite_state(value)


class _FakeButton:
    def __init__(self, state, flips_to=None, present=True):
        self.state = state
        self.flips_to = flips_to
        self.present = present
        self.clicks = 0

    @property
    def first(self):
        return self

    async def count(self):
        return 1 if self.present else 0

    async def get_attribute(self, name):
        assert name == "data-is-favorite"
        return self.state

    async def click(self):
        self.clicks += 1
        if self.flips_to is not None:
            self.state = self.flips_to


class _FakePage:
    def __init__(self, button, authenticated=True):
        self.button = button
        self.url = URL
        self.selectors = []
        self.authenticated = authenticated

    async def goto(self, url, wait_until=None):
        self.url = url
        return None

    async def wait_for_timeout(self, ms):
        return None

    async def wait_for_load_state(self, state, timeout=None):
        self.load_waits = getattr(self, "load_waits", 0) + 1
        if getattr(self, "load_times_out", False):
            raise ft.PlaywrightTimeoutError("slow")

    def locator(self, selector):
        self.selectors.append(selector)
        return self.button


@pytest.fixture
def _authenticated(monkeypatch):
    async def fake_auth(page):
        return page.authenticated

    monkeypatch.setattr(ft, "has_authenticated_marker", fake_auth)


async def test_set_favorite_clicks_once_and_verifies(_authenticated):
    button = _FakeButton("false", flips_to="true")
    page = _FakePage(button)

    result = await set_listing_favorite(page, ORIGIN, URL, True)

    assert result["status"] == "ok"
    assert result["changed"] is True
    assert button.clicks == 1
    assert page.selectors == ['[data-marker="item-view/favorite-button"]:visible']


async def test_set_favorite_waits_for_load_before_click_even_if_load_times_out(_authenticated):
    button = _FakeButton("false", flips_to="true")
    page = _FakePage(button)
    page.load_times_out = True

    result = await set_listing_favorite(page, ORIGIN, URL, True)

    assert page.load_waits == 1
    assert result["status"] == "ok"
    assert button.clicks == 1


async def test_set_favorite_never_clicks_when_already_in_requested_state(_authenticated):
    button = _FakeButton("true")
    result = await set_listing_favorite(_FakePage(button), ORIGIN, URL, True)
    assert result["status"] == "unchanged"
    assert button.clicks == 0


async def test_set_favorite_remove(_authenticated):
    button = _FakeButton("true", flips_to="false")
    result = await set_listing_favorite(_FakePage(button), ORIGIN, URL, False)
    assert result["status"] == "ok"
    assert button.clicks == 1


async def test_set_favorite_reports_unverified_without_second_click(_authenticated):
    button = _FakeButton("false", flips_to=None)
    result = await set_listing_favorite(_FakePage(button), ORIGIN, URL, True)
    assert result["status"] == "change_unverified"
    assert button.clicks == 1


async def test_set_favorite_fails_closed_on_unknown_state(_authenticated):
    button = _FakeButton(None)
    with pytest.raises(FavoriteToggleError, match="observed markup"):
        await set_listing_favorite(_FakePage(button), ORIGIN, URL, True)
    assert button.clicks == 0


async def test_set_favorite_requires_button_and_auth(_authenticated):
    with pytest.raises(FavoriteToggleError, match="not found"):
        missing = _FakePage(_FakeButton("false", present=False))
        await set_listing_favorite(missing, ORIGIN, URL, True)

    button = _FakeButton("false", flips_to="true")
    with pytest.raises(FavoriteToggleError, match="authentication"):
        await set_listing_favorite(_FakePage(button, authenticated=False), ORIGIN, URL, True)
    assert button.clicks == 0


async def test_set_favorite_rejects_off_origin_url(_authenticated):
    button = _FakeButton("false", flips_to="true")
    with pytest.raises(FavoriteToggleError):
        await set_listing_favorite(
            _FakePage(button), ORIGIN, "https://evil.example/x_8486493620", True
        )
    assert button.clicks == 0
