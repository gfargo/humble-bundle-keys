"""Command-line interface for humble-bundle-keys."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from humble_bundle_keys import __version__, flows
from humble_bundle_keys.auth import DEFAULT_STATE_PATH, AuthError
from humble_bundle_keys.diagnose import DiagnoseOptions, run_diagnose
from humble_bundle_keys.nextjs_choice import LibraryUnavailable

console = Console()

SUBCOMMANDS = {"diagnose", "logout", "gui"}


def _terminal_confirm(_message: str) -> bool:
    """The CLI's confirm callback: the warning is already on screen."""
    try:
        answer = input("Type 'yes' to proceed: ").strip().lower()
    except EOFError:
        answer = ""
    return answer == "yes"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="humble-bundle-keys",
        description=(
            "Extract your Humble Bundle game keys to a CSV. Optionally reveal "
            "(and mark as claimed) any keys you haven't redeemed yet."
        ),
        epilog=(
            "First run will open a browser window so you can log into Humble "
            "(including any 2FA). The session is saved and reused on later runs.\n\n"
            "Subcommands:\n"
            "  diagnose    Capture sanitised debug artifacts (read-only).\n"
            "  logout      Delete the saved session.\n"
            "  gui         Open the desktop app (needs the [gui] extra).\n\n"
            "Run `humble-bundle-keys diagnose --help` for subcommand-specific options."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("humble-bundle-keys.csv"),
        help="Path to write the CSV. Default: ./humble-bundle-keys.csv",
    )
    p.add_argument(
        "--storage-state",
        type=Path,
        default=DEFAULT_STATE_PATH,
        help=f"Where to store the persisted Humble session. Default: {DEFAULT_STATE_PATH}",
    )
    p.add_argument(
        "--headless",
        dest="headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run the scraping browser headlessly. Default: --headless. "
        "First-time login is always headed regardless.",
    )
    p.add_argument(
        "--force-login",
        action="store_true",
        help="Delete any saved session and force a fresh interactive login.",
    )
    p.add_argument(
        "--no-interactive",
        action="store_true",
        help="Fail if the session is missing/expired instead of opening a login browser. "
        "Use for scheduled runs.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only: extract whatever's already visible on the page. "
        "Don't click Redeem, don't expand bundles, don't change anything on Humble's side.",
    )
    p.add_argument(
        "--no-reveal",
        dest="reveal_keys",
        action="store_false",
        help="Don't click Redeem to unmask hidden keys. "
        "(Already-revealed keys are still extracted.)",
    )
    p.add_argument(
        "--expand-bundles",
        action="store_true",
        help=argparse.SUPPRESS,  # drove the old keys page; does nothing since 0.10.6
    )
    p.add_argument(
        "--polite-delay-ms",
        type=int,
        default=800,
        help="Delay between key reveals, in ms. Default: 800.",
    )
    p.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help=argparse.SUPPRESS,  # the old keys page only; does nothing since 0.10.6
    )
    p.add_argument(
        "--merge",
        action="store_true",
        help="Merge with any existing CSV at --output instead of overwriting. "
        "Preserves keys revealed in previous runs.",
    )
    p.add_argument(
        "--debug-dir",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,  # the old keys page only; use `diagnose` instead
    )
    p.add_argument(
        "--no-cache",
        dest="cache",
        action="store_false",
        default=True,
        help="Don't cache /api/v1/order/<gk> responses to "
        "~/.humble-bundle-keys/orders-cache/. Default is to cache for 6 hours, "
        "which dramatically speeds up repeated runs.",
    )
    p.add_argument(
        "--cache-ttl-h",
        type=float,
        default=6.0,
        help="How many hours to keep cached order JSON before re-fetching. "
        "Default: 6.",
    )
    p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete the orders cache before running. Useful if you suspect "
        "stale data (e.g. after refunds, gifts, or manual claims on Humble's site).",
    )
    p.add_argument(
        "--scraper",
        # 'dom' is still accepted so old scripts get a clear message, not an
        # argparse error; the page it scraped no longer exists.
        choices=["auto", "api", "library", "dom"],
        default="auto",
        metavar="{auto,api,library}",
        help="Scraping strategy. 'auto' (default) tries the JSON API first, then "
        "the redesigned /home/library pages (Humble's site since November 2026). "
        "'api' forces API only (fails loud on unknown shape). "
        "'library' reads every key on the redesigned library pages; it never "
        "reveals keys (use --browser-claim --membership-only for that).",
    )
    p.add_argument(
        "--expiring-within",
        type=int,
        default=30,
        metavar="DAYS",
        help="After the run, list unrevealed keys whose reveal deadline is within "
        "DAYS days (default 30). Humble gives recent Choice games a deadline; "
        "after it the key can no longer be revealed. 0 turns the list off.",
    )
    p.add_argument(
        "--reveal-all",
        action="store_true",
        help="Reveal every unrevealed key in the library, soonest deadline first, in a "
        "visible browser window. Asks first (unless --yes). Each key is merged into "
        "--output as soon as it's revealed, so Ctrl-C loses nothing. --max-claims caps "
        "the run; --dry-run only lists what it would reveal. MUTATES state.",
    )
    p.add_argument(
        "--claim-choice",
        action="store_true",
        help="Also claim Humble Choice subscription games via the two-step "
        "POST /humbler/choosecontent + POST /humbler/redeemkey flow. "
        "OFF by default — this mutates state on Humble's side (consumes a "
        "Choice slot per game). See docs/CHOICE_CLAIM_SPEC.md.",
    )
    p.add_argument(
        "--browser-claim",
        action="store_true",
        help="Drive each /membership/<slug> page in the actual browser: "
        "click each unclaimed game card, click 'GET GAME ON STEAM' in the "
        "modal, wait for the key, extract it. Slower than --claim-choice but "
        "handles cases the API can't (legacy 'pick N of M' months where the "
        "menu of available games never appears in tpks). OFF by default; "
        "MUTATES state.",
    )
    p.add_argument(
        "--membership-only",
        type=str,
        default=None,
        metavar="SLUG",
        help="When used with --browser-claim, restrict claiming to this one "
        "membership slug (e.g. 'june-2025' or 'december-2025'). Useful for "
        "surgical testing.",
    )
    p.add_argument(
        "--max-claims",
        type=int,
        default=100,
        help="Hard cap on reveals and claims per run (--reveal-all, --claim-choice "
        "and --browser-claim). Default: 100.",
    )
    p.add_argument(
        "--claim-delay-s",
        type=float,
        default=3.0,
        help="Polite delay between Choice claims, in seconds. Default: 3.0.",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip the confirmation prompt before running --claim-choice. "
        "Use only in non-interactive contexts where you've already verified "
        "the dry-run output.",
    )
    p.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase CONSOLE log verbosity (-v info, -vv debug). The on-disk "
        "run log always captures DEBUG.",
    )
    p.add_argument(
        "--log-file",
        type=Path,
        default=None,
        metavar="PATH",
        help=f"Write the full DEBUG-level log here. Default: a timestamped "
        f"file under {DEFAULT_LOG_DIR} (last {LOG_RETENTION} retained).",
    )
    p.add_argument(
        "--no-log-file",
        dest="log_file_enabled",
        action="store_false",
        default=True,
        help="Disable on-disk run logging entirely (console only).",
    )
    p.add_argument("--version", action="version", version=f"humble-bundle-keys {__version__}")
    return p


