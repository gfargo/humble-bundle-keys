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

from humble_bundle_keys.auth import is_signed_out
from humble_bundle_keys.models import ExtractStats, GameKey

log = logging.getLogger(__name__)

LIBRARY_URL = "https://www.humblebundle.com/home/library"
CONTENT_URL = "https://www.humblebundle.com/home/library/content/"

MONTH_NAMES = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]

REVEAL_LABEL = re.compile(r"\b(reveal|show key|get key|claim)\b", re.IGNORECASE)
KEY_PATTERN = re.compile(r"[A-Z0-9]{4,5}-[A-Z0-9]{4,5}-[A-Z0-9]{4,5}")

# Why a reveal didn't produce a key (reveal_one_detailed, claim_month).
GONE = "gone"  # Humble says the entry's page can't be found: withdrawn
OUT_OF_STOCK = "out_of_stock"  # Humble's "Unable to Redeem ... out of stock"
NO_BUTTON = "no_button"  # anything else: no Reveal button we recognise
# Delivered straight to a linked store account ("Redeem on Epic Games"):
# there is no key to reveal (issue #43). The tool never redeems these; that
# would mean signing in to the other store.
KEYLESS = "keyless"
SIGNED_OUT = "signed_out"  # Humble wants a sign-in: says nothing about the key
WINDOW_CLOSED = "window_closed"  # the browser window closed mid-reveal
_CRASHED = re.compile(r"something went wrong", re.IGNORECASE)
_REDEEM_ON = re.compile(r"^Redeem on (.+)$", re.IGNORECASE)
_OUT_OF_STOCK = re.compile(r"out of stock|unable to redeem", re.IGNORECASE)
_NOT_FOUND = ("cannot be found", "can't be found")


@dataclass
class MonthItem:
    """One purchased entry as the library lists it."""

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


