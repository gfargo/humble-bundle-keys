"""Is there a newer release? One request to GitHub, nothing installed.

The desktop builds aren't code-signed, so the app can't safely replace itself.
It says which version is out, names the file for this computer and links to
the release page; the reader downloads it.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import urllib.request
from collections.abc import Callable
from typing import Any

REPO_URL = "https://github.com/gfargo/humble-bundle-keys"
LATEST_API = "https://api.github.com/repos/gfargo/humble-bundle-keys/releases/latest"
RELEASES_URL = REPO_URL + "/releases/latest"
CHECK_EVERY_SECONDS = 24 * 60 * 60
TIMEOUT_SECONDS = 6


def parse_version(text: str) -> tuple[int, ...]:
    """'v0.8.5' -> (0, 8, 5). Anything after the numbers (rc1, .dev0) is ignored."""
    match = re.match(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def is_newer(latest: str, current: str) -> bool:
    new, now = parse_version(latest), parse_version(current)
    return bool(new) and bool(now) and new > now


def package_suffix(
    system: str | None = None, machine: str | None = None, *, apple_silicon: bool = False
) -> str | None:
    """The end of the release file name for this computer, or None if there isn't one.

    ``apple_silicon`` is True for an Intel build under Rosetta, which should
    move to the arm64 package rather than the x64 one it came from.
    """
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    arm = apple_silicon or machine in ("arm64", "aarch64")
    if system == "darwin":
        return "macos-arm64.dmg" if arm else "macos-x64.dmg"
    if system == "win32":
        return "windows-x64-setup.exe"
    if system.startswith("linux"):
        return "linux-arm64.AppImage" if arm else "linux-x64.AppImage"
    return None


def package_name(version: str, suffix: str | None) -> str | None:
    if not suffix:
        return None
    return f"humble-bundle-keys-{'.'.join(map(str, parse_version(version)))}-{suffix}"


def _fetch_latest(user_agent: str) -> dict[str, Any]:
    request = urllib.request.Request(
        LATEST_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": user_agent},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def check(
    current: str,
    *,
    frozen: bool,
    apple_silicon: bool = False,
    fetch: Callable[[str], dict[str, Any]] = _fetch_latest,
) -> dict[str, Any]:
    """Compare ``current`` with the latest GitHub release.

    Returns ``available`` (bool), ``latest`` (its version), ``url`` (the
    release page), ``file`` (the package for this computer, standalone app
    only) and ``pip`` (the upgrade command, for a pip install). On failure,
    ``error`` says why and ``available`` is False.

    The standalone app only counts a release as available once its package
    for this computer is attached. PyPI's files go up first and the desktop
    builds take a while longer, so for that stretch ``building`` is True.
    """
    try:
        release = fetch(f"humble-bundle-keys/{current}")
    except Exception as e:  # offline, rate limited, GitHub down
        return {
            "available": False,
            "error": "GitHub didn't answer. Check your internet connection and try again.",
            "detail": f"{type(e).__name__}: {e}",
        }
    tag = str(release.get("tag_name") or "")
    latest = ".".join(map(str, parse_version(tag)))
    if not latest:
        return {
            "available": False,
            "error": "GitHub's answer didn't name a version. Try again later.",
        }
    url = str(release.get("html_url") or RELEASES_URL)
    if not url.startswith(REPO_URL + "/"):
        url = RELEASES_URL
    result: dict[str, Any] = {
        "available": is_newer(latest, current),
        "latest": latest,
        "url": url,
    }
    if frozen:
        name = package_name(latest, package_suffix(apple_silicon=apple_silicon))
        assets = {a.get("name") for a in release.get("assets") or [] if isinstance(a, dict)}
        result["file"] = name if name and name in assets else None
        if result["available"] and name and not result["file"]:
            result["available"] = False
            result["building"] = True
    else:
        result["pip"] = "pip install --upgrade 'humble-bundle-keys[gui]'"
    return result
