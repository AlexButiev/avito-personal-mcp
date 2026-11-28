"""Read-only discovery of one Avito listing from the rendered listing page."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Page

from avito_personal_mcp.listings import discover_own_listings
from avito_personal_mcp.navigation import (
    canonical_same_origin_url,
    has_authenticated_marker,
)

LISTING_ID_RE = re.compile(r"(?:^|_)(\d{4,})(?:$|[/?#])")

# Size keys observed in Avito's rendered gallery data, largest first.
IMAGE_SIZE_PREFERENCE = ("1280x960", "640x480", "150x110", "75x55")
MAX_IMAGE_URLS = 30


class ListingDetailError(RuntimeError):
    """Raised when a listing detail page cannot be resolved or parsed safely."""


def extract_listing_id(value: int | str) -> int:
    """Extract a numeric Avito listing id from an integer, numeric string, or URL."""

    if isinstance(value, int):
        if value <= 0:
            raise ListingDetailError("Listing id must be positive")
        return value

    if not isinstance(value, str):
        raise ListingDetailError("Listing reference must be an id or Avito URL")

    text = value.strip()
    if text.isdigit():
        return int(text)

    match = LISTING_ID_RE.search(urlparse(text).path)
    if not match:
        raise ListingDetailError("Could not extract listing id from the supplied reference")
    return int(match.group(1))


async def resolve_listing_url(page: Page, origin: str, reference: int | str) -> tuple[int, str]:
    """Resolve a canonical own-listing URL without guessing Avito endpoint paths."""

    listing_id = extract_listing_id(reference)

    if isinstance(reference, str):
        text = reference.strip()
        if "://" in text:
            try:
                return listing_id, canonical_same_origin_url(text, origin)
            except ValueError as exc:
                raise ListingDetailError(str(exc)) from exc

    listings = await discover_own_listings(page, origin)
    for listing in listings:
        if listing.get("id") == listing_id and isinstance(listing.get("url"), str):
            try:
                safe_url = canonical_same_origin_url(listing["url"], origin)
            except ValueError as exc:
                raise ListingDetailError(
                    "Resolved listing URL is outside the Avito origin"
                ) from exc
            return listing_id, safe_url

    raise ListingDetailError(
        "Listing id was not found among the authenticated user's listings. "
        "Pass an exact Avito URL for another public listing; URLs are never guessed from IDs."
    )


def is_avito_image_url(value: object) -> bool:
    """Accept only HTTPS image URLs served from Avito's static image hosts."""

    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "avito.st" or host.endswith(".avito.st"))


def normalize_image_urls(raw_images: object) -> list[str]:
    """Pick the largest observed size for each gallery image, keeping only Avito hosts.

    Items are either ``{"1280x960": url, "640x480": url, ...}`` mappings from the
    page's gallery data or plain URL strings from rendered gallery ``<img>`` tags.
    """

    if not isinstance(raw_images, list):
        return []

    urls: list[str] = []
    for item in raw_images:
        candidate: object = None
        if isinstance(item, dict):
            for size in IMAGE_SIZE_PREFERENCE:
                if is_avito_image_url(item.get(size)):
                    candidate = item[size]
                    break
        elif isinstance(item, str):
            candidate = item
        if is_avito_image_url(candidate) and candidate not in urls:
            urls.append(candidate)  # type: ignore[arg-type]
        if len(urls) >= MAX_IMAGE_URLS:
            break
    return urls


def normalize_detail(raw: dict[str, Any], listing_id: int, url: str) -> dict[str, Any]:
    """Normalize safe listing metadata collected from stable DOM markers."""

    def clean(name: str) -> str | None:
        value = raw.get(name)
        if not isinstance(value, str):
            return None
        value = " ".join(value.split())
        return value or None

    params = raw.get("params")
    if not isinstance(params, list):
        params = []

    normalized_params: list[str] = []
    for item in params:
        if not isinstance(item, str):
            continue
        value = " ".join(item.split())
        if not value or value.endswith(":"):
            continue
        if value not in normalized_params:
            normalized_params.append(value)

    state = "inactive" if raw.get("expired") or raw.get("can_activate") else "active_or_unknown"

    return {
        "id": listing_id,
        "url": url,
        "title": clean("title"),
        "price": clean("price"),
        "description": clean("description"),
        "params": normalized_params,
        "seller_name": clean("seller_name"),
        "state": state,
        "reserved": raw.get("reserved") is True,
        "delivery_available": raw.get("delivery_button") is True,
        "image_urls": normalize_image_urls(raw.get("images")),
    }


