"""MCP server entry point."""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.server.mcpserver import Image

from avito_personal_mcp import __version__
from avito_personal_mcp.browser import connect_to_chrome, find_avito_page, list_open_pages
from avito_personal_mcp.chat_messages import (
    ChatMessagesDiscoveryError,
    discover_chat_messages,
)
from avito_personal_mcp.chats import ChatsDiscoveryError, discover_chats
from avito_personal_mcp.config import Settings
from avito_personal_mcp.favorite_toggle import (
    FavoriteToggleError,
    consume_favorite_confirmation,
    create_favorite_confirmation,
    set_listing_favorite,
    validate_favorite_request,
)
from avito_personal_mcp.favorites import FavoritesDiscoveryError, discover_favorites
from avito_personal_mcp.listing_detail import (
    ListingDetailError,
    discover_listing_detail,
    fetch_listing_images,
)
from avito_personal_mcp.listings import ListingsDiscoveryError, discover_own_listings
from avito_personal_mcp.profile import ProfileDiscoveryError, discover_current_profile
from avito_personal_mcp.search import (
    SearchDiscoveryError,
    search_avito,
    search_avito_by_url,
)
from avito_personal_mcp.send_message import (
    SendMessageError,
    consume_confirmation,
    create_confirmation,
    sanitized_preview,
    send_confirmed_message,
    validate_chat_id,
    validate_message_text,
)

mcp = MCPServer("Avito Personal MCP")


