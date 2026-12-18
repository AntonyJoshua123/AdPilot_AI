"""Tests for --misc-facts helpers (version groups, as_of selection, peer markers, language)."""

from __future__ import annotations

import sqlite3

from adpilot import inspection


def make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE outcome_reports (
            delivery_id TEXT, event TEXT, count INTEGER, reported_on TEXT, settles_on TEXT);
        INSERT INTO outcome_reports VALUES
          ('d1', 'e', NULL, '2026-01-02', '2026-01-05'),
          ('d1', 'e', 10, '2026-01-06', NULL),
          ('d1', 'e', 14, '2026-01-09', NULL),
          ('d2', 'e', 3, '2026-01-03', NULL);
        CREATE TABLE ads (ad_id TEXT, campaign_id TEXT, ad_source TEXT, brand TEXT);
        INSERT INTO ads VALUES ('a1', 'c1', 'campaign', 'X'), ('a2', 'c1', 'peer', 'Y');
        CREATE TABLE case_scopes (
            scope_id TEXT, case_id TEXT, eligible INTEGER, max_spend_usd REAL);
        INSERT INTO case_scopes VALUES
          ('s1', 'case_1', 1, 50.0), ('s2', NULL, NULL, NULL), ('s3', NULL, 1, NULL);
        CREATE TABLE delivery_report (delivery_id TEXT, scope_id TEXT, ad_id TEXT);
        INSERT INTO delivery_report VALUES ('d1', 's1', 'a1'), ('d2', 's2', 'a2');
        """
    )
    return conn


def test_version_groups_pattern_changes_and_as_of_selection() -> None:
    groups = inspection.load_version_groups(
        make_conn(), "outcome_reports", ["delivery_id", "event"], ["count"], "settles_on"
    )
    versions = groups[("d1", "e")]
    assert [v.reported_on for v in versions] == ["2026-01-02", "2026-01-06", "2026-01-09"]
    assert inspection.version_pattern(versions) == "PSS"
    assert inspection.settled_changes(versions) == [4.0]
    assert inspection.version_pattern(groups[("d2", "e")]) == "S"
    pending = inspection.select_as_of(versions, "2026-01-05")
    assert pending is not None and inspection.is_pending(pending)
    chosen = inspection.select_as_of(versions, "2026-01-06")  # inclusive of reported_on
    assert chosen is not None and chosen.values == (10,)
    assert inspection.select_as_of(versions, "2026-01-01") is None


def test_as_of_stats_counts_pending_and_later_restatement() -> None:
    groups = inspection.load_version_groups(
        make_conn(), "outcome_reports", ["delivery_id", "event"], ["count"], "settles_on"
    )
    stats = inspection.as_of_stats(
        groups,
        [("case_1", "2026-01-03"), ("case_1", "2026-01-07"), ("case_1", "2026-01-01")],
        {"case_1": ["d1"]},
    )
    assert stats.requests == 3
    assert (stats.pending, stats.settled, stats.not_yet_reported) == (1, 1, 1)
    assert stats.pending_then_settled_later == 1
    assert stats.settled_then_restated_later == 1
    assert stats.requests_with_pending == 1


def test_peer_marker_counts_on_fixture() -> None:
    counts = inspection.peer_marker_counts(make_conn())
    assert counts["ads_peer"] == 1 and counts["ads_campaign"] == 1
    assert counts["scopes_null_case"] == 2
    assert counts["scopes_null_case_eligible_not_null"] == 1  # s3 breaks the marker pattern
    assert counts["scopes_eligible_without_case"] == 1
    assert counts["deliveries_peer_in_null_case_scope"] == 1
    assert counts["deliveries_campaign_in_case_scope"] == 1
    assert counts["deliveries_peer_in_case_scope"] == 0
    assert counts["deliveries_campaign_in_null_case_scope"] == 0


def test_copy_language_guess_and_audience_match() -> None:
    assert inspection.guess_copy_language("Get the new app for your phone and save") == "en"
    assert inspection.guess_copy_language("Compra con tu familia para el verano") == "es"
    assert inspection.guess_copy_language("आपके लिए नया ऑफर") == "script:DEVANAGARI"
    assert inspection.guess_copy_language("Shop") == "unknown"
    assert inspection.primary_language("hi-IN") == "hi"
    assert inspection.copy_matches_audience("script:DEVANAGARI", "hi") is True
    assert inspection.copy_matches_audience("en", "ja") is False
    assert inspection.copy_matches_audience("unknown", "en") is None
