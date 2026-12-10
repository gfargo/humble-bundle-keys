"""Tests for the desktop app's update check, About links and menus."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from humble_bundle_keys.gui import updates, words


@pytest.mark.parametrize(
    ("text", "parsed"),
    [("v0.8.5", (0, 8, 5)), ("0.10.0", (0, 10, 0)), ("v1.0.0rc1", (1, 0, 0)), ("", ()), ("x", ())],
)
def test_parse_version(text, parsed):
    assert updates.parse_version(text) == parsed


@pytest.mark.parametrize(
    ("latest", "current", "newer"),
    [
        ("v0.8.6", "0.8.5", True),
        ("v0.10.0", "0.9.9", True),  # numbers, not strings
        ("v0.8.5", "0.8.5", False),
        ("v0.8.4", "0.8.5", False),
        ("", "0.8.5", False),
    ],
)
def test_is_newer(latest, current, newer):
    assert updates.is_newer(latest, current) is newer


@pytest.mark.parametrize(
    ("system", "machine", "apple_silicon", "suffix"),
    [
        ("darwin", "arm64", False, "macos-arm64.dmg"),
        ("darwin", "x86_64", False, "macos-x64.dmg"),
        # The Intel build under Rosetta should move to the arm64 package.
        ("darwin", "x86_64", True, "macos-arm64.dmg"),
        ("win32", "AMD64", False, "windows-x64-setup.exe"),
        ("linux", "x86_64", False, "linux-x64.AppImage"),
        ("linux", "aarch64", False, "linux-arm64.AppImage"),
        ("freebsd14", "amd64", False, None),
    ],
)
def test_package_suffix(system, machine, apple_silicon, suffix):
    assert updates.package_suffix(system, machine, apple_silicon=apple_silicon) == suffix


def _release(tag="v0.8.6", assets=("humble-bundle-keys-0.8.6-macos-arm64.dmg",), url=None):
    return lambda agent: {
        "tag_name": tag,
        "html_url": url or f"{updates.REPO_URL}/releases/tag/{tag}",
        "assets": [{"name": name} for name in assets],
    }


def test_check_finds_a_newer_release_and_the_file(monkeypatch):
    monkeypatch.setattr(updates, "package_suffix", lambda **kw: "macos-arm64.dmg")
    r = updates.check("0.8.5", frozen=True, fetch=_release())
    assert r["available"] is True
    assert r["latest"] == "0.8.6"
    assert r["file"] == "humble-bundle-keys-0.8.6-macos-arm64.dmg"
    assert r["url"] == f"{updates.REPO_URL}/releases/tag/v0.8.6"


def test_check_waits_for_this_computers_download(monkeypatch):
    monkeypatch.setattr(updates, "package_suffix", lambda **kw: "linux-arm64.AppImage")
    r = updates.check("0.8.5", frozen=True, fetch=_release())
    assert r["available"] is False and r["building"] is True and r["file"] is None
    level, text = words.update_text(r)
    assert level == "info" and "still being built" in text


def test_check_waits_while_only_the_pypi_files_are_up(monkeypatch):
    monkeypatch.setattr(updates, "package_suffix", lambda **kw: "macos-arm64.dmg")
    wheel_only = _release(assets=["humble_bundle_keys-0.8.6-py3-none-any.whl"])
    assert updates.check("0.8.5", frozen=True, fetch=wheel_only)["building"] is True


def test_pip_installs_hear_of_a_release_at_once():
    r = updates.check("0.8.5", frozen=False, fetch=_release(assets=[]))
    assert r["available"] is True and "building" not in r


def test_check_up_to_date_from_pip():
    r = updates.check("0.8.6", frozen=False, fetch=_release())
    assert r["available"] is False
    assert "pip install --upgrade" in r["pip"]


def test_check_only_links_to_this_repo():
    r = updates.check("0.8.5", frozen=False, fetch=_release(url="https://example.com/x"))
    assert r["url"] == updates.RELEASES_URL


def test_check_sends_a_plain_user_agent():
    seen = []

    def fetch(agent):
        seen.append(agent)
        return {"tag_name": "v0.8.5"}

    updates.check("0.8.5", frozen=False, fetch=fetch)
    assert seen == ["humble-bundle-keys/0.8.5"]


def test_check_when_github_is_unreachable():
    def fetch(agent):
        raise OSError("offline")

    r = updates.check("0.8.5", frozen=True, fetch=fetch)
    assert r["available"] is False and "GitHub" in r["error"]
    # The reader sees plain words; the exception goes to the log.
    assert "OSError" not in r["error"] and "OSError" in r["detail"]


@pytest.mark.parametrize(
    ("result", "level", "text"),
    [
        ({"available": True, "latest": "0.8.6", "file": "f.dmg"}, "success", "Download f.dmg"),
        ({"available": True, "latest": "0.8.6", "pip": "pip x"}, "success", "pip x"),
        ({"available": False, "latest": "0.8.5"}, "info", "up to date: 0.8.5"),
        ({"available": False, "error": "GitHub didn't answer."}, "warning", "Couldn't check"),
    ],
)
def test_update_text(result, level, text):
    got_level, got_text = words.update_text(result)
    assert got_level == level and text in got_text


def test_links_point_at_the_author_sponsors_and_consulting_pages():
    assert words.LINKS["author"] == "https://github.com/gfargo"
    assert words.LINKS["sponsor"] == "https://github.com/sponsors/gfargo"
    assert words.LINKS["hire"] == "https://griffen.codes/consulting"
    assert all(url.startswith("https://") for url in words.LINKS.values())


def test_problem_report_has_version_and_system_but_no_paths():
    body = words.problem_report_body("0.8.6", "macOS-15.5", "arm64", frozen=True)
    assert "App version: 0.8.6 (standalone app)" in body
    assert "System: macOS-15.5 (arm64)" in body
    assert "/Users/" not in body


# -- needs pywebview (not installed in CI) -----------------------------------


def test_menus_run_their_commands():
    pytest.importorskip("webview")
    from humble_bundle_keys.gui.menus import app_menus

    calls = []
    mac = app_menus(calls.append, "darwin")
    assert [m.title for m in mac] == ["__app__", "File", "Help"]
    titles = {getattr(i, "title", None): i for m in mac for i in m.items}
    titles["Check for Updates…"].function()
    titles["Sponsor on GitHub…"].function()
    titles["About Humble Bundle Keys"].function()
    assert calls == ["updates", "sponsor", "about"]
    # Off macOS there's no application menu, so Check for Updates is in Help.
    win = app_menus(calls.append, "win32")
    assert [m.title for m in win] == ["File", "Help"]
    assert "Check for Updates…" in [getattr(i, "title", None) for i in win[1].items]


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    opened = []
    monkeypatch.setattr(app.webbrowser, "open", opened.append)
    a = app.Api()
    a.opened = opened
    return a


def test_open_link_only_opens_named_links(api):
    assert api.open_link("sponsor")["ok"] is True
    assert api.open_link("https://evil.example")["ok"] is False
    assert api.opened == ["https://github.com/sponsors/gfargo"]


def test_report_problem_prefills_an_issue(api):
    api.report_problem()
    url = urlparse(api.opened[0])
    assert f"{url.scheme}://{url.netloc}{url.path}" == words.ISSUES_NEW_URL
    assert "App version:" in parse_qs(url.query)["body"][0]


def test_launch_check_runs_once_a_day_and_can_be_turned_off(api, monkeypatch):
    from humble_bundle_keys.gui import app

    calls = []

    def fake_check(current, **kw):
        calls.append(current)
        return {"available": False, "latest": current, "url": updates.RELEASES_URL}

    monkeypatch.setattr(app.updates, "check", fake_check)
    assert api.check_updates(manual=False).get("skipped") is None
    assert api.check_updates(manual=False)["skipped"] is True  # within a day
    assert api.check_updates(manual=True)["available"] is False  # the menu always checks
    api.set_auto_update_check(False)
    api._settings["update_checked_at"] = 0
    assert api.check_updates(manual=False)["skipped"] is True
    assert len(calls) == 2
