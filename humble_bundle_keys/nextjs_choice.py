"""Humble Choice claiming for the redesigned (Next.js) Humble site.

Humble rebuilt the store in November 2026: the old /home/keys table and the
JSON API are gone, and the library is now a Next.js app. This module drives the
new pages the same way a person does:

1. Open /home/library (the "Purchased" tab is the default), type the month's
   subtitle ("October 2026 Humble Choice") into "Search by name" and walk the
   numbered pagination with its "Next" link. Every list change goes through
   the filterUserLibrary server action, whose response carries the items with
   their entitlement keys, so revealed keys come straight from the list.
2. For an unrevealed key that has not expired, open the item's content page
   and click its "Reveal" button, then read the key from the page's React
   Server Components payload (``redemptionData.keyFormatted``).
3. Return GameKey rows in the same shape the rest of the package uses.

Everything here is best-effort against a moving target: selectors and the
action payload are matched by what they are (a tab named "Purchased", a button
whose label mentions reveal), not by generated ids.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from playwright.sync_api import BrowserContext, Page

from humble_bundle_keys.models import GameKey

log = logging.getLogger(__name__)

LIBRARY_URL = "https://www.humblebundle.com/home/library"
CONTENT_URL = "https://www.humblebundle.com/home/library/content/"

MONTH_NAMES = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]

REVEAL_LABEL = re.compile(r"\b(reveal|show key|get key|claim)\b", re.IGNORECASE)
KEY_PATTERN = re.compile(r"[A-Z0-9]{4,5}-[A-Z0-9]{4,5}-[A-Z0-9]{4,5}")


@dataclass
class MonthItem:
    """One purchased Choice entry as the library lists it."""

    entitlement_id: str
    title: str
    subtitle: str
    url: str
    platform: str = ""
    key: str = ""
    redeemed_at: str = ""
    deadline: str = ""
    expired: bool = False


@dataclass
class ItemState:
    """What a content page says about one entry."""

    title: str
    subtitle: str
    platform: str
    key: str
    redeemed_at: str
    deadline: str


def slug_to_display(slug: str) -> str | None:
    """Map ``october-2026`` to ``October 2026``."""
    match = re.match(r"^([a-z]+)-(\d{4})$", slug.strip().lower())
    if not match or match.group(1) not in MONTH_NAMES:
        return None
    return f"{match.group(1).capitalize()} {match.group(2)}"


def _flight_payload(html: str) -> str:
    """Concatenate the inline RSC flight chunks of an HTML page."""
    marker = "self.__next_f.push([1,"
    index = 0
    chunks: list[str] = []
    decoder = json.JSONDecoder()
    while True:
        offset = html.find(marker, index)
        if offset < 0:
            break
        start = offset + len(marker)
        try:
            chunk, consumed = decoder.raw_decode(html[start:])
        except ValueError:
            index = start + 1
            continue
        chunks.append(chunk)
        index = start + consumed
    return "".join(chunks)


def _walk(value: Any, predicate):
    if isinstance(value, dict):
        if predicate(value):
            return value
        for child in value.values():
            found = _walk(child, predicate)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _walk(child, predicate)
            if found is not None:
                return found
    return None


def _flight_rows(payload: str) -> list[Any]:
    """Parse ``<id>:<json>`` and ``<id>:T<hex-bytes>,<text>`` rows."""
    data = payload.encode("utf-8")
    values: list[Any] = []
    index = 0
    while index < len(data):
        if data[index:index + 1] == b"\n":
            index += 1
            continue
        colon = data.find(b":", index)
        if colon < 0:
            break
        start = colon + 1
        if data[start:start + 1] == b"T":
            comma = data.find(b",", start)
            if comma < 0:
                break
            try:
                length = int(data[start + 1:comma], 16)
            except ValueError:
                break
            end = comma + 1 + length
            values.append(data[comma + 1:end].decode("utf-8", "replace"))
            index = end
            continue
        newline = data.find(b"\n", start)
        if newline < 0:
            raw = data[start:]
            index = len(data)
        else:
            raw = data[start:newline]
            index = newline
        raw = raw.replace(b"\"$undefined\"", b"null")
        try:
            values.append(json.loads(raw))
        except ValueError:
            continue
    return values


def _action_bodies(text: str) -> list[dict[str, Any]]:
    """Return the filterUserLibrary bodies in a server-action response.

    The action answers as a React flight payload, one ``<id>:<json>`` row per
    line; the list is the row whose object has a ``results`` list.
    """
    bodies: list[dict[str, Any]] = []
    for line in text.split("\n"):
        match = re.match(r"^[0-9a-f]+:", line)
        if not match:
            continue
        try:
            body = json.loads(line[match.end():])
        except ValueError:
            continue
        if isinstance(body, dict) and isinstance(body.get("results"), list):
            bodies.append(body)
    return bodies


def _text(value: Any) -> str:
    """A flight-payload field as text; React encodes ``undefined`` as "$undefined"."""
    if value is None or value == "$undefined":
        return ""
    return str(value)


def _item_from_result(entry: dict[str, Any]) -> MonthItem | None:
    entitlement_id = str(entry.get("id") or "")
    if not entitlement_id:
        return None
    keys = (entry.get("entitlements") or {}).get("keys") or []
    first = keys[0] if keys and isinstance(keys[0], dict) else {}
    redemption = first.get("redemptionData") or {}
    return MonthItem(
        entitlement_id=entitlement_id,
        title=str(entry.get("title") or first.get("title") or ""),
        subtitle=str(entry.get("subTitle") or ""),
        url=CONTENT_URL + entitlement_id,
        platform=str(first.get("type") or entry.get("type") or ""),
        key=_text(redemption.get("keyFormatted")) if isinstance(redemption, dict) else "",
        redeemed_at=_text(first.get("redeemedAt")),
        deadline=_text(first.get("unavailableAfter")),
        expired=first.get("expired") is True,
    )


def items_for_month(bodies: list[dict[str, Any]], display: str) -> list[MonthItem]:
    """Keep the entries whose subtitle names the month, deduplicated."""
    items: list[MonthItem] = []
    seen: set[str] = set()
    for body in bodies:
        for entry in body.get("results") or []:
            if not isinstance(entry, dict):
                continue
            subtitle = str(entry.get("subTitle") or "")
            if display.lower() not in subtitle.lower():
                continue
            item = _item_from_result(entry)
            if item is None or item.entitlement_id in seen:
                continue
            seen.add(item.entitlement_id)
            items.append(item)
    return items


def _wait_for_body(page: Page, bodies: list, count: int, timeout_ms: int = 20_000) -> bool:
    """Wait until more than ``count`` action bodies have arrived."""
    waited = 0
    while len(bodies) <= count and waited < timeout_ms:
        page.wait_for_timeout(250)
        waited += 250
    return len(bodies) > count


def _reset_library_filters(page: Page, bodies: list) -> None:
    """Clear saved library filters such as a hidden "Show redeemed".

    Humble stores the Sort & Filter choices on the account, so a filter set
    in a normal browser also applies here and would hide revealed keys. The
    button's label reads "Sort & Filter 1 , 1 Filter" when one is active.
    """
    button = page.get_by_role("button", name=re.compile(r"^Sort & Filter")).first
    try:
        label = button.get_attribute("aria-label", timeout=5_000) or button.inner_text()
    except Exception:
        return
    if not re.search(r"\d+\s*Filter", label or ""):
        return
    log.info("Resetting saved library filters (%s)", label)
    try:
        button.click(timeout=5_000)
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="Reset").click(timeout=5_000)
        before = len(bodies)
        dialog.get_by_role("button", name="See results").click(timeout=5_000)
        _wait_for_body(page, bodies, before, timeout_ms=10_000)
    except Exception as exc:
        log.warning("Could not reset library filters: %s", str(exc)[:120])


def list_month_items(
    context: BrowserContext, slug: str, page: Page | None = None
) -> list[MonthItem]:
    """Return the purchased items of one Choice month.

    The library shows 5 items per page across the whole account (300+ pages
    on a long-time subscriber), so we search for the month's subtitle and walk
    the pagination, reading each filterUserLibrary response instead of
    scraping cards.
    """
    display = slug_to_display(slug)
    if display is None:
        raise ValueError(f"cannot parse membership slug {slug!r}")

    own_page = page is None
    page = page or context.new_page()
    bodies: list[dict[str, Any]] = []

    def on_response(response):
        request = response.request
        if request.method != "POST" or not request.headers.get("next-action"):
            return
        try:
            text = response.text()
        except Exception:
            return
        bodies.extend(_action_bodies(text))

    page.on("response", on_response)
    try:
        page.goto(LIBRARY_URL, wait_until="domcontentloaded", timeout=60_000)
        search = page.get_by_placeholder("Search by name").first
        search.wait_for(state="visible", timeout=30_000)
        # Let the default list load first so its response is not mistaken for
        # the search result.
        _wait_for_body(page, bodies, 0, timeout_ms=10_000)
        page.wait_for_timeout(1_000)

        _reset_library_filters(page, bodies)

        before = len(bodies)
        search.fill(f"{display} Humble Choice")
        if not _wait_for_body(page, bodies, before):
            log.warning("The library search for %s did not answer", display)
            return []
        page.wait_for_timeout(1_000)  # the search box debounces; take the last answer

        pagination = bodies[-1].get("pagination") or {}
        total_pages = int(pagination.get("totalPages") or 1)
        current = int(pagination.get("page") or 1)
        while current < total_pages:
            next_link = page.locator('nav[aria-label="pagination"] a', has_text="Next").first
            before = len(bodies)
            try:
                next_link.click(timeout=10_000)
            except Exception as exc:
                log.warning("Could not open page %d of %s: %s", current + 1, display,
                            str(exc)[:120])
                break
            if not _wait_for_body(page, bodies, before):
                log.warning("Page %d of %s did not load", current + 1, display)
                break
            pagination = bodies[-1].get("pagination") or {}
            current = int(pagination.get("page") or current + 1)
            total_pages = int(pagination.get("totalPages") or total_pages)
    finally:
        page.remove_listener("response", on_response)
        if own_page:
            page.close()

    items = items_for_month(bodies, display)
    log.info("Found %d item(s) for %s", len(items), display)
    return items


def read_item_state(page: Page, url: str) -> ItemState | None:
    """Read the key and metadata of one content page."""
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(2_000)
    html = page.content()
    payload = _flight_payload(html)
    if not payload:
        return None

    container = _walk(
        _flight_rows(payload), lambda value: isinstance(value.get("entitlements"), dict)
    )
    if container is None:
        return None

    entitlements = container["entitlements"]
    keys = entitlements.get("keys") or []
    if not isinstance(keys, list) or not keys:
        return None

    entry = keys[0]
    redemption = entry.get("redemptionData") or {}
    key = str(redemption.get("keyFormatted") or "")
    if not key:
        # Fall back to a key-shaped string on the page.
        match = KEY_PATTERN.search(page.inner_text("body"))
        key = match.group(0) if match else ""

    return ItemState(
        title=str(entry.get("title") or ""),
        subtitle=str(entry.get("subTitle") or ""),
        platform=str(entry.get("type") or ""),
        key=key,
        redeemed_at=str(entry.get("redeemedAt") or ""),
        deadline=str(entry.get("unavailableAfter") or ""),
    )


def reveal_item(page: Page, url: str) -> bool:
    """Click the reveal control on a content page. Returns True on success."""
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(2_000)

    # Buttons only: links on the page lead to store pages and redeem guides.
    candidates = page.query_selector_all("button, [role=button]")
    for element in candidates:
        try:
            text = re.sub(r"\s+", " ", (element.inner_text() or "")).strip()
        except Exception:
            continue
        if not text or not REVEAL_LABEL.search(text):
            continue
        try:
            element.scroll_into_view_if_needed()
            element.click(timeout=8_000)
        except Exception as exc:
            log.warning("Reveal click failed for %s: %s", url, str(exc)[:120])
            continue
        page.wait_for_timeout(4_000)
        state = read_item_state(page, url)
        return bool(state and state.key)
    log.warning("No reveal button found on %s", url)
    return False


def claim_month(
    context: BrowserContext,
    slug: str,
    *,
    dry_run: bool = False,
    reveal: bool = True,
    max_claims: int = 100,
    delay_s: float = 1.0,
) -> tuple[list[GameKey], int]:
    """Claim/reveal one Choice month.

    Returns ``(rows, revealed_this_run)``. ``rows`` includes already-revealed
    keys, so a scheduled run can queue them again after a partial failure.
    ``max_claims`` caps reveal clicks, not rows.
    """
    page = context.new_page()
    rows: list[GameKey] = []
    revealed = 0
    attempts = 0
    try:
        items = list_month_items(context, slug, page=page)
        for item in items:
            key = item.key
            redeemed_at = item.redeemed_at
            if not key and item.expired:
                log.info("%s: expired before it was revealed", item.title)
            elif not key and dry_run:
                log.info("%s: unrevealed (dry run, not revealing)", item.title)
            elif not key and not reveal:
                log.info("%s: unrevealed (--no-reveal)", item.title)
            elif not key and attempts >= max_claims:
                log.info("%s: unrevealed (--max-claims %d reached)", item.title, max_claims)
            elif not key:
                attempts += 1
                if reveal_item(page, item.url):
                    state = read_item_state(page, item.url)
                    if state and state.key:
                        revealed += 1
                        key = state.key
                        redeemed_at = state.redeemed_at or redeemed_at
                else:
                    log.warning("Could not reveal %s (%s)", item.title, item.url)
                if delay_s:
                    time.sleep(delay_s)
            rows.append(GameKey(
                game_title=item.title,
                platform=item.platform,
                key=key,
                bundle_name=item.subtitle,
                bundle_date="",
                redemption_deadline=item.deadline,
                redeemed_on_humble=bool(redeemed_at),
                os_support="",
                humble_url=item.url,
            ))
    finally:
        page.close()
    return rows, revealed
