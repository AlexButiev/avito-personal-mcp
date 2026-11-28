"""Guarded add/remove of one listing in the authenticated user's Avito favorites.

Two-step like message sending: a first call only issues a short-lived, one-time
confirmation token bound to the listing id and the requested state; a second call
with that token performs at most one click on the listing page's favorite button.
The button's observed ``data-is-favorite`` attribute is checked before the click
(so an already-correct state is never toggled away) and verified after it.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from avito_personal_mcp.listing_detail import (
    ListingDetailError,
    extract_listing_id,
    resolve_listing_url,
)
from avito_personal_mcp.navigation import has_authenticated_marker

FAVORITE_BUTTON_SELECTOR = '[data-marker="item-view/favorite-button"]'
FAVORITE_STATE_ATTRIBUTE = "data-is-favorite"
CONFIRMATION_TTL_SECONDS = 120
VERIFY_ATTEMPTS = 15
VERIFY_INTERVAL_MS = 300
LOAD_TIMEOUT_MS = 10_000
HYDRATION_SETTLE_MS = 1_500


class FavoriteToggleError(RuntimeError):
    """Raised when a favorite change cannot proceed safely."""


@dataclass(frozen=True, slots=True)
class PendingFavorite:
    listing_id: int
    favorite: bool
    expires_at: float


_PENDING: dict[str, PendingFavorite] = {}


def validate_favorite_request(reference: int | str, favorite: object) -> tuple[int, bool]:
    """Return ``(listing_id, favorite)`` or raise for malformed input."""

    if not isinstance(favorite, bool):
        raise FavoriteToggleError("favorite must be true or false")
    if isinstance(reference, bool):
        raise FavoriteToggleError("Listing reference must be an id or Avito URL")
    try:
        listing_id = extract_listing_id(reference)
    except ListingDetailError as exc:
        raise FavoriteToggleError(str(exc)) from exc
    return listing_id, favorite


def _purge_expired(now: float | None = None) -> None:
    current = time.monotonic() if now is None else now
    for token in [t for t, p in _PENDING.items() if p.expires_at <= current]:
        _PENDING.pop(token, None)


def create_favorite_confirmation(listing_id: int, favorite: bool) -> tuple[str, int]:
    """Create a process-memory-only token for one favorite change."""

    _purge_expired()
    token = secrets.token_urlsafe(24)
    _PENDING[token] = PendingFavorite(
        listing_id=listing_id,
        favorite=favorite,
        expires_at=time.monotonic() + CONFIRMATION_TTL_SECONDS,
    )
    return token, CONFIRMATION_TTL_SECONDS


def consume_favorite_confirmation(token: str, listing_id: int, favorite: bool) -> None:
    """Validate and consume a token before any click."""

    _purge_expired()
    pending = _PENDING.pop(token, None) if isinstance(token, str) else None
    if pending is None:
        raise FavoriteToggleError("Confirmation token is invalid, expired, or already used.")
    if pending.listing_id != listing_id:
        raise FavoriteToggleError("Confirmation does not match the requested listing.")
    if pending.favorite != favorite:
        raise FavoriteToggleError("Confirmation does not match the requested favorite state.")


def parse_favorite_state(value: object) -> bool:
    """Map the observed ``data-is-favorite`` attribute to a bool, failing closed."""

    if value == "true":
        return True
    if value == "false":
        return False
    raise FavoriteToggleError("Favorite button state did not match the observed markup")


async def set_listing_favorite(
    page: Page,
    origin: str,
    reference: int | str,
    favorite: bool,
) -> dict[str, Any]:
    """Make the listing's favorite state equal ``favorite`` with at most one click."""

    try:
        listing_id, url = await resolve_listing_url(page, origin, reference)
    except ListingDetailError as exc:
        raise FavoriteToggleError(str(exc)) from exc

    if page.url.split("?", 1)[0] != url:
        response = await page.goto(url, wait_until="domcontentloaded")
        if response is not None and response.status >= 400:
            raise FavoriteToggleError(f"Listing page returned HTTP {response.status}")
    await page.wait_for_timeout(750)

    if not await has_authenticated_marker(page):
        raise FavoriteToggleError(
            "Avito authentication is unavailable or the browser session has expired"
        )

    button = page.locator(f"{FAVORITE_BUTTON_SELECTOR}:visible").first
    if not await button.count():
        raise FavoriteToggleError("Favorite button was not found on the listing page")

    before = parse_favorite_state(await button.get_attribute(FAVORITE_STATE_ATTRIBUTE))
    result: dict[str, Any] = {"listing_id": listing_id, "url": url, "favorite": favorite}
    if before == favorite:
        return {**result, "status": "unchanged", "changed": False}

    # Observed: the button renders before its client-side handler attaches, and an
    # early click is silently ignored. Wait for the full load plus a settling
    # interval (as the search form does) before the single click.
    try:
        await page.wait_for_load_state("load", timeout=LOAD_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass
    await page.wait_for_timeout(HYDRATION_SETTLE_MS)
    before = parse_favorite_state(await button.get_attribute(FAVORITE_STATE_ATTRIBUTE))
    if before == favorite:
        return {**result, "status": "unchanged", "changed": False}

    await button.click()

    after: bool | None = None
    for _ in range(VERIFY_ATTEMPTS):
        await page.wait_for_timeout(VERIFY_INTERVAL_MS)
        try:
            after = parse_favorite_state(await button.get_attribute(FAVORITE_STATE_ATTRIBUTE))
        except FavoriteToggleError:
            after = None
        if after == favorite:
            return {**result, "status": "ok", "changed": True}

    # One click was made; do not click again (a second click could undo it).
    return {
        **result,
        "status": "change_unverified",
        "changed": None,
        "message": "The favorite button was clicked once but its new state was not observed. "
        "Check avito_favorites before retrying.",
    }