def _log_entry_shape(entry: dict[str, Any]) -> None:
    """Debug-log an entry's field names and short non-secret values.

    Issue #43: the library data's marker for keyless ("Redeem on Epic Games")
    entries isn't known yet. Never logs the key itself.
    """
    def shape(value: Any, depth: int = 0) -> Any:
        if isinstance(value, dict):
            if depth >= 3:
                return "{...}"
            return {
                k: ("<hidden>" if "key" in k.lower() and "formatted" in k.lower()
                    else shape(v, depth + 1))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [shape(v, depth + 1) for v in value[:2]]
        if isinstance(value, str):
            # Anything key-shaped (dash-joined runs of letters and digits) or
            # long is hidden; machine names like "x_choice_epic_keyless" stay.
            if len(value) > 60 or re.search(r"[A-Za-z0-9]{4,}-[A-Za-z0-9]{4,}", value):
                return "<hidden>"
            return value
        return value

    keys = (entry.get("entitlements") or {}).get("keys") or []
    log.debug(
        "Epic entry %r: entry fields %s; key entitlement %s",
        entry.get("title"), sorted(entry.keys()), shape(keys[0] if keys else {}),
    )


def _month_subtitle(display: str) -> re.Pattern[str]:
    """Subtitles of one month's membership content, in every era's wording.

    "May 2025 Humble Choice", "May 2019 Humble Monthly", "October 2017 Monthly".
    December 2019, the changeover month, has both Choice and Monthly items.
    """
    return re.compile(rf"^{re.escape(display)} (?:Humble )?(?:Choice|Monthly)$", re.IGNORECASE)


def items_for_month(bodies: list[dict[str, Any]], display: str) -> list[MonthItem]:
    """Keep the month's entries that carry a key, deduplicated."""
    wanted = _month_subtitle(display)
    return keyed_items(
        bodies, lambda entry: bool(wanted.match(str(entry.get("subTitle") or "").strip()))
    )


def keyed_items(bodies: list[dict[str, Any]], accept=lambda entry: True) -> list[MonthItem]:
    """Keep the accepted entries that carry a key, deduplicated.

    Download-only entries (DRM-free games, soundtracks) have no key and are
    left out, like the other scrapers do.
    """
    items: list[MonthItem] = []
    seen: set[str] = set()
    for body in bodies:
        for entry in body.get("results") or []:
            if not isinstance(entry, dict) or not accept(entry):
                continue
            if not (entry.get("entitlements") or {}).get("keys"):
                log.debug("Skipping %s: no key (download only)", entry.get("title"))
                continue
            item = _item_from_result(entry)
            if item is None or item.entitlement_id in seen:
                continue
            if "epic" in item.platform.lower():
                _log_entry_shape(entry)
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


def _check_complete(search_bodies: list[dict[str, Any]], display: str) -> None:
    """Warn if the pages we read do not add up to the search's total."""
    if not search_bodies:
        return
    ids = {
        str(entry.get("id"))
        for body in search_bodies
        for entry in body.get("results") or []
        if isinstance(entry, dict)
    }
    total = (search_bodies[-1].get("pagination") or {}).get("totalDocs")
    if isinstance(total, int) and len(ids) < total:
        log.warning(
            "Read %d of %d library entries matching %r; some items may be missing. "
            "Re-run to pick them up.", len(ids), total, display,
        )


# Installed before the library loads: remembers the last filterUserLibrary
# request the page itself sent, so we can repeat it with our own values.
_CAPTURE_SEARCH_JS = """
(() => {
  if (window.__hbkFetch) return;
  const originalFetch = window.fetch;
  window.__hbkFetch = originalFetch;
  window.fetch = function (input, init) {
    try {
      const headers = new Headers((init && init.headers) || {});
      if (headers.get("next-action") && init.body instanceof FormData) {
        const fields = [...init.body.entries()].filter(([, v]) => typeof v === "string");
        if (fields.some(([k]) => k.endsWith("_query"))) {
          window.__hbkSearch = {
            url: String(input),
            headers: Object.fromEntries(headers.entries()),
            fields,
          };
        }
      }
    } catch (e) {}
    return originalFetch.apply(this, arguments);
  };
})();
"""

# Repeats the captured request with our query, a large page size and no
# "hide revealed" filter. Returns the raw responses, or null if nothing was
# captured.
_REPLAY_SEARCH_JS = """
async ({query, limit, maxPages}) => {
  const captured = window.__hbkSearch;
  if (!captured) return null;
  const texts = [];
  for (let page = 1; page <= maxPages; page++) {
    const form = new FormData();
    for (const [key, value] of captured.fields) {
      let v = value;
      if (key.endsWith("_query")) v = query;
      else if (key.endsWith("_page")) v = String(page);
      else if (key.endsWith("_cursor")) v = String((page - 1) * limit);
      else if (key.endsWith("_limit")) v = String(limit);
      else if (key.endsWith("_hideRevealed") || key.endsWith("_hideExpired")) v = "false";
      form.append(key, v);
    }
    // page.evaluate never times out by itself: abort a stalled request.
    const response = await window.__hbkFetch(captured.url, {
      method: "POST", headers: captured.headers, body: form,
      signal: AbortSignal.timeout(20000),
    });
    if (!response.ok) return texts.length ? texts : null;
    const text = await response.text();
    texts.push(text);
    let totalPages = 1;
    for (const line of text.split("\\n")) {
      const m = line.match(/^[0-9a-f]+:/);
      if (!m) continue;
      try {
        const body = JSON.parse(line.slice(m[0].length));
        if (body && Array.isArray(body.results)) {
          totalPages = (body.pagination && body.pagination.totalPages) || 1;
        }
      } catch (e) {}
    }
    if (page >= totalPages) break;
  }
  return texts;
}
"""

# A month holds at most ~15 items, so one request of this size covers it.
REPLAY_PAGE_SIZE = 100


def _replay_search(
    page: Page, query: str, limit: int = 0, max_pages: int = 10
) -> list[dict[str, Any]] | None:
    """Fetch every match for ``query`` in as few requests as possible.

    Humble's 5-per-page pagination is not stable: the same item can show up
    on two pages while another never appears. Asking for 100 at a time keeps
    a whole month on one page.
    """
    try:
        texts = page.evaluate(
            _REPLAY_SEARCH_JS,
            {"query": query, "limit": limit or REPLAY_PAGE_SIZE, "maxPages": max_pages},
        )
    except Exception as exc:
        log.info("Repeating the library search failed (%s)", str(exc)[:120])
        return None
    if not texts:
        return None
    bodies = [body for text in texts for body in _action_bodies(text)]
    return bodies or None


def _walk_pages(
    page: Page, bodies: list, search, display: str, reset_filters: bool = True
) -> list[dict[str, Any]]:
    """Fallback: page through the search results the way a person would.

    ``reset_filters`` False (--dry-run) leaves the account's saved Sort &
    Filter choices alone, since resetting them changes the account.
    """
    search.fill("")
    page.wait_for_timeout(1_500)
    if reset_filters:
        _reset_library_filters(page, bodies)
    else:
        log.info("Dry run: leaving saved library filters as they are; they may hide keys.")
    before = len(bodies)
    search.fill(display)
    if not _wait_for_body(page, bodies, before):
        log.warning("The library search for %s did not answer", display)
        return []
    page.wait_for_timeout(1_000)  # the search box debounces; take the last answer
    start = before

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
    return bodies[start:]


class LibraryUnavailable(RuntimeError):
    """The new library page did not load or answer the way we expect."""


def _open_library(page: Page, bodies: list, on_response, trigger: str):
    """Load /home/library and type ``trigger`` into "Search by name".

    Typing makes the page send a filterUserLibrary search, which the capture
    script remembers so _replay_search can repeat it. Returns the search box.
    """
    page.add_init_script(_CAPTURE_SEARCH_JS)
    page.on("response", on_response)
    try:
        return _load_library(page, bodies, trigger)
    except LibraryUnavailable as exc:
        log.info("The library didn't load (%s); loading it once more", str(exc)[:160])
        page.wait_for_timeout(3_000)
        return _load_library(page, bodies, trigger)


def _raise_if_crashed(page: Page) -> None:
    """Humble's page can load, then replace itself with "Oops, something went
    wrong!" when its own request for the list fails (issue #42)."""
    try:
        heading = page.inner_text("h1", timeout=1_000)
    except Exception:
        return
    if _CRASHED.search(heading or ""):
        raise LibraryUnavailable(f"Humble's library page showed an error: {heading.strip()[:80]}")


def _load_library(page: Page, bodies: list, trigger: str):
    """One try at loading the library and typing into its search box."""
    loaded = len(bodies)
    page.goto(LIBRARY_URL, wait_until="domcontentloaded", timeout=60_000)
    search = _find_search_box(page, timeout_ms=30_000)
    # Let the default list load first so its response is not mistaken for
    # the search result.
    for _ in range(10):
        if _wait_for_body(page, bodies, loaded, timeout_ms=1_000):
            break
        _raise_if_crashed(page)  # no list is coming: don't sit out the wait
    page.wait_for_timeout(1_000)
    _raise_if_crashed(page)
    before = len(bodies)
    try:
        search.fill(trigger, timeout=15_000)
    except Exception as exc:
        if is_window_closed(exc):
            raise
        _raise_if_crashed(page)
        # The box was there a moment ago and has gone (issue #42): the page
        # re-rendered. Let it settle, find the box again, and type once more.
        log.info("The library search box changed before typing (%s); looking again",
                 str(exc).splitlines()[0][:80])
        try:
            page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        search = _find_search_box(page, timeout_ms=15_000)
        try:
            search.fill(trigger, timeout=15_000)
        except Exception as again:
            if is_window_closed(again):
                raise
            shown = _inputs_summary(page)
            log.warning("The library search box stopped responding. %s", shown)
            raise LibraryUnavailable(
                f"the library search box at {page.url} stopped responding. {shown}"
            ) from again
    _wait_for_body(page, bodies, before)
    page.wait_for_timeout(1_000)  # the search box debounces
    return search


# The library's own search box first; other search inputs only as a fallback,
# for a page whose placeholder isn't the English one.
_SEARCH_BOX_SELECTORS = (
    'input[placeholder="Search by name"]',
    'main input[type="search"]',
    'main input[placeholder]:not([type="hidden"])',
)


def _find_search_box(page: Page, timeout_ms: int):
    """The library's "Search by name" box, or LibraryUnavailable saying what
    the page showed instead (its address, heading and input placeholders)."""
    deadline_ms = timeout_ms
    step_ms = 1_000
    waited = 0
    while True:
        for selector in _SEARCH_BOX_SELECTORS:
            box = page.locator(selector).first
            try:
                if box.count() and box.is_visible():
                    if selector != _SEARCH_BOX_SELECTORS[0]:
                        log.info("Using the library search box %s", selector)
                    return box
            except Exception as exc:
                if is_window_closed(exc):
                    raise
        if waited >= deadline_ms:
            break
        _raise_if_crashed(page)
        page.wait_for_timeout(step_ms)
        waited += step_ms
    shown = _inputs_summary(page)
    log.warning("No library search box. %s %s", page_summary(page, []), shown)
    raise LibraryUnavailable(f"no library search box at {page.url}. {shown}")


def _inputs_summary(page: Page) -> str:
    """The page's text inputs by placeholder, for the log: what the box became."""
    try:
        found = page.evaluate(
            "() => [...document.querySelectorAll('input')]"
            ".filter(i => i.type !== 'hidden')"
            ".map(i => (i.type || 'text') + ':' + (i.placeholder || i.name || '-'))"
        )
    except Exception:
        return "Its inputs couldn't be read."
    return "Inputs on the page: " + (", ".join(found[:12]) or "none") + "."


def _response_logger(bodies: list):
    def on_response(response):
        request = response.request
        if request.method != "POST" or not request.headers.get("next-action"):
            return
        status = getattr(response, "status", 200)
        if status >= 400:
            # 403 here means Humble's firewall refused the request.
            log.warning("Humble refused the library request (HTTP %s)", status)
        try:
            text = response.text()
        except Exception:
            return
        for body in _action_bodies(text):
            pagination = body.get("pagination") or {}
            log.debug(
                "filterUserLibrary answer: page %s/%s, %d result(s), first %r",
                pagination.get("page"), pagination.get("totalPages"),
                len(body.get("results") or []),
                ((body.get("results") or [{}])[0] or {}).get("title"),
            )
            bodies.append(body)
    return on_response


def list_month_items(
    context: BrowserContext,
    slug: str,
    page: Page | None = None,
    reset_filters: bool = True,
) -> list[MonthItem]:
    """Return the purchased items of one Choice month.

    The library lists the whole account 5 items at a time (300+ pages on a
    long-time subscriber). We type the month into "Search by name", then
    repeat that search request with a page size large enough for the whole
    month, reading the filterUserLibrary responses instead of scraping cards.
    If that fails we page through the results with the "Next" link.
    """
    display = slug_to_display(slug)
    if display is None:
        raise ValueError(f"cannot parse membership slug {slug!r}")

    own_page = page is None
    page = page or context.new_page()
    bodies: list[dict[str, Any]] = []
    on_response = _response_logger(bodies)
    search_bodies: list[dict[str, Any]] = []
    try:
        # The month alone: subtitles read "... Humble Choice", "... Humble
        # Monthly" or "... Monthly" depending on the era.
        search = _open_library(page, bodies, on_response, display)
        search_bodies = _replay_search(page, display) or []
        if search_bodies:
            log.debug("Read %s with a repeated search request", display)
        else:
            log.info("Paging through the library search for %s", display)
            search_bodies = _walk_pages(page, bodies, search, display, reset_filters)
    finally:
        page.remove_listener("response", on_response)
        if own_page:
            page.close()

    _check_complete(search_bodies, display)
    items = items_for_month(search_bodies, display)
    log.info("Found %d item(s) for %s", len(items), display)
    return items


# One request of this size held all 1,521 entries of a long-time subscriber's
# library; bigger libraries take a few.
LIBRARY_PAGE_SIZE = 2000


def list_library_items(context: BrowserContext) -> list[MonthItem]:
    """Every purchased entry with a key, across the whole library."""
    page = context.new_page()
    bodies: list[dict[str, Any]] = []
    on_response = _response_logger(bodies)
    try:
        # Any query makes the page send a search we can repeat; we then ask
        # for everything with an empty one.
        _open_library(page, bodies, on_response, "a")
        search_bodies = _replay_search(page, "", limit=LIBRARY_PAGE_SIZE, max_pages=50)
    finally:
        page.remove_listener("response", on_response)
        page.close()
    if not search_bodies:
        raise LibraryUnavailable("the library search request could not be repeated")
    _check_complete(search_bodies, "the whole library")
    items = keyed_items(search_bodies)
    log.info("Found %d library entries with a key", len(items))
    return items


def _row(
    item: MonthItem,
    key: str = "",
    redeemed_at: str = "",
    unavailable: bool = False,
    keyless: bool = False,
) -> GameKey:
    key = key or item.key
    status = ""
    if not key and item.expired:
        status = "expired"
    elif not key and unavailable:
        status = "unavailable"
    elif not key and keyless:
        status = "keyless"
    return GameKey(
        game_title=item.title,
        platform=item.platform,
        key=key,
        bundle_name=item.subtitle,
        bundle_date="",
        redemption_deadline=item.deadline,
        redeemed_on_humble=bool(redeemed_at or item.redeemed_at),
        os_support="",
        humble_url=item.url,
        key_status=status,
    )


def scrape_library(context: BrowserContext) -> tuple[list[GameKey], ExtractStats]:
    """Read every key in the library without revealing anything."""
    items = list_library_items(context)
    rows = [_row(item) for item in items]
    stats = ExtractStats(
        total_rows=len(rows),
        keys_already_revealed=sum(1 for row in rows if row.key),
        bundles_processed=len({item.subtitle for item in items if item.subtitle}),
    )
    return rows, stats


def _goto(page: Page, url: str) -> None:
    """Open ``url``, once more if the first load is aborted.

    Chrome reports ``net::ERR_ABORTED`` when Humble's own scripts redirect
    or cancel a load while it is in flight; loading again usually works.
    """
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    except Exception as exc:
        if "ERR_ABORTED" not in str(exc):
            raise
        log.info("Loading %s was interrupted; trying again", url)
        page.wait_for_timeout(2_000)
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)


