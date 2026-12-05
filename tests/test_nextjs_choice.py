"""Tests for the Next.js library parsing in nextjs_choice.

The payload shapes mirror what /home/library and its content pages returned
in December 2026; the values are made up.
"""

from __future__ import annotations

import json

from humble_bundle_keys.nextjs_choice import (
    CONTENT_URL,
    _action_bodies,
    _flight_payload,
    _flight_rows,
    _walk,
    items_for_month,
    slug_to_display,
)


def _entry(eid, title, subtitle, *, key="", redeemed=None, expired=False, kind="steam"):
    return {
        "id": eid,
        "title": title,
        "subTitle": subtitle,
        "itemType": "content-entitlement",
        "type": kind,
        "collection": "content-entitlements",
        "entitlements": {
            "keys": [
                {
                    "id": eid,
                    "title": title,
                    "subTitle": subtitle,
                    "type": kind,
                    "redemptionData": {
                        "keyFormatted": key,
                        "externalOrderStatus": None,
                        "externalAccountName": None,
                    },
                    "redeemedAt": redeemed,
                    "unavailableAfter": "2027-03-03T18:00:00.000Z",
                    "expired": expired,
                    "redeemable": not expired,
                }
            ]
        },
        "choiceDate": "$undefined",
    }


def _action_response(results, page=1, total_pages=1):
    body = {
        "results": results,
        "bundlesCount": 0,
        "pagination": {"page": page, "totalDocs": len(results), "totalPages": total_pages},
        "success": True,
        "requestId": "4",
    }
    return '0:{"a":"$@1","f":"","b":"build"}\n1:' + json.dumps(body) + "\n"


def test_slug_to_display():
    assert slug_to_display("october-2026") == "October 2026"
    assert slug_to_display("  February-2026 ") == "February 2026"
    assert slug_to_display("humble-choice-2026") is None
    assert slug_to_display("octember-2026") is None


def test_action_bodies_reads_results_row():
    text = _action_response([_entry("a", "Game A", "March 2026 Humble Choice")], 2, 3)
    bodies = _action_bodies(text)
    assert len(bodies) == 1
    assert bodies[0]["pagination"] == {"page": 2, "totalDocs": 1, "totalPages": 3}


def test_action_bodies_ignores_other_rows():
    assert _action_bodies('0:{"a":1}\n2:["$","div",null,{}]\nnot a row\n') == []


def test_items_for_month_filters_dedupes_and_reads_keys():
    page1 = _action_bodies(_action_response([
        _entry("a", "Game A", "February 2026 Humble Choice",
               key="AAAAA-BBBBB-CCCCC", redeemed="2026-02-04T00:00:00.000Z"),
        _entry("b", "Game B", "February 2026 Humble Choice"),
        _entry("x", "Other", "January 2026 Humble Choice", key="XXXXX-XXXXX-XXXXX"),
    ], 1, 2))
    page2 = _action_bodies(_action_response([
        _entry("b", "Game B", "February 2026 Humble Choice"),  # repeated answer
        _entry("c", "Coupon", "February 2026 Humble Choice", expired=True, kind="generic"),
    ], 2, 2))

    items = items_for_month(page1 + page2, "February 2026")

    assert [i.entitlement_id for i in items] == ["a", "b", "c"]
    a, b, c = items
    assert a.key == "AAAAA-BBBBB-CCCCC"
    assert a.redeemed_at.startswith("2026-02-04")
    assert a.platform == "steam"
    assert a.url == CONTENT_URL + "a"
    assert b.key == "" and not b.expired
    assert c.expired and c.platform == "generic"


def test_items_for_month_skips_entries_without_keys():
    download_only = _entry("d", "Soundtrack", "May 2025 Humble Choice", kind="download_drm_free")
    download_only["entitlements"] = {"keys": [], "downloads": [{"id": "x"}]}
    bodies = [{"results": [
        {"id": "z", "title": "Bare", "subTitle": "May 2025 Humble Choice"},
        download_only,
        # The month's entitlement group has no subtitle and no keys.
        {"id": "g", "title": "May 2025 Humble Choice", "subTitle": None,
         "itemType": "entitlement-group", "entitlements": {"keys": [], "downloads": []}},
        _entry("k", "Keyed", "May 2025 Humble Choice"),
    ]}]
    assert [i.entitlement_id for i in items_for_month(bodies, "May 2025")] == ["k"]