DEFAULT_LOG_DIR = Path.home() / ".humble-bundle-keys" / "runs"
LOG_RETENTION = 20  # keep this many most-recent run logs


def _prune_old_logs(log_dir: Path, keep: int = LOG_RETENTION) -> None:
    """Delete all but the ``keep`` most-recent run logs in ``log_dir``."""
    try:
        files = sorted(
            log_dir.glob("run-*.log"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except Exception:
        return
    for stale in files[keep:]:
        try:
            stale.unlink()
        except Exception:
            pass


def _setup_logging(
    verbosity: int,
    *,
    log_file: Path | None = None,
    enable_run_log: bool = True,
) -> Path | None:
    """Wire up Rich console handler + (optional) DEBUG file handler.

    Returns the resolved log file path so the caller can mention it in the
    final summary, or None if file logging was disabled.
    """
    console_level = logging.WARNING
    if verbosity == 1:
        console_level = logging.INFO
    elif verbosity >= 2:
        console_level = logging.DEBUG

    handlers: list[logging.Handler] = [
        RichHandler(console=console, rich_tracebacks=True, show_path=False),
    ]
    handlers[0].setLevel(console_level)

    resolved_log_file: Path | None = None
    if log_file is not None:
        resolved_log_file = log_file
    elif enable_run_log:
        DEFAULT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        resolved_log_file = DEFAULT_LOG_DIR / f"run-{ts}.log"
        _prune_old_logs(DEFAULT_LOG_DIR)

    if resolved_log_file is not None:
        try:
            resolved_log_file.parent.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(resolved_log_file, encoding="utf-8")
            fh.setLevel(logging.DEBUG)
            fh.setFormatter(
                logging.Formatter(
                    "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                    datefmt="%H:%M:%S",
                )
            )
            handlers.append(fh)
        except Exception as e:
            console.print(f"[yellow]Could not open log file {resolved_log_file}: {e}[/]")
            resolved_log_file = None

    logging.basicConfig(
        level=logging.DEBUG,  # root captures everything; handlers filter
        format="%(message)s",
        datefmt="[%X]",
        handlers=handlers,
        force=True,
    )
    return resolved_log_file


def _print_expiry_report(rows, within_days: int, now=None) -> None:
    """Warn about unrevealed keys that are about to pass their reveal deadline."""
    from collections import Counter
    from datetime import datetime, timezone

    from humble_bundle_keys.expiry import (
        EXPIRED,
        KEYLESS,
        UNAVAILABLE,
        UNREVEALED,
        expiring_soon,
        key_status,
    )

    if within_days <= 0:
        return
    now = now or datetime.now(timezone.utc)
    rows = list(rows)
    statuses = Counter(key_status(row, now) for row in rows)
    soon = expiring_soon(rows, within_days, now)
    if soon:
        table = Table(
            title=f"Unrevealed keys expiring within {within_days} days",
            title_style="bold yellow",
        )
        table.add_column("Deadline")
        table.add_column("Days left", justify="right")
        table.add_column("Game")
        table.add_column("From")
        table.add_column("Platform")
        for item in soon:
            table.add_row(
                item.deadline.strftime("%Y-%m-%d"),
                str(item.days_left(now)),
                item.row.game_title,
                item.row.bundle_name,
                item.row.platform
                + (" (no key: redeem on Humble)" if key_status(item.row, now) == KEYLESS else ""),
            )
        console.print(table)
        console.print(
            "[yellow]Reveal these on Humble before the deadline, or run --reveal-all "
            "(every key) or --browser-claim --membership-only <month> (one month).[/]"
        )
    elif statuses[UNREVEALED]:
        console.print(
            f"[dim]No unrevealed key has a reveal deadline in the next {within_days} days "
            f"({statuses[UNREVEALED]} unrevealed in total).[/]"
        )
    if statuses[EXPIRED]:
        console.print(
            f"[dim]{statuses[EXPIRED]} key(s) passed their deadline before being revealed "
            "(key_status=expired in the CSV).[/]"
        )
    if statuses[KEYLESS]:
        console.print(
            f"[dim]{statuses[KEYLESS]} game(s) have no key: Humble delivers them to a linked "
            "store account ('Redeem on Epic Games'). Redeem them on humblebundle.com "
            "(key_status=keyless in the CSV).[/]"
        )
    if statuses[UNAVAILABLE]:
        console.print(
            f"[dim]{statuses[UNAVAILABLE]} key(s) are no longer on Humble: their page says "
            "'page not found' (key_status=unavailable in the CSV).[/]"
        )


def _print_summary(stats, csv_path: Path, n_written: int) -> None:
    table = Table(title="Humble keys — summary", show_lines=False)
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="bold")
    table.add_row("Rows written", str(n_written))
    table.add_row("Keys revealed this run", str(stats.keys_revealed))
    table.add_row("Keys already revealed", str(stats.keys_already_revealed))
    silent = getattr(stats, "keys_silent_no_response", 0)
    if silent:
        table.add_row("Reveals that returned no key", str(silent))
    table.add_row("Bundles processed", str(stats.bundles_processed))
    skipped = getattr(stats, "skipped_structural", 0)
    if skipped:
        table.add_row("Pre-skipped (vendor/keyless)", str(skipped))
    table.add_row("Errors", str(len(stats.errors)))
    console.print(table)
    console.print(f"[green]CSV:[/] {csv_path.resolve()}")
    if skipped:
        from collections import Counter

        skipped_details = getattr(stats, "skipped_structural_tpks", []) or []
        skip_cats: Counter[str] = Counter()
        for _title, _mn, cat in skipped_details:
            skip_cats[cat] += 1
        skip_advice = {
            "softwarebundle": "Vendor-specific flow — claim manually on vendor's site",
            "voucher": "Store credit / gift card — not a Steam-shaped key",
            "keyless": "Epic keyless — added directly to Epic library, no key exists",
            "freegame": (
                "Free-game promo — uses a different endpoint; "
                "file a feature request with the machine_name if you need these"
            ),
        }
        console.print(f"\n[dim]{skipped} entries pre-skipped (not auto-redeemable):[/]")
        for cat, n in skip_cats.most_common():
            hint = skip_advice.get(cat, "")
            console.print(f"  [dim]• {cat}: {n} — {hint}[/]")
        # Show freegame entries specifically since they're potentially supportable
        freegame_entries = [
            (title, mn) for title, mn, cat in skipped_details if cat == "freegame"
        ]
        if freegame_entries:
            console.print(
                "\n[dim]Freegame entries (potentially supportable in a future version):[/]"
            )
            for title, mn in freegame_entries[:5]:
                console.print(f"  [dim]• {title!r}  ({mn})[/]")
            if len(freegame_entries) > 5:
                console.print(f"  [dim]…and {len(freegame_entries) - 5} more[/]")
    if silent:
        # Categorize the silent-no-keys so users see at a glance which are
        # actually fixable vs structurally manual.
        from collections import Counter

        from humble_bundle_keys.choice import categorize_keytype

        details = getattr(stats, "silent_no_response_tpks", []) or []
        cats: Counter[str] = Counter()
        for _title, tpk_mn, _order_mn in details:
            cats[categorize_keytype(tpk_mn)] += 1

        console.print(
            f"\n[yellow]{silent} reveal calls succeeded but didn't return a key.[/]"
        )
        if cats:
            console.print("[yellow]By category:[/]")
            # Friendly per-category guidance
            advice = {
                "choice": "Humble Choice — re-run with [bold]--claim-choice[/]",
                "monthly": (
                    "Legacy Humble Monthly — likely already-gifted or "
                    "expired upstream; usually no fix"
                ),
                "freegame": "Free-game promo — different endpoint, not yet supported",
                "keyless": (
                    "Epic 'keyless' delivery — there is no key "
                    "(added directly to Epic library)"
                ),
                "softwarebundle": (
                    "Audio/software vendor bundle — vendor-specific flow, "
                    "not yet supported"
                ),
                "voucher": "Store credit voucher — not a Steam-shaped key",
                "bundle": (
                    "Bundle key — should have worked via redeemkey; "
                    "investigate the order"
                ),
                "other": "Unrecognized shape — paste the line below into a GitHub issue",
            }
            for cat, n in cats.most_common():
                hint = advice.get(cat, "")
                console.print(f"  [yellow]• {cat}: {n}[/]  [dim]— {hint}[/]")

            # Print exact re-run command for choice items
            if "choice" in cats:
                from humble_bundle_keys.browser_choice import derive_membership_slug

                choice_slugs: set[str] = set()
                for _title, _tpk_mn, order_mn in details:
                    if categorize_keytype(_tpk_mn) == "choice":
                        slug = derive_membership_slug({"machine_name": order_mn})
                        if slug:
                            choice_slugs.add(slug)

                console.print("\n[green]To claim these, re-run:[/]")
                if len(choice_slugs) == 1:
                    slug = next(iter(choice_slugs))
                    console.print(
                        f"  [bold]humble-bundle-keys --claim-choice "
                        f"--membership-only {slug}[/]"
                    )
                elif len(choice_slugs) <= 5:
                    # Show per-slug commands
                    console.print(
                        "  [bold]humble-bundle-keys --claim-choice[/]"
                    )
                    console.print("\n[dim]Or target specific months:[/]")
                    for slug in sorted(choice_slugs):
                        console.print(
                            f"  [dim]humble-bundle-keys --claim-choice "
                            f"--membership-only {slug}[/]"
                        )
                else:
                    # Too many slugs — just show the general command
                    console.print(
                        "  [bold]humble-bundle-keys --claim-choice[/]"
                    )
        n_show = min(10, len(details))
        if n_show:
            console.print(
                f"\n[dim]First {n_show} silent-no-key tpks "
                "(title | tpk.machine_name | order.machine_name):[/]"
            )
            for title, tpk_mn, order_mn in details[:n_show]:
                console.print(f"  [dim]• {title!r}  |  {tpk_mn}  |  {order_mn}[/]")
            if len(details) > n_show:
                console.print(f"  [dim]…and {len(details) - n_show} more[/]")
    if stats.errors:
        n_show = min(5, len(stats.errors))
        console.print(
            f"\n[yellow]{len(stats.errors)} non-fatal errors occurred. "
            f"Showing first {n_show}:[/]"
        )
        for err in stats.errors[:n_show]:
            console.print(f"  [yellow]•[/] {err}")
        if len(stats.errors) > n_show:
            console.print(
                f"  [dim]…and {len(stats.errors) - n_show} more. "
                "Re-run with -v to log all of them.[/]"
            )


def _build_diagnose_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="humble-bundle-keys diagnose",
        description=(
            "Capture sanitised diagnostic artifacts from your Humble library "
            "(the old keys page, or /home/library on Humble's redesigned site). "
            "Read-only — never clicks Redeem, never modifies anything on Humble's side. "
            "Produces a safe-to-share.zip you can attach to a GitHub issue."
        ),
    )
    p.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("./humble-diagnose"),
        help="Where to write the diagnose-<timestamp>/ directory. Default: ./humble-diagnose",
    )
    p.add_argument(
        "-p",
        "--pages",
        type=int,
        default=2,
        help="Number of pages of the keys table (or, on the redesigned site, "
        "the library list) to capture. Default: 2.",
    )
    p.add_argument(
        "--headless",
        dest="headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run the browser headlessly. Default: --headless. "
        "Forced off when --membership-page is set (which needs interaction).",
    )
    p.add_argument(
        "--membership-page",
        type=str,
        default=None,
        metavar="SLUG",
        help="Also visit /membership/<SLUG> (e.g. 'march-2026') in a HEADED "
        "browser and capture the XHRs that result when you click 'Get Game on "
        "Steam'. Used to discover the Choice claim flow's API shape — see "
        "docs/CHOICE_CLAIM_SPEC.md.",
    )
    p.add_argument(
        "--library-item",
        type=str,
        default=None,
        metavar="ID",
        help="Redesigned site: also save /home/library/content/<ID>, the page "
        "with an item's Reveal button. Takes the id or the full link. "
        "Read-only: Reveal is never clicked.",
    )
    p.add_argument(
        "--membership-wait-s",
        type=int,
        default=600,
        help="How long to keep the membership browser open before timing out. "
        "Default: 600 (10 minutes).",
    )
    p.add_argument("-v", "--verbose", action="count", default=0)
    return p