async def discover_listing_detail(
    page: Page,
    origin: str,
    reference: int | str,
) -> dict[str, Any]:
    """Read one listing page using only observed stable ``data-marker`` attributes."""

    listing_id, url = await resolve_listing_url(page, origin, reference)
    if page.url.split("?", 1)[0] != url:
        response = await page.goto(url, wait_until="domcontentloaded")
        if response is not None and response.status >= 400:
            raise ListingDetailError(f"Listing page returned HTTP {response.status}")

    await page.wait_for_timeout(750)

    if not await has_authenticated_marker(page):
        raise ListingDetailError(
            "Avito authentication is unavailable or the browser session has expired"
        )

    raw = await page.evaluate(
        """
        () => {
            const text = (selector) => {
                const el = document.querySelector(selector);
                return el ? (el.textContent || '').trim() || null : null;
            };

            const paramsRoot = document.querySelector('[data-marker="item-view/item-params"]');
            const params = paramsRoot
                ? [...paramsRoot.querySelectorAll('li, p, span, div')]
                    .map(el => (el.textContent || '').trim())
                    .filter(Boolean)
                    .filter((value, index, array) => array.indexOf(value) === index)
                    .filter(value => value.length <= 300)
                : [];

            const titleMarker = [
                '[data-marker="item-view/title-info"]',
                '[data-marker="item-view-seller/title-info"]'
            ].join(', ');

            const hasText = (selector, re) => {
                const root = document.querySelector(selector);
                if (!root) return false;
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
                for (let node; (node = walker.nextNode());) {
                    if (re.test((node.textContent || '').trim())) return true;
                }
                return false;
            };

            // Observed: a reserved listing shows "Товар зарезервирован" in the
            // safe-deal card and "Забронировано" in the contacts block.
            const reserved =
                hasText('[data-marker="safedeal-item-card"]', /^Товар зарезервирован$/i)
                || hasText('[data-marker="item-view/item-view-contacts"]', /^Забронировано$/i);

            // Gallery: the page's own gallery data lists every photo with all
            // sizes; rendered <img> tags are lazy, so they are only a fallback.
            const images = [];
            const loader = window.__staticRouterHydrationData?.loaderData;
            if (loader && typeof loader === 'object') {
                for (const value of Object.values(loader)) {
                    const list = value?.buyerItem?.item?.imageUrls;
                    if (Array.isArray(list)) {
                        for (const entry of list) {
                            if (entry && typeof entry === 'object') {
                                images.push(Object.fromEntries(
                                    Object.entries(entry).filter(([, v]) => typeof v === 'string')
                                ));
                            }
                        }
                        break;
                    }
                }
            }
            if (!images.length) {
                const gallery = document.querySelector('[data-marker="item-view/main-gallery"]');
                for (const img of gallery ? gallery.querySelectorAll('img') : []) {
                    const src = img.currentSrc || img.src;
                    if (src && img.naturalWidth >= 400) images.push(src);
                }
            }

            return {
                title: text('[data-marker="item-view/title-info"]')
                    || text('[data-marker="item-view-seller/title-info"]'),
                price: text('[data-marker="item-view/item-price"]')
                    || text('[data-marker="item-view-seller/item-price"]'),
                description: text('[data-marker="item-view/item-description"]'),
                params,
                seller_name: text('[data-marker="seller-info/name"]'),
                expired: Boolean(
                    document.querySelector('[data-marker="expired-item-note"]')
                ),
                can_activate: Boolean(
                    document.querySelector('[data-marker="activate-item-button"]')
                ),
                has_title_marker: Boolean(document.querySelector(titleMarker)),
                reserved,
                delivery_button: Boolean(
                    document.querySelector('[data-marker="delivery-item-button-main"]')
                ),
                images,
            };
        }
        """
    )

    if not isinstance(raw, dict):
        raise ListingDetailError("Avito listing page returned an unexpected DOM result")
    if not raw.get("has_title_marker"):
        raise ListingDetailError(
            "Avito listing page structure did not match the observed listing DOM"
        )

    return normalize_detail(raw, listing_id, url)


MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_FETCH_PAUSE_MS = 400


def image_format_from_content_type(content_type: str | None) -> str | None:
    """Map an image Content-Type to the short format name, or None if not an image."""

    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    if not mime.startswith("image/"):
        return None
    fmt = mime.removeprefix("image/")
    return fmt if fmt in {"jpeg", "png", "webp", "gif"} else None


async def fetch_listing_images(
    page: Page,
    image_urls: list[str],
    max_images: int,
) -> list[tuple[str, bytes, str]]:
    """Download listing photos through the user's browser (same network path and proxy).

    Uses a short-lived separate tab so the user's Avito tab is not navigated away.
    Returns ``(url, bytes, format)`` for each image that loaded successfully.
    """

    images: list[tuple[str, bytes, str]] = []
    targets = [u for u in image_urls if is_avito_image_url(u)][:max_images]
    if not targets:
        return images

    image_page = await page.context.new_page()
    try:
        for index, image_url in enumerate(targets):
            if index:
                await image_page.wait_for_timeout(IMAGE_FETCH_PAUSE_MS)
            response = await image_page.goto(image_url, wait_until="load")
            if response is None or not response.ok:
                continue
            fmt = image_format_from_content_type(response.headers.get("content-type"))
            if fmt is None:
                continue
            body = await response.body()
            if not body or len(body) > MAX_IMAGE_BYTES:
                continue
            images.append((image_url, body, fmt))
    finally:
        await image_page.close()
    return images
