"""The scan, claim and export flows, callable without the CLI.

The CLI and the desktop GUI both drive these. Nothing here prints or prompts:

- ``report(message)`` receives progress lines written in Rich markup
  (``[green]done[/]``). The CLI prints them as they are; other front ends can
  strip the markup with :func:`plain`.
- ``confirm(message)`` is asked before anything that changes state on
  Humble's side (revealing or claiming keys). It returns True to go ahead.
  The CLI asks on the terminal; the GUI shows a dialog.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import Playwright

from humble_bundle_keys.api import ApiError, ApiOptions, ApiScraper, ApiUnsupported
from humble_bundle_keys.auth import (
    DEFAULT_STATE_PATH,
    AuthOptions,
    get_authenticated_context,
)
from humble_bundle_keys.browser_choice import BrowserChoiceClaimer, BrowserClaimOptions
from humble_bundle_keys.choice import ChoiceClaimer, ChoiceOptions
from humble_bundle_keys.expiry import UNREVEALED, key_status, parse_deadline
from humble_bundle_keys.exporter import drop_repeats, merge_with_existing, write_csv
from humble_bundle_keys.models import ExtractStats, GameKey
from humble_bundle_keys.nextjs_choice import LibraryUnavailable, is_content_url

log = logging.getLogger(__name__)

Report = Callable[[str], None]
Confirm = Callable[[str], bool]

# What a reader sees before a state-changing step. The CLI follows it with
# "Type 'yes' to proceed:".
MUTATION_WARNING = "This MUTATES STATE on Humble's side"


def _quiet(_message: str) -> None:
    pass


def _refuse(_message: str) -> bool:
    return False


def plain(message: str) -> str:
    """``message`` without its Rich markup."""
    from rich.text import Text

    return Text.from_markup(message).plain


@dataclass
class RunOptions:
    """Everything one run needs. Field defaults match the CLI's flag defaults."""

    scraper: str = "auto"  # 'auto', 'api' or 'library'
    storage_state: Path = DEFAULT_STATE_PATH
    headless: bool = True
    no_interactive: bool = False
    force_login: bool = False
    dry_run: bool = False
    reveal_keys: bool = True
    polite_delay_ms: int = 800
    cache: bool = True
    cache_ttl_h: float = 6.0
    clear_cache: bool = False
    claim_choice: bool = False
    browser_claim: bool = False
    membership_only: str | None = None
    max_claims: int = 100
    claim_delay_s: float = 3.0
    # Skip the confirm callback (the CLI's --yes).
    yes: bool = False

    @property
    def will_mutate(self) -> bool:
        return not self.dry_run and (
            self.reveal_keys or self.claim_choice or self.browser_claim
        )


@dataclass
class RunResult:
    rows: list[GameKey]
    stats: ExtractStats
    notes: list[str] = field(default_factory=list)


def effective_headless(opts: RunOptions, report: Report = _quiet) -> bool:
    """Headless unless the run changes state.

    Humble's Cloudflare WAF rejects POSTs from headless Chromium, so the
    reveal/claim phase needs a visible browser window.
    """
    if opts.will_mutate and opts.headless:
        report(
            "[yellow]Note:[/] Forcing [bold]--no-headless[/] for this run. "
            "Humble's Cloudflare WAF rejects POSTs from headless Chromium, "
            "so the reveal/claim phase needs a visible browser window. "
            "Pass [bold]--no-reveal --dry-run[/] to keep headless."
        )
        return False
    return opts.headless


def auth_options(opts: RunOptions, headless: bool) -> AuthOptions:
    return AuthOptions(
        storage_state_path=opts.storage_state,
        headless=headless,
        no_interactive=opts.no_interactive,
        force_login=opts.force_login,
    )