def _body(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=2_000)
    except Exception:
        return ""


def _not_found(text: str) -> bool:
    return any(phrase in text for phrase in _NOT_FOUND)


def failure_reason(page: Page) -> str:
    """Why the page open in ``page`` gave no key: GONE, OUT_OF_STOCK, KEYLESS,
    SIGNED_OUT or NO_BUTTON.

    GONE needs plain evidence (Humble's "page not found", or a redirect away
    from the library entry), so a change in Humble's markup can't make every
    key look withdrawn.
    """
    body = _body(page)
    if _OUT_OF_STOCK.search(body):
        return OUT_OF_STOCK
    url = getattr(page, "url", "") or ""
    if _not_found(body) or (url and not url.startswith(CONTENT_URL)):
        # A signed-out reader gets the login page, or "page not found", for
        # every entry: that must not mark a whole library withdrawn.
        return SIGNED_OUT if is_signed_out(page) else GONE
    if keyless_store(page):
        return KEYLESS
    # A withdrawn entry sometimes shows the game's store page at the library
    # address instead of a 404 (seen for Streets of Rage 4). Both signs must
    # hold: a store "Add to Cart", and no entitlement in the page's data.
    if "Add to Cart" in body and _has_entitlement(page) is False:
        return GONE
    return NO_BUTTON


