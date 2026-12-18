"""Tests for the throwaway --caps analysis: cap comparison helpers on small temporary fixtures."""
from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from adpilot import inspection

D = Decimal


def limit(
    limit_id: str,
    max_spend: str | None,
    effective_on: str,
    reported_on: str,
    remaining: int | None = None,
) -> inspection.LimitRow:
    return inspection.LimitRow(
        limit_id, "s1", "a1", None if max_spend is None else D(max_spend), remaining,
        effective_on, reported_on, "x",
    )


def test_select_limit_ignores_rows_not_yet_published_or_in_force() -> None:
    rows = [
        limit("l1", "125", "2026-10-01", "2026-10-01"),
        limit("l2", "0", "2026-10-06", "2026-10-06"),
        limit("l3", "125", "2026-10-11", "2026-10-07"),  # published 10-07, in force 10-11
    ]
    both_effective = 2
    reported_only = 0
    assert inspection.select_limit(rows, "2026-10-08", both_effective) == rows[1]
    assert inspection.select_limit(rows, "2026-10-08", reported_only) == rows[2]
    assert inspection.select_limit(rows, "2026-10-06", both_effective) == rows[1]  # inclusive
    assert inspection.select_limit(rows, "2026-09-30", both_effective) is None


def test_binding_labels_and_prediction() -> None:
    assert inspection.binding_labels(D(75), D(75), D(75), None, D(200)) == ("scope cap",)
    assert inspection.binding_labels(D(45), D(75), D(45), None, D(100)) == (
        "scope cap left after earlier ads",
    )
    assert inspection.binding_labels(D(30), D(75), D(75), D(30), D(100)) == ("ad limit",)
    assert inspection.binding_labels(D(50), D(89), D(89), None, D(50)) == ("budget remainder",)
    assert inspection.binding_labels(D(10), D(89), D(89), D(40), D(50)) == ("below every cap",)
    assert inspection.predict_allocation(D(45), D(30), D(100)) == D(30)
    assert inspection.predict_allocation(None, None, D(20)) == D(20)
    assert inspection.predict_allocation(D(5), None, D(-3)) == D(0)


def test_check_case_takes_scope_total_across_ads_and_budget_in_order() -> None:
    scopes = {
        "s1": inspection.CapScope("s1", "c", 1, D(75)),
        "s2": inspection.CapScope("s2", "c", 1, D(95)),
    }
    limits = {("s1", "a1"): [limit("l1", "30", "2026-01-01", "2026-01-01")]}
    allocs = [
        inspection.CapAlloc("c", 0, "a1", "s1", D(30)),
        inspection.CapAlloc("c", 1, "a2", "s1", D(45)),
        inspection.CapAlloc("c", 2, "a2", "s2", D(55)),
    ]
    checks = inspection.check_case(allocs, scopes, limits, "2026-01-01", D(130))
    assert [c.predicted for c in checks] == [D(30), D(45), D(55)]
    assert [c.labels for c in checks][2] == ("budget remainder",)
    assert checks[1].scope_left == D(45)


def test_reason_helpers() -> None:
    assert inspection.reason_pattern("Cleared up to $55.50 of 12 units") == (
        "Cleared up to $N of N units"
    )
    assert inspection.classify_reason("The creative names the other market's parlour.") == (
        "closed route"
    )
    assert inspection.classify_reason("Provisional clearance before the placement review.") == (
        "superseded or provisional"
    )
    assert inspection.classify_reason("Current approved ceiling for this delivery line.") == (
        "spend cap"
    )


def test_loaders_and_gold_parser_read_small_fixtures(tmp_path: Path) -> None:
    scopes_db = tmp_path / "case_scopes.sqlite"
    with sqlite3.connect(scopes_db) as conn:
        conn.execute(
            "CREATE TABLE case_scopes (scope_id TEXT, case_id TEXT, eligible INTEGER, "
            "max_spend_usd REAL)"
        )
        conn.execute("INSERT INTO case_scopes VALUES ('s1','c1',1,70.0),('s2',NULL,NULL,NULL)")
    limits_db = tmp_path / "ad_limits.sqlite"
    with sqlite3.connect(limits_db) as conn:
        conn.execute(
            "CREATE TABLE ad_limits (limit_id TEXT, scope_id TEXT, ad_id TEXT, "
            "max_spend_usd REAL, remaining_capacity INTEGER, effective_on TEXT, "
            "reported_on TEXT, reason TEXT)"
        )
        conn.execute("INSERT INTO ad_limits VALUES ('l1','s1','a1',55.0,12,'d','d','r')")
    scopes = inspection.load_cap_scopes(scopes_db)
    assert scopes["s1"].cap == D("70.0") and scopes["s1"].eligible == 1
    assert scopes["s2"].case_id is None and scopes["s2"].cap is None
    loaded = inspection.load_ad_limits(limits_db)
    assert (loaded[0].max_spend, loaded[0].remaining) == (D("55.0"), 12)
    allocations = json.dumps(
        [{"ad_variant_id": "a1", "scope": {"scope_id": "s1"}, "allocation_usd": 55}]
    )
    parsed, unallocated = inspection.parse_gold_allocations(
        [{"case_id": "c1", "allocations_json": allocations, "unallocated_budget_usd": "15"}]
    )
    assert parsed["c1"][0].amount == D(55) and unallocated["c1"] == D(15)


def test_caps_section_is_kept_beside_q10_section(tmp_path: Path) -> None:
    path = tmp_path / "q10_caps.txt"
    inspection.write_section(path, inspection.Q10_SECTION, ["q10 body"])
    text = inspection.write_section(path, inspection.CAPS_SECTION, ["caps body"])
    assert text == "== Q10 ==\nq10 body\n\n== CAPS ==\ncaps body\n"
    again = inspection.write_section(path, inspection.Q10_SECTION, ["new q10"])
    assert "caps body" in again and "new q10" in again