def scan(
    context,
    mode: str,
    api_opts: ApiOptions,
    report: Report = _quiet,
):
    """Run the chosen scraper. ``mode`` is 'auto', 'api' or 'library'.

    'auto' tries the API first, then the redesigned library pages. Each mode
    raises when its last path fails. (The old /home/keys page and its DOM
    scraper went with Humble's November 2026 redesign.)

    Returns (rows, stats, api_scraper_or_none). The API scraper is returned
    when used (so callers can access ``.orders`` for the Choice claim flow);
    None otherwise.
    """
    if mode in ("auto", "api"):
        try:
            report("[cyan]Trying JSON API path...[/]")
            api = ApiScraper(context, api_opts)
            rows, stats = api.scrape()
            cache_msg = ""
            if api_opts.cache is not None:
                h = api_opts.cache.hits
                m = api_opts.cache.misses
                cache_msg = (
                    f" [dim](cache: {h} served from cache, "
                    f"{m} fetched fresh)[/]"
                )
            report(
                f"[green]API path succeeded[/] — {stats.total_rows} rows from "
                f"{stats.bundles_processed} orders{cache_msg}"
            )
            return rows, stats, api
        except (ApiUnsupported, ApiError) as e:
            if mode == "api":
                report(f"[red]API path failed and --scraper=api:[/] {e}")
                raise
            report(f"[yellow]API path unavailable ({e}).[/]")

    if mode in ("auto", "library"):
        from humble_bundle_keys.nextjs_choice import scrape_library

        try:
            report("[cyan]Reading the redesigned library pages...[/]")
            rows, stats = scrape_library(context)
            report(
                f"[green]Library path succeeded[/] — {stats.total_rows} keys "
                f"({stats.keys_already_revealed} revealed)"
            )
            return rows, stats, None
        except LibraryUnavailable as e:
            report(f"[red]Couldn't read your library:[/] {e}")
            raise

    raise ValueError(f"unknown --scraper mode {mode!r}")


def collect(
    playwright: Playwright,
    opts: RunOptions,
    report: Report = _quiet,
    confirm: Confirm = _refuse,
) -> RunResult:
    """Sign in, scan, and run any claim phases. Returns the rows found.

    Raises :class:`humble_bundle_keys.auth.AuthError` when no session can be
    established. Nothing is written to disk except the session and cache.
    """
    from humble_bundle_keys._orders_cache import OrderCache

    headless = effective_headless(opts, report)

    # Order cache. Cuts ~2 minutes off a 195-order run on a warm cache.
    cache: OrderCache | None = None
    if opts.cache:
        cache = OrderCache(ttl_s=int(opts.cache_ttl_h * 3600))
    if opts.clear_cache:
        # Use a temporary always-enabled cache to clear, even if --no-cache.
        n = OrderCache().clear_all()
        if n:
            report(f"[yellow]Cleared {n} cached order file(s).[/]")

    api_opts = ApiOptions(
        reveal_keys=opts.reveal_keys and not opts.dry_run,
        dry_run=opts.dry_run,
        polite_delay_ms=opts.polite_delay_ms,
        cache=cache,
    )

    browser, context = get_authenticated_context(playwright, auth_options(opts, headless))
    try:
        try:
            rows, stats, api = scan(context, opts.scraper, api_opts, report)
        except LibraryUnavailable as first:
            # Humble's firewall refuses some requests from a hidden browser,
            # and for some people that seems to include the library list
            # (issues #28 and #42). A visible window may get through.
            if not headless or opts.no_interactive:
                raise
            report(
                "[yellow]Trying again in a visible browser window.[/] Leave it open; "
                "it closes by itself."
            )
            context.close()
            browser.close()
            try:
                browser, context = get_authenticated_context(
                    playwright, auth_options(opts, headless=False)
                )
            except Exception as e:  # no display, say: the first error is the useful one
                log.debug("Couldn't open a visible window: %s", e)
                raise first from e
            rows, stats, api = scan(context, "library", api_opts, report)
        claims_used = 0  # one --max-claims budget across both claim phases

        # Optional second phase: claim Humble Choice subscription games.
        if opts.claim_choice:
            if api is None:
                report(
                    "[red]--claim-choice requires the API scraper "
                    "(it needs the order JSON it fetched). Re-run "
                    "with --scraper api or --scraper auto.[/]"
                )
            else:
                extra_rows, tried = claim_choice(context, api.orders, opts, report, confirm)
                claims_used += tried
                rows.extend(extra_rows)
                stats.keys_revealed += len(extra_rows)

        # Optional third phase: drive each membership page in the browser.
        # Catches games the API can't see (legacy "pick N of M" months
        # where the menu of available games never appears in tpks).
        if opts.browser_claim:
            if api is None and not opts.membership_only:
                report(
                    "[red]--browser-claim needs a month on Humble's redesigned site:[/] "
                    "add --membership-only may-2025, say. To reveal every key you have, "
                    "use --reveal-all instead."
                )
            elif claims_used >= opts.max_claims:
                report(
                    f"[yellow]--browser-claim skipped: --claim-choice already used all "
                    f"{opts.max_claims} claims (--max-claims).[/]"
                )
            else:
                # With --membership-only the new Next.js library pages are
                # enough; the old order list is only a shortcut. Both claim
                # phases share one --max-claims budget.
                extra_rows, revealed = browser_claim(
                    context,
                    api.orders if api else [],
                    replace(opts, max_claims=opts.max_claims - claims_used),
                    report,
                    confirm,
                )
                rows.extend(extra_rows)
                # The Next.js path also returns keys revealed on earlier runs.
                stats.keys_revealed += revealed
    finally:
        context.close()
        browser.close()
    return RunResult(rows=rows, stats=stats)