def _has_entitlement(page: Page) -> bool | None:
    """True if the page's data holds a library entitlement, False if it
    plainly doesn't, None if the page couldn't be read (treated as unknown)."""
    try:
        payload = _flight_payload(page.content())
    except Exception:
        return None
    if not payload:
        return None
    container = _walk(
        _flight_rows(payload), lambda value: isinstance(value.get("entitlements"), dict)
    )
    return container is not None


def is_window_closed(exc: BaseException) -> bool:
    """True when ``exc`` means the browser window (or Chrome) closed mid-task."""
    return type(exc).__name__ == "TargetClosedError" or (
        "Target page, context or browser has been closed" in str(exc)
    )


def read_item_state(page: Page, url: str) -> ItemState | None:
    """Read the key and metadata of one content page."""
    _goto(page, url)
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
    """Click the reveal control on a content page. Returns True on success.

    On False the page is left as it was (Humble's out-of-stock dialog open,
    say), so :func:`failure_reason` can read why.
    """
    _goto(page, url)
    page.wait_for_timeout(2_000)
    if _not_found(_body(page)):
        # No button will appear on a "page not found": don't wait for one.
        log.warning("%s", page_summary(page, []))
        return False

    # The page renders its buttons after it loads, sometimes slowly: look
    # again for up to 10 seconds before giving up.
    seen: list[str] = []
    for _ in range(5):
        # Buttons only: links on the page lead to store pages and redeem guides.
        seen = []
        for element in page.query_selector_all("button, [role=button]"):
            try:
                text = re.sub(r"\s+", " ", (element.inner_text() or "")).strip()
            except Exception:
                continue
            if text:
                seen.append(text[:40])
            if not text or not REVEAL_LABEL.search(text):
                continue
            try:
                element.scroll_into_view_if_needed()
                element.click(timeout=8_000)
            except Exception as exc:
                log.warning("Reveal click failed for %s: %s", url, str(exc)[:120])
                continue
            page.wait_for_timeout(4_000)
            if _OUT_OF_STOCK.search(_body(page)):
                log.warning("Humble says it is out of keys for %s right now", url)
                return False
            state = read_item_state(page, url)
            return bool(state and state.key)
        store = _redeem_on(seen)
        if store:
            # A keyless entry: no Reveal button is coming, so don't wait for one.
            log.info("%s is redeemed on %s, not with a key", url, store)
            return False
        page.wait_for_timeout(2_000)
    log.warning("No reveal button found on %s", url)
    log.warning("%s", page_summary(page, seen))
    return False


