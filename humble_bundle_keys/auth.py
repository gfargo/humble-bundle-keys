"""Authentication and session management for humblebundle.com.

Strategy
--------
We never ask the user for their password. There are two supported ways to
get an authenticated browser context:

1. Persisted storage state (default path: ``~/.humble-bundle-keys/storage_state.json``).
   On first run, we open a real Chrome window on Humble's login page
   (auth.humblebundle.com). The user logs in normally, including any 2FA step,
   and once Humble reports a finished session we save the cookies +
   localStorage to disk.
   Subsequent runs reuse that file headlessly until it expires.

2. ``HUMBLE_SESSION_COOKIE`` environment variable. If set, we build a fresh
   context with just that cookie (the value of Humble's ``_simpleauth_sess``
   cookie). Useful for CI / power users who already have a session cookie
   they want to inject. Takes precedence over storage state.

In both cases, before we hand the context off to the scraper, we check the
session with Humble's login service (saved state only), then navigate to
/home/keys and confirm we're not redirected to the login page.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
)
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeoutError,
)

# www.humblebundle.com/login is gone (404) since the November 2026 redesign.
# This is the link the site's own Sign In uses: it starts a fresh login flow on
# auth.humblebundle.com and comes back to the library afterwards.
LOGIN_URL = (
    "https://auth.humblebundle.com/self-service/login/browser"
    "?return_to=https%3A%2F%2Fwww.humblebundle.com%2Fhome%2Flibrary"
)
# Humble's login service (Ory) answers 200 with the session, including its
# assurance level (aal1 = password only, aal2 = password + second factor),
# 401 when signed out, and 403 when a second factor is still owed.
WHOAMI_URL = "https://auth.humblebundle.com/sessions/whoami"
KEYS_URL = "https://www.humblebundle.com/home/keys"
SESSION_COOKIE_NAME = "_simpleauth_sess"
DEFAULT_STATE_DIR = Path.home() / ".humble-bundle-keys"
DEFAULT_STATE_PATH = DEFAULT_STATE_DIR / "storage_state.json"

# Heuristic: if we land on /home/keys and the URL still contains "keys",
# we're authenticated. If we got redirected to /login, we're not.
AUTH_CHECK_TIMEOUT_MS = 15_000
# After the keys page loads, how long to watch for a redirect to the login
# page: briefly when the login service confirmed a second factor, longer
# otherwise (the redirect is client-side and can take several seconds).
AUTH_SETTLE_MS = 2_000
AUTH_REDIRECT_WAIT_MS = 8_000
LOGIN_WAIT_TIMEOUT_MS = 5 * 60 * 1000  # 5 minutes for the user to finish logging in
# A password-only session isn't proof the login is over: Humble shows the
# library first and asks for the 2FA code a few seconds later. So without a
# second factor, the login tab has to stay on a store page this long.
LOGIN_SETTLE_MS = 10_000
WHOAMI_EVERY_MS = 2_000

log = logging.getLogger(__name__)


@dataclass
class AuthOptions:
    storage_state_path: Path = DEFAULT_STATE_PATH
    headless: bool = True
    # If True, never open a headed browser even if state is missing/invalid.
    # Useful for scheduled runs that should fail loudly instead of waiting.
    no_interactive: bool = False
    # If True, force a fresh login even if state exists.
    force_login: bool = False


class AuthError(RuntimeError):
    """Raised when we can't establish an authenticated session."""


class NoBrowserError(AuthError):
    """No Chrome, Edge or Playwright Chromium could be started."""


# Installed browsers to try before Playwright's own Chromium, so a packaged app
# works without the ~150 MB `playwright install chromium` download.
BROWSER_CHANNELS = ("chrome", "msedge")
# Set to a channel ("chrome", "msedge", "chrome-beta", ...) to use only that
# browser, or to "chromium" to skip installed browsers.
BROWSER_ENV_VAR = "HUMBLE_BROWSER"

# The channel that worked last in this process ("" = Playwright's Chromium).
_working_channel: str | None = None


def _channels_to_try() -> list[str]:
    choice = os.environ.get(BROWSER_ENV_VAR, "").strip().lower()
    if choice == "chromium":
        return [""]
    if choice:
        return [choice]
    if _working_channel is not None:
        return [_working_channel]
    return [*BROWSER_CHANNELS, ""]