def export(rows: list[GameKey], output: Path, *, merge: bool = False) -> tuple[list[GameKey], int]:
    """Drop repeats, optionally merge with the CSV at ``output``, and write it.

    Returns the rows written (with ``key_status`` filled in) and their count.
    """
    rows = drop_repeats(rows)
    if merge:
        rows = merge_with_existing(rows, output)
    n_written = write_csv(rows, output)
    return rows, n_written


def reveal_one(context, row: GameKey, report: Report = _quiet) -> GameKey | None:
    """Reveal the key of one row (one library entry). Returns the updated row.

    Only rows from the redesigned library pages link to their own entry, so
    only those can be revealed one at a time. Returns None if nothing was
    revealed. :func:`reveal_one_result` also says why.
    """
    return reveal_one_result(context, row, report)[0]


def reveal_one_result(
    context, row: GameKey, report: Report = _quiet
) -> tuple[GameKey | None, str]:
    """:func:`reveal_one`, plus why nothing was revealed: "" on success, else
    ``nextjs_choice.GONE``, ``OUT_OF_STOCK``, ``NO_BUTTON``, or "old_row" for a
    row that doesn't link to its own library page."""
    from humble_bundle_keys import nextjs_choice

    if not nextjs_choice.is_content_url(row.humble_url):
        report(
            f"[yellow]{row.game_title} can't be revealed on its own:[/] this row doesn't "
            "link to its page in your Humble library. Export your keys again, then try."
        )
        return None, "old_row"
    report(f"Revealing {row.game_title} ({row.bundle_name or 'Humble'})...")
    state, reason = nextjs_choice.reveal_one_detailed(context, row.humble_url)
    if state is None:
        report(_why_not(row.game_title, reason))
        return None, reason
    return replace(
        row,
        key=state.key,
        redeemed_on_humble=True,
        redemption_deadline=row.redemption_deadline or state.deadline,
        key_status="",
    ), ""


def _why_not(title: str, reason: str) -> str:
    """The Activity line for a key that wasn't revealed, by reason."""
    from humble_bundle_keys import nextjs_choice

    if reason == nextjs_choice.GONE:
        return (
            f"[yellow]{title} isn't in your Humble library any more:[/] its page says "
            "'page not found', though the library list still shows it. Humble does this "
            "when it withdraws a game. It's marked Unavailable, so it won't be tried "
            "again until your next export."
        )
    if reason == nextjs_choice.SIGNED_OUT:
        return (
            f"[red]Humble has signed you out,[/] so {title} wasn't revealed. Sign in "
            "again, then try again. Keys revealed before this are kept."
        )
    if reason == nextjs_choice.KEYLESS:
        return (
            f"[yellow]{title} has no key to reveal:[/] Humble delivers it straight to "
            "a linked store account (its page says \"Redeem on …\"). It's marked "
            "keyless. Click its title to redeem it on humblebundle.com."
        )
    if reason == nextjs_choice.OUT_OF_STOCK:
        return (
            f"[yellow]Humble is out of keys for {title} right now.[/] Humble says it "
            "emails you when the game is back in stock. Try again then."
        )
    return (
        f"[red]Couldn't reveal {title}.[/] Humble's page had no reveal button "
        "this app recognised. You can reveal it on humblebundle.com instead."
    )


@dataclass
class RevealManyResult:
    revealed: list[GameKey] = field(default_factory=list)
    failed: int = 0  # every key not revealed, including the two lists below
    unavailable: list[GameKey] = field(default_factory=list)  # Humble: page not found
    out_of_stock: list[GameKey] = field(default_factory=list)
    # Delivered to a linked store account, no key (#43). Not counted in failed.
    keyless: list[GameKey] = field(default_factory=list)
    stopped: bool = False  # should_stop asked to end early
    gave_up: bool = False  # too many errors in a row
    window_closed: bool = False  # the browser window closed mid-run
    signed_out: bool = False  # Humble asked for a sign-in mid-run