def _build_logout_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="humble-bundle-keys logout",
        description="Delete the saved Humble session so the next run forces a fresh login.",
    )
    p.add_argument(
        "--storage-state",
        type=Path,
        default=DEFAULT_STATE_PATH,
        help=f"Path to delete. Default: {DEFAULT_STATE_PATH}",
    )
    p.add_argument("-v", "--verbose", action="count", default=0)
    return p


def _diagnose_main(argv: list[str]) -> int:
    args = _build_diagnose_parser().parse_args(argv)
    _setup_logging(args.verbose)
    if args.library_item:
        from humble_bundle_keys.diagnose import library_item_url

        try:
            library_item_url(args.library_item)
        except ValueError as e:
            console.print(f"[red]--library-item:[/] {e}")
            return 2
    opts = DiagnoseOptions(
        output_dir=args.output_dir,
        pages=args.pages,
        headless=args.headless,
        membership_page=args.membership_page,
        membership_wait_s=args.membership_wait_s,
        library_item=args.library_item,
    )
    try:
        bundle = run_diagnose(opts)
    except AuthError as e:
        console.print(f"[red]Auth error:[/] {e}")
        return 2
    console.print(
        f"\n[green]Done.[/] Sanitised bundle: [bold]{bundle}[/]\n"
        "[yellow]The 'raw/' folder next to it contains your real keys — do NOT share it.[/]"
    )
    return 0


