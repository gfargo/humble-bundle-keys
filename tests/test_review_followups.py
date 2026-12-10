"""Caps, timeouts and file permissions from the 0.10.x review."""

from __future__ import annotations

import os
import stat

import pytest

from humble_bundle_keys import auth, choice, nextjs_choice
from humble_bundle_keys._browser_fetch import FETCH_SCRIPT
from humble_bundle_keys._orders_cache import OrderCache
from humble_bundle_keys.models import mask_key

posix_only = pytest.mark.skipif(os.name == "nt", reason="no POSIX mode bits on Windows")


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# -- keys in log lines -------------------------------------------------------

@pytest.mark.parametrize(
    ("key", "shown"), [("ABCDE-FGHIJ-KLMNO", "ABCDE…"), ("ABC", "…"), ("", "…")]
)
def test_mask_key_shows_too_little_to_redeem(key, shown):
    assert mask_key(key) == shown


# -- secrets on disk ---------------------------------------------------------

@posix_only
def test_a_saved_session_is_made_private(tmp_path):
    state = tmp_path / "storage_state.json"
    state.write_text("{}")
    state.chmod(0o644)  # how versions before 0.10.5 left it
    auth._make_private(state)
    assert _mode(state) == 0o600


@posix_only
def test_only_our_own_state_folder_is_locked_down(tmp_path, monkeypatch):
    ours = tmp_path / "ours"
    monkeypatch.setattr(auth, "DEFAULT_STATE_DIR", ours)
    auth._ensure_state_dir(ours / "storage_state.json")
    assert _mode(ours) == 0o700

    theirs = tmp_path / "theirs"
    theirs.mkdir(mode=0o755)
    auth._ensure_state_dir(theirs / "storage_state.json")
    assert _mode(theirs) == 0o755  # a --storage-state folder the user chose


@posix_only
def test_cached_orders_are_private(tmp_path):
    cache = OrderCache(cache_dir=tmp_path / "cache", ttl_s=3600, enabled=True)
    cache.put("abcDEF123ghi4567", {"tpkd_dict": {"all_tpks": []}})
    (written,) = (tmp_path / "cache").iterdir()
    assert _mode(written) == 0o600
    assert _mode(tmp_path / "cache") == 0o700


# -- requests that hang ------------------------------------------------------

def test_in_page_requests_abort_instead_of_hanging():
    assert "AbortSignal.timeout(timeoutMs" in FETCH_SCRIPT
    assert "AbortSignal.timeout(" in nextjs_choice._REPLAY_SEARCH_JS


# -- --max-claims ------------------------------------------------------------

def test_a_failed_claim_still_counts_toward_max_claims(monkeypatch):
    order = {"gamekey": "g"}
    tpks = [{"machine_name": f"game{i}"} for i in range(5)]
    monkeypatch.setattr(choice, "looks_like_choice_order", lambda o: True)
    monkeypatch.setattr(choice, "unclaimed_choice_tpks", lambda o: tpks)

    class Context:
        request = None

    claimer = choice.ChoiceClaimer(
        Context(), choice.ChoiceOptions(max_claims=2, polite_delay_s=0)
    )
    tried = []

    def claim_one(o, tpk):
        tried.append(tpk["machine_name"])
        # choosecontent used the slot, then redeemkey failed: no key.
        return choice._ClaimAttempt(
            title=tpk["machine_name"], short_id="s", keytype="k", keyindex=0,
            gamekey="g", success=False, error="redeemkey failed",
        )

    monkeypatch.setattr(claimer, "claim_one", claim_one)
    claimer._claim_all_inner([order])

    assert tried == ["game0", "game1"]


# -- --dry-run ---------------------------------------------------------------

def test_a_dry_run_leaves_saved_library_filters_alone(monkeypatch):
    seen = {}

    def list_month_items(context, slug, page=None, reset_filters=True):
        seen["reset_filters"] = reset_filters
        return []

    class Page:
        def close(self):
            pass

    class Context:
        def new_page(self):
            return Page()

    monkeypatch.setattr(nextjs_choice, "list_month_items", list_month_items)
    nextjs_choice.claim_month(Context(), "may-2025", dry_run=True)
    assert seen["reset_filters"] is False