def launch_browser(playwright: Playwright, *, headless: bool) -> Browser:
    """Launch the user's Chrome or Edge, else Playwright's bundled Chromium.

    Raises AuthError when none of them can start.
    """
    global _working_channel
    failures = []
    for channel in _channels_to_try():
        try:
            if channel:
                browser = playwright.chromium.launch(headless=headless, channel=channel)
            else:
                browser = playwright.chromium.launch(headless=headless)
        except PlaywrightError as e:
            first_line = (str(e).strip().splitlines() or [""])[0]
            log.debug("Could not launch %s: %s", channel or "chromium", first_line)
            failures.append(f"{channel or 'chromium'}: {first_line}")
            continue
        if channel != _working_channel:
            log.info("Using browser: %s", channel or "Playwright's Chromium")
        _working_channel = channel
        return browser
    raise NoBrowserError(
        "No browser could be started. Install Google Chrome or Microsoft Edge, "
        "or run `playwright install chromium`. Tried: " + "; ".join(failures)
    )


def default_browsers_path() -> Path:
    """Where `playwright install` puts browsers on this OS."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(local) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright"


def install_chromium() -> None:
    """Download Playwright's Chromium with the bundled driver.

    The same as `playwright install chromium`, for builds (the desktop app)
    that ship no `playwright` command. Raises AuthError if the download fails.
    """
    from playwright._impl._driver import compute_driver_executable, get_driver_env

    log.info("Downloading Chromium for Playwright (about 150 MB)...")
    done = subprocess.run(
        [*compute_driver_executable(), "install", "chromium"],
        env=get_driver_env(),
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no output"]
        raise AuthError(f"Downloading Chromium failed: {detail[0]}")
    log.info("Chromium downloaded.")


def _ensure_state_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent == DEFAULT_STATE_DIR:
        _make_private(path.parent, 0o700)


def _make_private(path: Path, mode: int = 0o600) -> None:
    """Let only this user read the saved session: it holds the sign-in cookie.

    Only the file itself, and our own folder: a --storage-state path the user
    chose may sit in a folder whose permissions are theirs to set. Windows
    has no such mode bits, so there this does nothing.
    """
    if os.name == "nt":
        return
    try:
        path.chmod(mode)
    except OSError as e:
        log.debug("Could not restrict %s: %s", path, e)


# Every browser context asks for Humble in English. The app finds things by
# their English wording ("Search by name", "Reveal", "page not found",
# "Redeem on Epic Games"); a page rendered in the browser's own language
# would hide them (issue #42, a Finnish Windows install). This sets the
# Accept-Language header and navigator.language, not the account's settings.
CONTEXT_OPTIONS = {"locale": "en-US"}


def _state_exists(path: Path) -> bool:
    return path.exists() and path.stat().st_size > 0


def _build_context_from_cookie(browser: Browser, cookie_value: str) -> BrowserContext:
    """Create a fresh context that has just the Humble session cookie set."""
    context = browser.new_context(**CONTEXT_OPTIONS)
    context.add_cookies(
        [
            {
                "name": SESSION_COOKIE_NAME,
                "value": cookie_value,
                "domain": ".humblebundle.com",
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ]
    )
    return context


def _on_login_page(url: str) -> bool:
    return "auth.humblebundle.com" in url or "/login" in url


def _is_authenticated(page: Page, *, ask_login_service: bool = True) -> bool:
    """Decide whether the page's context is signed in to Humble.

    First asks Humble's login service (unless ask_login_service is False, for
    a bare session cookie it wouldn't know): no active session means signed
    out, whatever the page shows. Then opens the keys page and checks it isn't
    sent to the login page.

    The page check alone isn't enough: since the November 2026 redesign the
    library sends a signed-out reader to auth.humblebundle.com from JavaScript,
    after the page has loaded and sometimes after several seconds. A check
    that looked too early passed an expired session.
    """
    level = _session_level(page.context) if ask_login_service else UNKNOWN_LEVEL
    if level is None:
        log.debug("Login service reports no active session.")
        return False
    try:
        page.goto(KEYS_URL, wait_until="domcontentloaded", timeout=AUTH_CHECK_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        return False
    # The 2026 Next.js site redirects /home/keys to /home/library; a signed-out
    # reader ends up on auth.humblebundle.com instead. A second factor confirmed
    # by the login service needs only a short look; otherwise give a late
    # redirect time to happen.
    confirmed = level.startswith("aal") and level != "aal1"
    wait_ms = AUTH_SETTLE_MS if confirmed else AUTH_REDIRECT_WAIT_MS
    try:
        page.wait_for_url(_on_login_page, timeout=wait_ms)
    except Exception:  # timed out: no redirect, or the page went away
        pass
    final_url = page.url or ""
    if _on_login_page(final_url):
        return False
    return "/home/library" in final_url or "/home/keys" in final_url


def _looks_signed_in(url: str) -> bool:
    """True once the login flow has handed the browser back to the store.

    The old site landed on /home/...; since the November 2026 redesign the
    login runs on auth.humblebundle.com (Ory) and may return to any store
    page, including the homepage. _is_authenticated confirms afterwards.
    """
    host = urlparse(url).hostname or ""
    if host != "www.humblebundle.com":
        return False
    return not urlparse(url).path.startswith("/login")


SESSION_COOKIE_PREFIXES = ("ory_session_", "_simpleauth_sess")


def _has_session_cookie(context: BrowserContext) -> bool:
    """True once Humble has set a login session cookie in this context."""
    try:
        cookies = context.cookies()
    except Exception:
        return False
    return any(
        "humblebundle.com" in (c.get("domain") or "")
        and (c.get("name") or "").startswith(SESSION_COOKIE_PREFIXES)
        and c.get("value")
        for c in cookies
    )


UNKNOWN_LEVEL = "unknown"


def _session_level(context: BrowserContext) -> str | None:
    """Ask Humble's login service how far this context's login has got.

    Returns the assurance level ("aal1", "aal2", ...) of an active session,
    None while there is no finished session (signed out, or a second factor
    still owed), or UNKNOWN_LEVEL when the service gives no usable answer.
    Uses the context's request API, so no tab is opened or navigated.
    """
    try:
        response = context.request.get(
            WHOAMI_URL, headers={"Accept": "application/json"}, timeout=10_000
        )
    except Exception as e:
        log.debug("whoami failed: %s", e)
        return UNKNOWN_LEVEL
    if response.status in (401, 403):
        return None
    if response.status != 200:
        log.debug("whoami answered %s", response.status)
        return UNKNOWN_LEVEL
    try:
        body = response.json()
    except Exception:
        return UNKNOWN_LEVEL
    if not isinstance(body, dict) or not body.get("active"):
        return None
    return str(body.get("authenticator_assurance_level") or UNKNOWN_LEVEL)


def is_signed_out(page: Page) -> bool:
    """True if ``page`` plainly shows that Humble has signed us out.

    Either it is on a login page, or the login service reports no session.
    (A bare HUMBLE_SESSION_COOKIE isn't known to that service, so only the
    page counts then.) Unsure means False.
    """
    if _on_login_page(getattr(page, "url", "") or ""):
        return True
    if os.environ.get("HUMBLE_SESSION_COOKIE", "").strip():
        return False
    try:
        return _session_level(page.context) is None
    except Exception:
        return False


def _login_finished(level: str | None, on_store_for_ms: int) -> bool:
    """Decide whether the interactive login is over.

    A session with a second factor (aal2 or higher) is final. A password-only
    or unknown-level session only counts once the login tab has stayed on a
    store page for LOGIN_SETTLE_MS, because Humble asks for the 2FA code a
    few seconds after first showing the library.
    """
    if level is None:
        return False
    if level.startswith("aal") and level != "aal1":
        return True
    return on_store_for_ms >= LOGIN_SETTLE_MS


def _interactive_login(playwright: Playwright, state_path: Path) -> None:
    """Open a real browser, let the user log in, persist state, close."""
    log.info("Opening a browser window for first-time login.")
    log.info(
        "Log in normally, including your 2FA code if Humble asks for one. "
        "The window closes by itself when you're done."
    )

    browser = launch_browser(playwright, headless=False)
    context = browser.new_context(**CONTEXT_OPTIONS)
    page = context.new_page()
    page.goto(LOGIN_URL, wait_until="domcontentloaded")

    # Wait for the user to finish, up to 5 minutes. Nothing here opens or
    # navigates a tab: the login tab is the user's until we close it.
    waited = 0
    on_store_since: int | None = None
    asked_at = -WHOAMI_EVERY_MS
    level: str | None = None
    while True:
        pages = [p for p in context.pages if not p.is_closed()]
        if not pages:
            browser.close()
            raise AuthError("The browser window was closed before the login finished.")
        page = pages[-1] if page.is_closed() else page
        if _looks_signed_in(page.url or ""):
            on_store_since = waited if on_store_since is None else on_store_since
        else:
            on_store_since = None
        if waited - asked_at >= WHOAMI_EVERY_MS and (
            on_store_since is not None or _has_session_cookie(context)
        ):
            asked_at = waited
            level = _session_level(context)
            if level == UNKNOWN_LEVEL and not _has_session_cookie(context):
                level = None
        on_store_for = waited - on_store_since if on_store_since is not None else 0
        if _login_finished(level, on_store_for):
            log.debug("Login finished (session level %s).", level)
            break
        if waited >= LOGIN_WAIT_TIMEOUT_MS:
            last_url = urlparse(page.url or "")
            browser.close()
            raise AuthError(
                "Timed out waiting for login. Re-run and finish the Humble login "
                "(including the 2FA code, if Humble asks for one) within 5 minutes. "
                f"Last page: {last_url.hostname}{last_url.path}"
            )
        page.wait_for_timeout(1_000)
        waited += 1_000

    _ensure_state_dir(state_path)
    context.storage_state(path=str(state_path))
    _make_private(state_path)
    log.info("Saved session to %s", state_path)
    browser.close()


def get_authenticated_context(
    playwright: Playwright,
    options: AuthOptions,
) -> tuple[Browser, BrowserContext]:
    """Return a Playwright (browser, context) pair that's logged into Humble.

    The caller owns the lifetime of both — close the browser when done.
    """
    state_path = options.storage_state_path

    # 1. Env-var cookie path takes precedence.
    cookie = os.environ.get("HUMBLE_SESSION_COOKIE", "").strip()
    if cookie:
        log.info("Using HUMBLE_SESSION_COOKIE from environment.")
        browser = launch_browser(playwright, headless=options.headless)
        context = _build_context_from_cookie(browser, cookie)
        page = context.new_page()
        if _is_authenticated(page, ask_login_service=False):
            page.close()
            return browser, context
        page.close()
        context.close()
        browser.close()
        raise AuthError(
            "HUMBLE_SESSION_COOKIE is set but the resulting session isn't authenticated. "
            "Refresh the cookie from your logged-in browser and try again."
        )

    # 2. Saved storage state path.
    if options.force_login and _state_exists(state_path):
        log.info("--force-login set; deleting %s", state_path)
        state_path.unlink()

    if _state_exists(state_path):
        _make_private(state_path)  # saved before 0.10.5 with the default mode
        browser = launch_browser(playwright, headless=options.headless)
        try:
            context = browser.new_context(storage_state=str(state_path), **CONTEXT_OPTIONS)
        except Exception as e:
            log.warning("storage_state at %s appears corrupt (%s); will re-login.", state_path, e)
            browser.close()
        else:
            page = context.new_page()
            if _is_authenticated(page):
                page.close()
                return browser, context
            log.info("Saved session is no longer valid; re-running login.")
            page.close()
            context.close()
            browser.close()

    # 3. Need to do an interactive login.
    if options.no_interactive:
        raise AuthError(
            f"No valid session at {state_path} and --no-interactive was set. "
            "Run once without --no-interactive (or with --force-login) to authenticate."
        )

    _interactive_login(playwright, state_path)

    # Re-open with the freshly saved state, this time honouring headless.
    browser = launch_browser(playwright, headless=options.headless)
    context = browser.new_context(storage_state=str(state_path), **CONTEXT_OPTIONS)
    page = context.new_page()
    if not _is_authenticated(page):
        page.close()
        context.close()
        browser.close()
        raise AuthError("Login succeeded but reusing the saved state failed. This is a bug.")
    page.close()
    return browser, context

