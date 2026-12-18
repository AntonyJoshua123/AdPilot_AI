"""Tests for the throwaway `--gold-pooling` analysis, using small temporary fixtures."""

from __future__ import annotations

import csv
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from adpilot import inspection
from adpilot.inspection import (
    DeliveryEvidence,
    PoolRequest,
    PoolVariant,
    ReportVersion,
    compute_pooled,
    pick_versions,
    pool_versions,
)

AS_OF = "2026-06-05"


def _version(reported_on: str, numerator: int | None, denominator: int | None = None) -> (
    ReportVersion
):
    settles = None if numerator is not None else "2026-06-08"
    return ReportVersion(reported_on, numerator, denominator, settles)


def _request(
    objective: str = "cost_per_outcome",
    operator: str = "<=",
    limit: str = "10",
    outcome_value: str | None = None,
) -> PoolRequest:
    return PoolRequest(
        case_id="case_01",
        campaign_id="campaign_01",
        as_of=AS_OF,
        objective=objective,
        success_event="event_x",
        outcome_value=None if outcome_value is None else Decimal(outcome_value),
        incentive_cost=None,
        secondary_metric="metric_x",
        secondary_operator=operator,
        secondary_limit=Decimal(limit),
    )


def _delivery(
    spend: str,
    outcomes: list[ReportVersion],
    secondaries: list[ReportVersion],
    delivery_id: str = "delivery_01",
) -> DeliveryEvidence:
    return DeliveryEvidence(
        delivery_id=delivery_id,
        delivery_date="2026-05-26",
        spend=Decimal(spend),
        outcomes=tuple(outcomes),
        secondaries=tuple(secondaries),
        window_days=7,
        other_stage_rows=0,
    )


def test_cutoff_counts_report_on_as_of_only_when_inclusive() -> None:
    versions = [_version(AS_OF, 3, 25)]
    assert pick_versions(versions, AS_OF, True, "latest")[1] == "ok"
    assert pick_versions(versions, AS_OF, False, "latest") == ((), "missing")


def test_latest_replaces_but_sum_all_double_counts_snapshots() -> None:
    versions = [_version("2026-06-01", 10, 20), _version("2026-06-03", 12, 20)]
    latest = pool_versions([versions], AS_OF, True, "latest")
    summed = pool_versions([versions], AS_OF, True, "sum_all")
    assert (latest.numerator, latest.denominator) == (12, 20)
    assert (summed.numerator, summed.denominator) == (22, 40)


def test_null_latest_snapshot_is_pending_even_when_an_earlier_one_is_settled() -> None:
    versions = [_version("2026-06-01", 10, 20), _version(AS_OF, None, 20)]
    assert pool_versions([versions], AS_OF, True, "latest").pending == 1
    # The settled version published after as_of must not leak in.
    later = [*versions, _version("2026-06-08", 11, 20)]
    assert pool_versions([later], AS_OF, True, "latest").pending == 1
    assert pool_versions([later], AS_OF, True, "latest_settled").pending == 0


def test_primary_formulas_by_objective() -> None:
    cost = _delivery("62.0", [_version("2026-06-01", 13)], [_version("2026-06-03", 1, 14)])
    variant = PoolVariant(True, "latest", False, False, "half_even")
    got = compute_pooled([cost], _request(), variant)
    assert got.primary_value == Decimal("4.77")
    assert got.secondary_value == Decimal("7.14")
    most = compute_pooled([cost], _request("max_confirmed_outcomes"), variant)
    assert most.primary_value == Decimal(13)
    net = compute_pooled([cost], _request("net_value", outcome_value="26"), variant)
    assert net.primary_value == Decimal(13 * 26 - 62)


def test_half_cent_tie_depends_on_rounding_mode() -> None:
    tie = _delivery("82.0", [_version("2026-06-01", 16)], [_version("2026-06-03", 0, 17)])
    up = compute_pooled([tie], _request(), PoolVariant(True, "latest", False, False, "half_up"))
    even = compute_pooled(
        [tie], _request(), PoolVariant(True, "latest", False, False, "half_even")
    )
    assert up.primary_value == Decimal("5.13")
    assert even.primary_value == Decimal("5.12")


def test_value_exactly_at_the_limit_meets_both_operators() -> None:
    row = _delivery("10.0", [_version("2026-06-01", 2)], [_version("2026-06-03", 1, 10)])
    variant = PoolVariant(True, "latest", False, False, "half_even")
    assert compute_pooled([row], _request(operator="<=", limit="10"), variant).secondary_meets
    assert compute_pooled([row], _request(operator=">=", limit="10"), variant).secondary_meets
    assert compute_pooled([row], _request(operator="<=", limit="9"), variant).secondary_meets is (
        False
    )


def _write_db(path: Path, script: str) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(script)
    conn.commit()
    conn.close()