def _redeem_on(buttons: list[str]) -> str:
    """The store in a "Redeem on <store>" button, or ""."""
    for text in buttons:
        match = _REDEEM_ON.match(text.strip())
        if match:
            return match.group(1).strip()
    return ""


def keyless_store(page: Page) -> str:
    """The store a keyless entry's page redeems on ("Epic Games"), or ""."""
    texts = []
    try:
        for element in page.query_selector_all("button, [role=button]"):
            try:
                texts.append(re.sub(r"\s+", " ", (element.inner_text() or "")).strip())
            except Exception:
                continue
    except Exception:
        return ""
    return _redeem_on(texts)


def page_summary(page: Page, buttons: list[str]) -> str:
    """What a page showed instead of a reveal button, for the log."""
    try:
        heading = page.inner_text("h1", timeout=1_000).strip()[:80]
    except Exception:
        heading = ""
    try:
        body = page.inner_text("body", timeout=1_000)
    except Exception:
        body = ""
    if "cannot be found" in body or "can't be found" in body:
        return (
            "Humble showed 'page not found' for that entry. Check that you're "
            "signed in, then export your keys again: Humble may have moved it."
        )
    shown = f"heading '{heading}'" if heading else "no heading"
    return f"The page showed {shown} and these buttons: {', '.join(buttons[:12]) or 'none'}."