def reveal_targets(rows: list[GameKey], now: datetime | None = None) -> tuple[list[GameKey], int]:
    """(rows Reveal all would reveal, unrevealed rows it can't reach).

    Soonest deadline first, in case the run is stopped. A row from a CSV
    written before 0.7 links to a whole order, so its key can't be reached.
    """
    now = now or datetime.now(timezone.utc)
    unrevealed = [row for row in rows if key_status(row, now) == UNREVEALED]
    targets = [row for row in unrevealed if is_content_url(row.humble_url)]
    latest = datetime.max.replace(tzinfo=timezone.utc)
    targets.sort(key=lambda row: parse_deadline(row.redemption_deadline) or latest)
    return targets, len(unrevealed) - len(targets)


def reveal_many(
    context,
    rows: list[GameKey],
    *,
    report: Report = _quiet,
    on_revealed: Callable[[GameKey, GameKey], None] = lambda old, new: None,
    on_unavailable: Callable[[GameKey], None] = lambda row: None,
    on_keyless: Callable[[GameKey], None] = lambda row: None,
    on_key: Callable[[int, int], None] = lambda i, total: None,
    should_stop: Callable[[], bool] = lambda: False,
    delay_s: float = 3.0,
    max_errors_in_a_row: int = 3,
    sleep: Callable[[float], None] | None = None,
) -> RevealManyResult:
    """Reveal each row's key, one library page at a time, in one browser session.

    ``on_revealed(old_row, new_row)`` runs after each key, so the caller can
    save it straight away: a run stopped half way keeps what it revealed.
    ``on_unavailable(row)`` runs for a key whose page Humble says is gone, so
    the caller can mark it and stop offering it.
    ``on_key(i, total)`` runs as each key starts, for a progress display.
    ``should_stop()`` is checked before each key. A key that can't be
    revealed is counted and skipped; ``max_errors_in_a_row`` exceptions in a
    row (the sign-in expired, the window was closed) end the run.
    """
    import time

    from humble_bundle_keys import nextjs_choice

    sleep = sleep or time.sleep
    out = RevealManyResult()
    errors_in_a_row = 0
    total = len(rows)
    for i, row in enumerate(rows, 1):
        if should_stop():
            out.stopped = True
            report(
                f"[yellow]Stopped after {len(out.revealed)} of {total} keys.[/] "
                "The keys revealed so far are saved."
            )
            break
        if i > 1 and delay_s:
            sleep(delay_s)  # be polite to Humble between pages
        on_key(i, total)
        report(f"Key {i} of {total}:")
        try:
            new, reason = reveal_one_result(context, row, report=report)
        except Exception as exc:
            if nextjs_choice.is_window_closed(exc):
                # Every later key would fail the same way: stop now, and say why.
                out.window_closed = True
                report(
                    f"[yellow]The browser window was closed, so the run stopped after "
                    f"{len(out.revealed)} of {total} keys.[/] The keys revealed so far "
                    "are saved. Leave the window open until it closes by itself."
                )
                break
            errors_in_a_row += 1
            out.failed += 1
            report(f"[red]Couldn't reveal {row.game_title}:[/] {str(exc)[:160]}")
            if errors_in_a_row >= max_errors_in_a_row:
                out.gave_up = True
                report(
                    f"[red]Stopped after {errors_in_a_row} errors in a row.[/] "
                    "Check that you're still signed in, then try again: keys "
                    "already revealed are saved and won't be revealed twice."
                )
                break
            continue
        errors_in_a_row = 0
        if new is None and reason == nextjs_choice.SIGNED_OUT:
            # Every later page would be the login page too.
            out.signed_out = True
            break
        if new is None and reason == nextjs_choice.KEYLESS:
            # Not a failure: there was never a key to reveal.
            out.keyless.append(row)
            on_keyless(row)
            continue
        if new is None:
            out.failed += 1
            if reason == nextjs_choice.GONE:
                out.unavailable.append(row)
                on_unavailable(row)
            elif reason == nextjs_choice.OUT_OF_STOCK:
                out.out_of_stock.append(row)
            continue
        out.revealed.append(new)
        on_revealed(row, new)
    return out