@mcp.tool()
async def avito_selfcheck() -> dict[str, object]:
    """Check whether the MCP server can reach the user-controlled Chrome session.

    This diagnostic is intentionally non-invasive. It only reports aggregate
    tab counts and whether an Avito tab is currently visible; page URLs and
    titles are not returned to the MCP client.
    """

    settings = Settings.from_env()
    try:
        pages = await list_open_pages(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "version": __version__,
            "cdp_url": settings.cdp_url,
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    avito_pages = [page for page in pages if "avito.ru" in page["url"]]
    return {
        "status": "ok" if avito_pages else "chrome_connected_no_avito_tab",
        "version": __version__,
        "cdp_url": settings.cdp_url,
        "open_pages": len(pages),
        "avito_pages": len(avito_pages),
    }


@mcp.tool()
async def avito_me() -> dict[str, object]:
    """Return non-secret identity metadata for the authenticated Avito profile."""

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            profile = await discover_current_profile(page)
        except ProfileDiscoveryError as exc:
            return {
                "status": "profile_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "profile": profile,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_my_listings() -> dict[str, object]:
    """Return a read-only list of the authenticated user's own Avito listings."""

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            listings = await discover_own_listings(page, settings.avito_origin)
        except ListingsDiscoveryError as exc:
            return {
                "status": "listings_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "count": len(listings),
            "listings": listings,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_get_listing(reference: int | str) -> dict[str, object]:
    """Return details for an own listing by ID, or any listing by exact Avito URL.

    A bare numeric ID is resolved only from the authenticated user's rendered
    listings. The tool never manufactures a public Avito URL from an ID.
    """

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            listing = await discover_listing_detail(page, settings.avito_origin, reference)
        except (ListingDetailError, ListingsDiscoveryError) as exc:
            return {
                "status": "listing_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "listing": listing,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_search_url(url: str, limit: int = 20) -> dict[str, object]:
    """Search Avito read-only by an exact search URL copied from the browser.

    Use this when region, category or filters are already encoded in an Avito
    results URL. The URL must be a public same-origin catalog page; it is opened
    as given and never constructed or modified. Returns up to ``limit`` (1-50)
    cards from the first results page.
    """

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            found = await search_avito_by_url(page, settings.avito_origin, url, limit)
        except SearchDiscoveryError as exc:
            return {"status": "search_unavailable", "message": str(exc)}

        return {
            "status": "ok",
            "page_title": found["page_title"],
            "total_text": found["total_text"],
            "count": len(found["results"]),
            "results": found["results"],
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_set_favorite(
    reference: int | str,
    favorite: bool = True,
    confirmation_token: str | None = None,
) -> dict[str, object]:
    """Prepare or explicitly confirm adding/removing one listing in Avito favorites.

    ``reference`` is an exact Avito listing URL (or an own-listing id). The first
    call must omit ``confirmation_token`` and changes nothing. A second call with
    the same reference, the same ``favorite`` value and the one-time token clicks
    the listing's favorite button at most once, only if its state differs.
    """

    try:
        listing_id, favorite = validate_favorite_request(reference, favorite)
    except FavoriteToggleError as exc:
        return {"status": "invalid_request", "message": str(exc)}

    if confirmation_token is None:
        token, ttl = create_favorite_confirmation(listing_id, favorite)
        action = "add to" if favorite else "remove from"
        return {
            "status": "confirmation_required",
            "listing_id": listing_id,
            "favorite": favorite,
            "confirmation_token": token,
            "expires_in_seconds": ttl,
            "message": (
                f"Nothing was changed. Call avito_set_favorite again with the same reference "
                f"and favorite value plus this confirmation_token to {action} favorites."
            ),
        }

    try:
        consume_favorite_confirmation(confirmation_token, listing_id, favorite)
    except FavoriteToggleError as exc:
        return {"status": "confirmation_invalid", "message": str(exc)}

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            return await set_listing_favorite(page, settings.avito_origin, reference, favorite)
        except (FavoriteToggleError, ListingsDiscoveryError) as exc:
            return {"status": "favorite_failed", "message": str(exc)}
    finally:
        await session.close()


MAX_LISTING_IMAGES = 10


@mcp.tool()
async def avito_listing_images(
    reference: int | str,
    max_images: int = 5,
) -> list[Image | dict[str, object]]:
    """Return a listing's photos as images (e.g. to read SMART screenshots), read-only.

    Accepts the same reference as ``avito_get_listing``. Photos are downloaded
    through the user's browser from Avito image hosts only, at the largest
    observed size, up to ``max_images`` (1-10). The first item is a JSON summary.
    """

    if isinstance(max_images, bool) or not isinstance(max_images, int):
        return [{"status": "invalid_arguments", "message": "max_images must be an integer"}]
    if not 1 <= max_images <= MAX_LISTING_IMAGES:
        return [
            {
                "status": "invalid_arguments",
                "message": f"max_images must be between 1 and {MAX_LISTING_IMAGES}",
            }
        ]

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return [
            {
                "status": "chrome_unreachable",
                "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
            }
        ]

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return [
                {
                    "status": "no_avito_tab",
                    "message": "No open Avito tab was found in the attached Chrome session.",
                }
            ]

        try:
            listing = await discover_listing_detail(page, settings.avito_origin, reference)
        except (ListingDetailError, ListingsDiscoveryError) as exc:
            return [{"status": "listing_unavailable", "message": str(exc)}]

        image_urls = listing["image_urls"]
        try:
            fetched = await fetch_listing_images(page, image_urls, max_images)
        except Exception as exc:
            return [
                {
                    "status": "images_unavailable",
                    "message": f"Could not download listing images: {type(exc).__name__}",
                    "image_urls": image_urls,
                }
            ]

        summary: dict[str, object] = {
            "status": "ok",
            "id": listing["id"],
            "url": listing["url"],
            "title": listing["title"],
            "price": listing["price"],
            "reserved": listing["reserved"],
            "delivery_available": listing["delivery_available"],
            "total_images": len(image_urls),
            "returned_images": len(fetched),
            "returned_urls": [image_url for image_url, _, _ in fetched],
        }
        return [summary, *(Image(data=body, format=fmt) for _, body, fmt in fetched)]
    finally:
        await session.close()


@mcp.tool()
async def avito_search(
    query: str,
    limit: int = 10,
    min_price: int | None = None,
    max_price: int | None = None,
    sort: str | None = None,
) -> dict[str, object]:
    """Search Avito read-only with observed generic price and sort controls."""

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            results = await search_avito(
                page,
                settings.avito_origin,
                query,
                limit,
                min_price,
                max_price,
                sort,
            )
        except SearchDiscoveryError as exc:
            return {
                "status": "search_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "query": query,
            "count": len(results),
            "applied": {
                "min_price": min_price,
                "max_price": max_price,
                "sort": sort,
            },
            "results": results,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_favorites() -> dict[str, object]:
    """Return the authenticated user's saved Avito listings read-only."""

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            favorites = await discover_favorites(page, settings.avito_origin)
        except FavoritesDiscoveryError as exc:
            return {
                "status": "favorites_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "count": len(favorites),
            "favorites": favorites,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_chats() -> dict[str, object]:
    """Return the authenticated user's visible Avito chat list read-only."""

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            chats = await discover_chats(page, settings.avito_origin)
        except ChatsDiscoveryError as exc:
            return {
                "status": "chats_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "count": len(chats),
            "chats": chats,
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_chat_messages(chat_id: str, limit: int = 50) -> dict[str, object]:
    """Return recent visible messages from one Avito conversation read-only.

    Avito may mark a conversation as read when its page is opened. This tool does
    not send, edit, delete, react to, or otherwise intentionally mutate messages.
    """

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            messages = await discover_chat_messages(
                page,
                settings.avito_origin,
                chat_id,
                limit,
            )
        except ChatMessagesDiscoveryError as exc:
            return {
                "status": "chat_messages_unavailable",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "chat_id": chat_id,
            "count": len(messages),
            "messages": messages,
            "read_state_note": (
                "Avito may mark the conversation as read when the conversation page is opened."
            ),
        }
    finally:
        await session.close()


@mcp.tool()
async def avito_send_message(
    chat_id: str,
    text: str,
    confirmation_token: str | None = None,
) -> dict[str, object]:
    """Prepare or explicitly confirm one Avito text-message send.

    The first call must omit ``confirmation_token`` and only creates a short-lived
    confirmation. A second call with the matching one-time token performs exactly
    one UI send attempt. Opening the conversation may cause Avito to mark it read.
    """

    try:
        normalized_chat_id = validate_chat_id(chat_id)
        normalized_text = validate_message_text(text)
    except SendMessageError as exc:
        return {"status": "invalid_request", "message": str(exc)}

    if confirmation_token is None:
        token, ttl = create_confirmation(normalized_chat_id, normalized_text)
        return {
            "status": "confirmation_required",
            "chat_id": normalized_chat_id,
            "preview": sanitized_preview(normalized_text),
            "confirmation_token": token,
            "expires_in_seconds": ttl,
            "message": (
                "No message was sent. Call avito_send_message again with the same chat_id and "
                "text plus this confirmation_token to perform one send attempt."
            ),
        }

    try:
        consume_confirmation(
            confirmation_token,
            normalized_chat_id,
            normalized_text,
        )
    except SendMessageError as exc:
        return {"status": "confirmation_invalid", "message": str(exc)}

    settings = Settings.from_env()
    try:
        session = await connect_to_chrome(settings)
    except Exception as exc:
        return {
            "status": "chrome_unreachable",
            "message": f"Could not connect to Chrome CDP: {type(exc).__name__}",
        }

    try:
        page = find_avito_page(session, settings.avito_origin)
        if page is None:
            return {
                "status": "no_avito_tab",
                "message": "No open Avito tab was found in the attached Chrome session.",
            }

        try:
            return await send_confirmed_message(
                page,
                settings.avito_origin,
                normalized_chat_id,
                normalized_text,
            )
        except SendMessageError as exc:
            return {"status": "send_failed", "message": str(exc)}
    finally:
        await session.close()


def main() -> None:
    """Run the local MCP server over stdio."""

    mcp.run()


if __name__ == "__main__":
    main()