def is_content_url(url: str) -> bool:
    """True for one entry's page in the redesigned library (what rows link to)."""
    return bool(url) and url.startswith(CONTENT_URL) and len(url) > len(CONTENT_URL)


def reveal_one(context: BrowserContext, url: str) -> ItemState | None:
    """Reveal the key on one content page and return what the page then says.

    If the key was already revealed (on the website, say), it is returned
    without clicking anything. Returns None when no key could be revealed.
    """
    return reveal_one_detailed(context, url)[0]


def reveal_one_detailed(context: BrowserContext, url: str) -> tuple[ItemState | None, str]:
    """:func:`reveal_one`, plus why it failed: "" on success, else GONE,
    OUT_OF_STOCK or NO_BUTTON."""
    page = context.new_page()
    try:
        state = read_item_state(page, url)
        if state and state.key:
            log.info("%s was already revealed", state.title or url)
            return state, ""
        if not reveal_item(page, url):
            return None, failure_reason(page)
        state = read_item_state(page, url)
        return (state, "") if state and state.key else (None, NO_BUTTON)
    finally:
        page.close()


def claim_month(
    context: BrowserContext,
    slug: str,
    *,
    dry_run: bool = False,
    reveal: bool = True,
    max_claims: int = 100,
    delay_s: float = 1.0,
    failures: list[tuple[str, str]] | None = None,
    skip: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[GameKey], int]:
    """Claim/reveal one Choice month.

    Returns ``(rows, revealed_this_run)``. ``rows`` includes already-revealed
    keys, so a scheduled run can queue them again after a partial failure.
    ``max_claims`` caps reveal clicks, not rows. ``failures``, if given,
    collects ``(title, reason)`` for each game a reveal was tried on and
    failed. Entries whose URL is in ``skip`` (already known to have no key to
    reveal) are left out: not tried, not returned, not counted in the cap.

    If the window closes or the sign-in ends part way, the rows so far are
    still returned: a revealed key can't be un-revealed, so it must reach the
    caller.
    """
    page = context.new_page()
    rows: list[GameKey] = []
    revealed = 0
    attempts = 0
    over = False  # the window closed or the sign-in ended: try no more
    try:
        items = list_month_items(context, slug, page=page, reset_filters=not dry_run)
        for item in items:
            if item.url in skip and not item.key:
                continue
            key = item.key
            redeemed_at = item.redeemed_at
            gone = False
            no_key = False
            if not key and item.expired:
                log.info("%s: expired before it was revealed", item.title)
            elif not key and dry_run:
                log.info("%s: unrevealed (dry run, not revealing)", item.title)
            elif not key and not reveal:
                log.info("%s: unrevealed (--no-reveal)", item.title)
            elif not key and over:
                pass
            elif not key and attempts >= max_claims:
                log.info("%s: unrevealed (--max-claims %d reached)", item.title, max_claims)
            elif not key:
                attempts += 1
                reason = ""
                try:
                    if reveal_item(page, item.url):
                        state = read_item_state(page, item.url)
                        if state and state.key:
                            revealed += 1
                            key = state.key
                            redeemed_at = state.redeemed_at or redeemed_at
                        else:
                            reason = NO_BUTTON
                    else:
                        reason = failure_reason(page)
                except Exception as exc:
                    reason = WINDOW_CLOSED if is_window_closed(exc) else NO_BUTTON
                    log.warning("Revealing %s failed: %s", item.title, str(exc)[:160])
                if reason:
                    if failures is not None:
                        failures.append((item.title, reason))
                    over = reason in (WINDOW_CLOSED, SIGNED_OUT)
                    if reason == GONE:
                        gone = True
                        log.warning(
                            "%s isn't in your library any more (Humble: page not found). "
                            "Marked unavailable.", item.title,
                        )
                    elif reason == OUT_OF_STOCK:
                        log.warning(
                            "Humble is out of keys for %s right now. Try it again later.",
                            item.title,
                        )
                    elif reason == KEYLESS:
                        no_key = True
                        log.info(
                            "%s has no key: Humble redeems it on %s. Redeem it on "
                            "humblebundle.com.", item.title, keyless_store(page) or "another store",
                        )
                    elif reason == SIGNED_OUT:
                        log.warning("Humble has signed you out. Stopped at %s.", item.title)
                    elif reason == WINDOW_CLOSED:
                        log.warning("The browser window was closed. Stopped at %s.", item.title)
                    else:
                        log.warning("Could not reveal %s (%s)", item.title, item.url)
                if delay_s and not over:
                    time.sleep(delay_s)
            rows.append(_row(item, key, redeemed_at, unavailable=gone, keyless=no_key))
    finally:
        page.close()
    return rows, revealed