def test_items_for_month_matches_every_era_and_nothing_else():
    bodies = [{"results": [
        _entry("c", "Choice game", "December 2019 Humble Choice"),
        _entry("m", "Monthly game", "December 2019 Humble Monthly"),
        _entry("o", "Old game", "December 2019 Monthly"),
        _entry("n", "Bundle game", "Humble December 2019 Bundle"),
        _entry("p", "Other month", "December 2018 Humble Monthly"),
        _entry("q", "Prefix trap", "December 2019 Humble Choice Bonus"),
    ]}]
    assert [i.entitlement_id for i in items_for_month(bodies, "December 2019")] == [
        "c", "m", "o",
    ]


def test_check_complete_warns_on_missing_entries(caplog):
    from humble_bundle_keys.nextjs_choice import _check_complete

    complete = [
        {"results": [{"id": "a"}, {"id": "b"}], "pagination": {"totalDocs": 3}},
        {"results": [{"id": "c"}], "pagination": {"totalDocs": 3}},
    ]
    _check_complete(complete, "May 2025")
    assert "some items may be missing" not in caplog.text

    shuffled = [
        {"results": [{"id": "a"}, {"id": "b"}], "pagination": {"totalDocs": 3}},
        {"results": [{"id": "b"}], "pagination": {"totalDocs": 3}},
    ]
    _check_complete(shuffled, "May 2025")
    assert "Read 2 of 3" in caplog.text


def test_content_page_flight_payload_yields_key():
    keys_row = {
        "entitlements": {
            "keys": [
                {
                    "title": "Game A",
                    "subTitle": "February 2026 Humble Choice",
                    "type": "steam",
                    "redemptionData": {"keyFormatted": "AAAAA-BBBBB-CCCCC"},
                    "redeemedAt": "2026-02-04T00:00:00.000Z",
                    "unavailableAfter": "$undefined",
                }
            ]
        }
    }
    text_chunk = "T body text é"
    flight = (
        '0:{"b":"build"}\n'
        f"1c:T{len(text_chunk.encode()):x},{text_chunk}"
        f'1f:["$","div",null,{json.dumps(keys_row)}]\n'
    )
    # Split across two pushes the way Next.js streams it.
    half = len(flight) // 2
    html = "".join(
        f"<script>self.__next_f.push([1,{json.dumps(part)}])</script>"
        for part in (flight[:half], flight[half:])
    )

    payload = _flight_payload(html)
    assert payload == flight

    rows = _flight_rows(payload)
    assert text_chunk in rows
    container = _walk(rows, lambda v: isinstance(v.get("entitlements"), dict))
    key = container["entitlements"]["keys"][0]
    assert key["redemptionData"]["keyFormatted"] == "AAAAA-BBBBB-CCCCC"
    assert key["unavailableAfter"] is None


def test_undefined_fields_read_as_empty():
    entry = _entry("u", "Game U", "May 2025 Humble Choice", redeemed="$undefined")
    entry["entitlements"]["keys"][0]["unavailableAfter"] = "$undefined"
    (item,) = items_for_month([{"results": [entry]}], "May 2025")
    assert item.redeemed_at == "" and item.deadline == ""


def test_login_wait_accepts_any_store_page():
    from humble_bundle_keys.auth import _looks_signed_in

    assert _looks_signed_in("https://www.humblebundle.com/")
    assert _looks_signed_in("https://www.humblebundle.com/home/library")
    assert not _looks_signed_in("https://www.humblebundle.com/login?goto=/home/keys")
    assert not _looks_signed_in("https://auth.humblebundle.com/login?flow=abc")
    assert not _looks_signed_in("https://auth.humblebundle.com/self-service/x?return_to=https://www.humblebundle.com/")