def claim_month(
    context,
    opts: RunOptions,
    report: Report = _quiet,
    confirm: Confirm = _refuse,
    failures: list[tuple[str, str]] | None = None,
    skip: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[GameKey], int]:
    """Claim one Choice month (``opts.membership_only``) on the redesigned site.

    Returns ``(rows, revealed_this_run)``; rows include keys revealed before.
    ``failures``, if given, collects ``(title, reason)`` for each game that
    couldn't be revealed, and ``skip`` holds URLs not worth trying (see
    ``nextjs_choice.claim_month``).
    """
    from humble_bundle_keys.nextjs_choice import claim_month as _claim_month
    from humble_bundle_keys.nextjs_choice import slug_to_display

    slug = (opts.membership_only or "").strip("/")
    display = slug_to_display(slug)
    if display is None:
        report(f"[red]--membership-only {slug!r} is not a month slug like 'october-2026'.[/]")
        return [], 0

    report(
        f"\n[bold]--browser-claim (Next.js site):[/] month [cyan]{display}[/], "
        f"up to [cyan]{opts.max_claims}[/] item(s), "
        f"--claim-delay-s={opts.claim_delay_s}."
    )
    will_reveal = not opts.dry_run and opts.reveal_keys
    if will_reveal:
        report(
            f"[yellow]{MUTATION_WARNING} — revealing a key consumes "
            "its claim slot for that game.[/]"
        )
    if will_reveal and not opts.yes:
        if not confirm(
            f"Reveal every unrevealed key in {display}? Revealing a key consumes "
            "its claim slot for that game."
        ):
            report("[yellow]Aborted by user.[/]")
            return [], 0

    failed: list[tuple[str, str]] = []
    rows, revealed = _claim_month(
        context,
        slug,
        dry_run=opts.dry_run,
        reveal=opts.reveal_keys,
        max_claims=opts.max_claims,
        delay_s=opts.claim_delay_s,
        failures=failed,
        skip=skip,
    )
    with_keys = sum(1 for row in rows if row.key)
    report(
        f"[green]Next.js claim complete:[/] {len(rows)} item(s), "
        f"{with_keys} key(s) present, {revealed} newly revealed."
    )
    if failed:
        report(not_revealed_summary(display, failed))
    if failures is not None:
        failures.extend(failed)
    return rows, revealed


def not_revealed_summary(where: str, failed: list[tuple[str, str]]) -> str:
    """One line naming every game in ``where`` that wasn't revealed, and why.

    Grouped by reason, so a reader can tell which ones are worth another try.
    """
    from humble_bundle_keys import nextjs_choice

    groups = [
        (nextjs_choice.GONE, "no longer on Humble, now marked Unavailable"),
        (nextjs_choice.OUT_OF_STOCK, "out of stock at Humble, try again later"),
        (nextjs_choice.KEYLESS, "no key: redeemed on a linked store account, do it on Humble"),
        (nextjs_choice.NO_BUTTON, "no reveal button found, reveal on humblebundle.com"),
        (nextjs_choice.SIGNED_OUT, "Humble signed you out, so the run stopped: sign in again"),
        (nextjs_choice.WINDOW_CLOSED, "the browser window was closed, so the run stopped"),
    ]
    parts = []
    for reason, why in groups:
        titles = [title for title, r in failed if r == reason]
        if titles:
            parts.append(f"{', '.join(titles)} ({why})")
    return f"[yellow]Not revealed in {where}:[/] " + "; ".join(parts) + "."