def _make_dataset(folder: Path) -> None:
    folder.mkdir(parents=True)
    _write_db(
        folder / "delivery_report.sqlite",
        """
        CREATE TABLE delivery_report (delivery_id TEXT PRIMARY KEY, scope_id TEXT,
            delivery_date TEXT, spend_usd REAL, ad_id TEXT);
        INSERT INTO delivery_report VALUES
            ('delivery_01', 'scope_1', '2026-05-26', 72.0, 'ad_1'),
            ('delivery_02', 'scope_1', '2026-05-26', 72.0, 'ad_2');
        """,
    )
    _write_db(
        folder / "outcome_reports.sqlite",
        """
        CREATE TABLE outcome_reports (report_id TEXT PRIMARY KEY, delivery_id TEXT, event TEXT,
            stage TEXT, count INTEGER, reported_on TEXT, settles_on TEXT);
        INSERT INTO outcome_reports VALUES
            ('o1', 'delivery_01', 'event_x', 'outcome', 12, '2026-05-29', NULL),
            ('o2', 'delivery_02', 'event_x', 'outcome', 8, '2026-05-29', NULL),
            ('o3', 'delivery_02', 'event_x', 'funnel', 99, '2026-05-29', NULL);
        """,
    )
    _write_db(
        folder / "secondary_reports.sqlite",
        """
        CREATE TABLE secondary_reports (report_id TEXT PRIMARY KEY, delivery_id TEXT, metric TEXT,
            numerator INTEGER, denominator INTEGER, window_days INTEGER, reported_on TEXT,
            settles_on TEXT);
        INSERT INTO secondary_reports VALUES
            ('s1', 'delivery_01', 'metric_x', 3, 25, 7, '2026-06-05', NULL),
            ('s2', 'delivery_02', 'metric_x', NULL, 25, 7, '2026-06-05', '2026-06-08'),
            ('s3', 'delivery_02', 'metric_x', 1, 25, 7, '2026-06-08', NULL);
        """,
    )
    _write_db(
        folder / "case_scopes.sqlite",
        """
        CREATE TABLE case_scopes (scope_id TEXT PRIMARY KEY, case_id TEXT, eligible INTEGER);
        INSERT INTO case_scopes VALUES ('scope_1', 'case_01', 1), ('scope_2', 'case_01', 0);
        """,
    )
    _write_db(
        folder / "ads.sqlite",
        """
        CREATE TABLE ads (ad_id TEXT PRIMARY KEY, campaign_id TEXT, ad_source TEXT);
        INSERT INTO ads VALUES ('ad_1', 'campaign_01', 'campaign'),
            ('ad_2', 'campaign_01', 'campaign');
        """,
    )
    metrics = [
        {
            "ad_variant_id": "ad_1",
            "scope": {"scope_id": "scope_1"},
            "spend_usd": 72.0,
            "qualifying_outcomes": 12,
            "primary": {"name": "cost_per_outcome", "value": 6.0, "status": "confirmed"},
            "secondary": {
                "name": "metric_x",
                "value": 12.0,
                "status": "confirmed",
                "operator": "<=",
                "limit": 10.0,
                "meets_limit": False,
            },
        },
        {
            "ad_variant_id": "ad_2",
            "scope": {"scope_id": "scope_1"},
            "primary": {"name": "cost_per_outcome", "value": 9.0, "status": "confirmed"},
            "secondary": {
                "name": "metric_x",
                "value": None,
                "status": "pending",
                "operator": "<=",
                "limit": 10.0,
                "meets_limit": None,
            },
        },
    ]
    with (folder / "sample_output.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["case_id", "decision_metrics_json"])
        writer.writerow(["case_01", json.dumps(metrics)])
    header = [
        "case_id",
        "campaign_id",
        "as_of",
        "objective",
        "success_event",
        "outcome_value_usd",
        "incentive_cost_usd",
        "secondary_metric",
        "secondary_operator",
        "secondary_limit_pct",
    ]
    row = ["case_01", "campaign_01", AS_OF, "cost_per_outcome", "event_x", "", "", "metric_x"]
    row += ["<=", "10.0"]
    with (folder / "sample_marketing_requests.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerow(row)


def test_run_gold_pooling_reports_both_cutoffs_and_writes_lf_file(tmp_path: Path) -> None:
    _make_dataset(tmp_path / "dataset")
    root = tmp_path / "code"
    root.mkdir()
    report = inspection.run_gold_pooling(root)
    assert "MATCH inclusive_as_of: 1/1" in report
    assert "MATCH exclusive_as_of: 0/1" in report
    written = (root / inspection.GOLD_POOLING_FILE).read_bytes()
    assert b"\r" not in written
    assert written.decode("utf-8") == report


def test_main_option_exits_zero_and_prints_match_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_dataset(tmp_path / "dataset")
    root = tmp_path / "code"
    root.mkdir()
    assert inspection.main(["--gold-pooling"], root=root) == 0
    captured = capsys.readouterr()
    assert "MATCH inclusive_as_of: 1/1" in captured.out
