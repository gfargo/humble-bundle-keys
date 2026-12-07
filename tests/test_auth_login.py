"""Tests for deciding when the interactive Humble login is finished."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from humble_bundle_keys import auth
from humble_bundle_keys.auth import (
    LOGIN_SETTLE_MS,
    LOGIN_URL,
    UNKNOWN_LEVEL,
    _login_finished,
    _session_level,
)


def test_login_url_starts_a_flow_on_the_auth_host():
    url = urlparse(LOGIN_URL)
    assert url.hostname == "auth.humblebundle.com"
    assert url.path == "/self-service/login/browser"
    assert parse_qs(url.query)["return_to"] == ["https://www.humblebundle.com/home/library"]


@pytest.mark.parametrize(
    ("level", "on_store_ms", "done"),
    [
        (None, 60_000, False),  # no finished session, however long on the store
        ("aal2", 0, True),  # second factor done: final at once
        ("aal3", 0, True),
        # Password only: Humble may still ask for the 2FA code a few seconds
        # after showing the library, so wait for the tab to settle.
        ("aal1", 0, False),
        ("aal1", 3_000, False),
        ("aal1", LOGIN_SETTLE_MS, True),
        (UNKNOWN_LEVEL, LOGIN_SETTLE_MS - 1, False),
        (UNKNOWN_LEVEL, LOGIN_SETTLE_MS, True),
    ],
)
def test_login_finished(level, on_store_ms, done):
    assert _login_finished(level, on_store_ms) is done


class _Response:
    def __init__(self, status, body=None, bad_json=False):
        self.status = status
        self._body = body
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._body


class _Context:
    def __init__(self, response=None, error=None):
        self.calls = []
        self._response = response
        self._error = error
        self.request = self

    def get(self, url, **kwargs):
        self.calls.append(url)
        if self._error:
            raise self._error
        return self._response


@pytest.mark.parametrize(
    ("response", "level"),
    [
        (_Response(200, {"active": True, "authenticator_assurance_level": "aal2"}), "aal2"),
        (_Response(200, {"active": True, "authenticator_assurance_level": "aal1"}), "aal1"),
        (_Response(200, {"active": True}), UNKNOWN_LEVEL),
        (_Response(200, {"active": False}), None),
        (_Response(401, {"error": {"code": 401}}), None),
        (_Response(403, {"error": {"id": "session_aal2_required"}}), None),
        (_Response(404), UNKNOWN_LEVEL),
        (_Response(200, bad_json=True), UNKNOWN_LEVEL),
    ],
)
def test_session_level(response, level):
    context = _Context(response)
    assert _session_level(context) == level
    assert context.calls == [auth.WHOAMI_URL]


def test_session_level_when_the_request_fails():
    assert _session_level(_Context(error=RuntimeError("offline"))) == UNKNOWN_LEVEL


class _Page:
    """A page whose URL after loading the keys page, and after any late
    client-side redirect, is fixed up front."""

    def __init__(self, context, landed, redirects_to=None):
        self.context = context
        self.url = "about:blank"
        self._landed = landed
        self._redirects_to = redirects_to
        self.visited = []
        self.waits = []

    def goto(self, url, **kwargs):
        self.visited.append(url)
        self.url = self._landed

    def wait_for_url(self, predicate, timeout):
        self.waits.append(timeout)
        if self._redirects_to:
            self.url = self._redirects_to
        if not predicate(self.url):
            raise auth.PlaywrightTimeoutError("no redirect")


LIBRARY = "https://www.humblebundle.com/home/library"
LOGIN_PAGE = "https://auth.humblebundle.com/login?flow=abc"


def _whoami(level):
    if level is None:
        return _Response(401, {"error": {"code": 401}})
    return _Response(200, {"active": True, "authenticator_assurance_level": level})


def test_expired_session_is_signed_out_without_opening_the_library():
    # The saved session the login service no longer knows: signed out, even
    # though the library would show for a moment before redirecting.
    page = _Page(_Context(_whoami(None)), landed=LIBRARY)
    assert auth._is_authenticated(page) is False
    assert page.visited == []


def test_second_factor_session_on_the_library_is_signed_in():
    page = _Page(_Context(_whoami("aal2")), landed=LIBRARY)
    assert auth._is_authenticated(page) is True
    assert page.waits == [auth.AUTH_SETTLE_MS]


@pytest.mark.parametrize("level", ["aal1", UNKNOWN_LEVEL])
def test_unconfirmed_session_waits_for_a_late_redirect(level):
    page = _Page(_Context(_whoami(level)), landed=LIBRARY, redirects_to=LOGIN_PAGE)
    assert auth._is_authenticated(page) is False
    assert page.waits == [auth.AUTH_REDIRECT_WAIT_MS]


def test_unconfirmed_session_that_stays_on_the_library_is_signed_in():
    page = _Page(_Context(_whoami("aal1")), landed=LIBRARY)
    assert auth._is_authenticated(page) is True


def test_login_service_unreachable_falls_back_to_the_page():
    page = _Page(_Context(error=RuntimeError("offline")), landed=LIBRARY, redirects_to=LOGIN_PAGE)
    assert auth._is_authenticated(page) is False


def test_session_cookie_from_env_skips_the_login_service():
    # HUMBLE_SESSION_COOKIE sets only the old _simpleauth_sess cookie, which
    # the login service doesn't know, so only the page decides.
    context = _Context(_whoami(None))
    page = _Page(context, landed=LIBRARY)
    assert auth._is_authenticated(page, ask_login_service=False) is True
    assert context.calls == []