def browser_claim(
    context,
    orders,
    opts: RunOptions,
    report: Report = _quiet,
    confirm: Confirm = _refuse,
) -> tuple[list[GameKey], int]:
    """Drive each /membership/<slug> page in the actual browser.

    Returns ``(rows, revealed_this_run)``.
    """
    from humble_bundle_keys.browser_choice import derive_membership_slug

    candidate_slugs = [
        s
        for s in (
            derive_membership_slug(o.get("product") or {})
            for o in orders
            if (o.get("product") or {}).get("category") == "subscriptioncontent"
        )
        if s
    ]
    candidate_slugs = sorted(set(candidate_slugs))

    # Humble removed the order API in November 2026, so a scheduled run has no
    # orders to derive slugs from. Drive the new library pages directly.
    if not candidate_slugs and opts.membership_only:
        return claim_month(context, opts, report, confirm)

    if opts.membership_only:
        only = opts.membership_only.strip("/")
        if only not in candidate_slugs:
            report(
                f"[red]--membership-only {only!r} matched no order. "
                f"Available slugs: {', '.join(candidate_slugs[:10])}"
                + (f" (and {len(candidate_slugs) - 10} more)" if len(candidate_slugs) > 10 else "")
                + "[/]"
            )
            return [], 0
        candidate_slugs = [only]
    if not candidate_slugs:
        report("[yellow]--browser-claim: no Choice/Monthly orders found.[/]")
        return [], 0

    report(
        f"\n[bold]--browser-claim:[/] [cyan]{len(candidate_slugs)}[/] membership "
        f"page(s) to walk. Will claim up to [cyan]{opts.max_claims}[/] games "
        f"(--max-claims={opts.max_claims}, "
        f"--claim-delay-s={opts.claim_delay_s})."
    )
    report(
        f"[yellow]{MUTATION_WARNING} — "
        "each successful claim consumes a Choice slot for that game. "
        "You'll see the browser navigate to each membership page; "
        "the script will click cards itself.[/]"
    )
    if not opts.yes and not confirm(
        f"Claim games on {len(candidate_slugs)} membership page(s)? "
        "Each claim consumes a Choice slot for that game."
    ):
        report("[yellow]Aborted by user.[/]")
        return [], 0

    claimer = BrowserChoiceClaimer(
        context,
        BrowserClaimOptions(
            dry_run=opts.dry_run,
            polite_delay_s=opts.claim_delay_s,
            max_claims=opts.max_claims,
            only_slug=opts.membership_only,
        ),
    )
    result = claimer.claim_all(orders)
    n_success = len(result.revealed_keys)
    n_already = sum(1 for a in result.attempts if a.already_claimed)
    # Dry-run skips are bookkept as "not success" but aren't real failures.
    n_dryrun = sum(
        1 for a in result.attempts if not a.success and "dry-run" in (a.error or "")
    )
    n_real_fail = sum(
        1
        for a in result.attempts
        if not a.success and not a.already_claimed and "dry-run" not in (a.error or "")
    )
    n_exhausted = sum(1 for a in result.attempts if a.key_exhausted)
    if opts.dry_run:
        report(
            f"[green]Browser claim complete (dry-run):[/] "
            f"would have attempted {n_dryrun + n_already} cards "
            f"({n_already} already-claimed, {n_dryrun} would-be-clicks). "
            f"No state was changed."
        )
    else:
        parts = [f"{n_success} keys revealed"]
        if n_already:
            parts.append(f"{n_already} already-claimed")
        if n_exhausted:
            parts.append(f"{n_exhausted} keys exhausted (no stock)")
        fail_minus_exhausted = n_real_fail - n_exhausted
        if fail_minus_exhausted > 0:
            parts.append(f"{fail_minus_exhausted} failures")
        report("[green]Browser claim complete:[/] " + ", ".join(parts) + ".")
    return result.revealed_keys, n_success


def claim_choice(
    context,
    orders,
    opts: RunOptions,
    report: Report = _quiet,
    confirm: Confirm = _refuse,
) -> tuple[list[GameKey], int]:
    """Drive the Choice claim phase: confirm, claim.

    Returns the revealed rows and how many claims were tried, which count
    against --max-claims for the browser phase that may follow.
    """
    from humble_bundle_keys.choice import looks_like_choice_order, unclaimed_choice_tpks

    candidate_count = sum(
        len(unclaimed_choice_tpks(o)) for o in orders if looks_like_choice_order(o)
    )
    if candidate_count == 0:
        report("[yellow]--claim-choice: no unclaimed Choice games found.[/]")
        return [], 0

    cap = min(candidate_count, opts.max_claims)
    report(
        f"\n[bold]--claim-choice:[/] [cyan]{candidate_count}[/] unclaimed Choice "
        f"games found. Will claim up to [cyan]{cap}[/] this run "
        f"(--max-claims={opts.max_claims})."
    )
    report(
        f"[yellow]{MUTATION_WARNING} — "
        "each claim consumes a Choice slot for that game.[/]"
    )
    if not opts.yes and not confirm(
        f"Claim up to {cap} Choice game(s)? Each claim consumes a Choice slot for that game."
    ):
        report("[yellow]Aborted by user.[/]")
        return [], 0

    claimer = ChoiceClaimer(
        context,
        ChoiceOptions(
            dry_run=opts.dry_run,
            polite_delay_s=opts.claim_delay_s,
            max_claims=opts.max_claims,
        ),
    )
    result = claimer.claim_all(orders)
    report(
        f"[green]Choice claim complete:[/] "
        f"{len(result.revealed_keys)} keys revealed, "
        f"{sum(1 for a in result.attempts if not a.success)} failures."
    )
    return result.revealed_keys, len(result.attempts)