def _logout_main(argv: list[str]) -> int:
    args = _build_logout_parser().parse_args(argv)
    _setup_logging(args.verbose)
    path: Path = args.storage_state
    if not path.exists():
        console.print(f"[yellow]No saved session at[/] {path}")
        return 0
    path.unlink()
    console.print(f"[green]Removed[/] {path}")
    return 0


def _gui_main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="humble-bundle-keys gui",
        description="Open the desktop app: sign in, export your keys, and see "
        "which ones are close to their reveal deadline.",
    )
    p.add_argument("--debug", action="store_true", help="Enable the web inspector.")
    args = p.parse_args(argv)
    try:
        from humble_bundle_keys.gui import run
    except ImportError as e:
        console.print(
            f"[red]The desktop app needs pywebview ({e}).[/] Install it with:\n"
            "  pip install 'humble-bundle-keys[gui]'"
        )
        return 2
    return run(debug=args.debug)


def _reveal_all(opts: flows.RunOptions, output: Path, expiring_within: int) -> int:
    """--reveal-all: read the library, ask, then reveal and save key by key.

    Always merges into ``output``: it writes after every key, and a run that
    overwrote the file could drop keys saved earlier. Returns the exit code.
    """
    from dataclasses import replace

    from humble_bundle_keys.auth import get_authenticated_context
    from humble_bundle_keys.expiry import KEYLESS, UNAVAILABLE
    from humble_bundle_keys.gui import words

    read_only = replace(opts, scraper="library", dry_run=True, reveal_keys=False)
    with sync_playwright() as p:
        try:
            found = flows.collect(p, read_only, report=console.print)
        except AuthError as e:
            console.print(f"[red]Auth error:[/] {e}")
            return 2
        except LibraryUnavailable as e:
            console.print(f"[red]Couldn't read your library:[/] {e}")
            return 1
        try:
            rows, _ = flows.export(found.rows, output, merge=True)
        except OSError as e:
            console.print(
                f"[red]Couldn't write {output} ({e}), so nothing was revealed.[/] If it's "
                "open in another program, like Excel, close it there and try again."
            )
            return 1
        targets, stuck = flows.reveal_targets(rows)
        if not targets:
            console.print("[green]Nothing to reveal:[/] no unrevealed key in your library.")
            _print_expiry_report(rows, expiring_within)
            return 0
        total = len(targets)
        targets = targets[: opts.max_claims]
        line = f"\n[bold]--reveal-all:[/] [cyan]{total}[/] unrevealed key(s)"
        if total > len(targets):
            line += f"; this run stops after {len(targets)} (--max-claims)"
        if stuck:
            line += f"; {stuck} more can't be reached from an old CSV row"
        console.print(line + ". Soonest deadline first.")
        if opts.dry_run:
            for row in targets:
                console.print(f"  {row.game_title} [dim]({row.bundle_name})[/]", highlight=False)
            console.print("[dim]Dry run: nothing was revealed.[/]")
            return 0
        console.print(
            f"[yellow]{flows.MUTATION_WARNING}: Humble counts a game as claimed once its key "
            "is shown, and that can't be undone.[/]"
        )
        if not opts.yes and not _terminal_confirm(""):
            console.print("[yellow]Cancelled. Nothing was revealed.[/]")
            return 0

        def save(old, new) -> None:
            nonlocal rows
            rows = [new if r.humble_url == old.humble_url else r for r in rows]
            try:
                rows, _ = flows.export(rows, output, merge=True)
            except OSError as e:
                console.print(
                    f"[yellow]Couldn't write {output} ({e}).[/] Close it in other programs. "
                    "The key is kept and written with the next one."
                )

        try:
            browser, context = get_authenticated_context(p, flows.auth_options(opts, False))
        except AuthError as e:
            console.print(f"[red]Auth error:[/] {e}")
            return 2
        result = None
        try:
            result = flows.reveal_many(
                context,
                targets,
                report=console.print,
                on_revealed=save,
                on_unavailable=lambda row: save(row, replace(row, key_status=UNAVAILABLE)),
                on_keyless=lambda row: save(row, replace(row, key_status=KEYLESS)),
                delay_s=opts.claim_delay_s,
            )
        except KeyboardInterrupt:
            console.print("\n[yellow]Stopped.[/] The keys revealed so far are saved.")
        finally:
            for thing in (context, browser):
                try:
                    thing.close()
                except Exception:
                    pass
    try:
        rows, _ = flows.export(rows, output, merge=True)
    except OSError as e:
        # The last word on a file still locked: put the keys somewhere.
        spare = output.with_name(f"{output.stem}-revealed{output.suffix}")
        rows, _ = flows.export(rows, spare, merge=True)
        console.print(f"[red]Couldn't write {output} ({e}).[/] Your keys are in {spare}.")
        output = spare
    if result is not None:
        console.print(
            words.reveal_all_summary(
                len(result.revealed), result.failed, len(targets),
                unavailable=len(result.unavailable),
                out_of_stock=[r.game_title for r in result.out_of_stock],
                keyless=[r.game_title for r in result.keyless],
            )
        )
    console.print(f"[green]CSV:[/] {output.resolve()}")
    _print_expiry_report(rows, expiring_within)
    if result is None:
        return 130
    return 1 if result.gave_up or result.window_closed or result.signed_out else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Subcommand dispatch: `humble-bundle-keys diagnose ...`, `humble-bundle-keys logout ...`
    if argv and argv[0] in SUBCOMMANDS:
        sub = argv[0]
        rest = argv[1:]
        if sub == "diagnose":
            return _diagnose_main(rest)
        if sub == "logout":
            return _logout_main(rest)
        if sub == "gui":
            return _gui_main(rest)

    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.membership_only is not None:
        from humble_bundle_keys.nextjs_choice import slug_to_display

        # Check before logging in or scraping, not minutes into the run.
        if slug_to_display(args.membership_only.strip("/")) is None:
            parser.error(
                f"--membership-only {args.membership_only!r} is not a month like "
                "'may-2025' (month name, hyphen, four-digit year)."
            )
    if args.reveal_all:
        for flag, used in (
            ("--claim-choice", args.claim_choice),
            ("--browser-claim", args.browser_claim),
            ("--membership-only", args.membership_only is not None),
            ("--no-reveal", not args.reveal_keys),
            ("--scraper api", args.scraper == "api"),
        ):
            if used:
                parser.error(f"--reveal-all can't be combined with {flag}.")
        if args.max_claims < 1:
            parser.error("--max-claims must be at least 1 with --reveal-all.")
    if args.scraper == "dom":
        parser.error(
            "--scraper dom read Humble's old keys page, which went away in the "
            "November 2026 redesign. Use --scraper library (or leave --scraper out)."
        )
    for flag, used in (
        ("--expand-bundles", args.expand_bundles),
        ("--max-pages", args.max_pages is not None),
        ("--debug-dir", args.debug_dir is not None),
    ):
        if used:
            console.print(
                f"[yellow]{flag} drove Humble's old keys page and no longer does anything; "
                "it will be removed in a later version.[/]"
            )
    log_file = _setup_logging(
        args.verbose,
        log_file=args.log_file,
        enable_run_log=args.log_file_enabled,
    )
    if log_file:
        logging.getLogger(__name__).info("Run log: %s", log_file)

    opts = flows.RunOptions(
        scraper=args.scraper,
        storage_state=args.storage_state,
        headless=args.headless,
        no_interactive=args.no_interactive,
        force_login=args.force_login,
        dry_run=args.dry_run,
        reveal_keys=args.reveal_keys,
        polite_delay_ms=args.polite_delay_ms,
        cache=args.cache,
        cache_ttl_h=args.cache_ttl_h,
        clear_cache=args.clear_cache,
        claim_choice=args.claim_choice,
        browser_claim=args.browser_claim,
        membership_only=args.membership_only,
        max_claims=args.max_claims,
        claim_delay_s=args.claim_delay_s,
        yes=args.yes,
    )

    if args.reveal_all:
        code = _reveal_all(opts, args.output, args.expiring_within)
        if log_file:
            console.print(f"[dim]Run log:[/] [dim]{log_file}[/]")
        return code

    with sync_playwright() as p:
        try:
            result = flows.collect(p, opts, report=console.print, confirm=_terminal_confirm)
        except AuthError as e:
            console.print(f"[red]Auth error:[/] {e}")
            return 2
        except LibraryUnavailable as e:
            console.print(
                f"[red]Couldn't read your library:[/] {e}\n"
                "Run [cyan]humble-bundle-keys diagnose -v[/] and attach safe-to-share.zip "
                "to an issue."
            )
            return 1

    rows, n_written = flows.export(result.rows, args.output, merge=args.merge)
    stats = result.stats
    _print_summary(stats, args.output, n_written)
    _print_expiry_report(rows, args.expiring_within)
    if log_file:
        console.print(f"[dim]Run log:[/] [dim]{log_file}[/]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
