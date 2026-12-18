"""Tests for the request profiling of the Inspection_Script, using temporary CSV fixtures."""

from __future__ import annotations

import csv
from pathlib import Path

from adpilot import inspection

HEADER = list(inspection.EXPECTED_REQUEST_COLUMNS)


def _row(case_id: str, **overrides: str) -> dict[str, str]:
    row = {
        "case_id": case_id,
        "campaign_id": "campaign_1",
        "question": "Split the $100 across two markets.",
        "as_of": "2026-03-01",
        "decision_deadline": "2026-03-04",
        "budget_usd": "100.0",
        "objective": "cost_per_outcome",
        "success_event": "event_a",
        "outcome_value_usd": "",
        "incentive_cost_usd": "",
        "secondary_metric": "metric_a",
        "secondary_operator": "<=",
        "secondary_limit_pct": "8",
    }
    row.update(overrides)
    return row


def _write_csv(path: Path, rows: list[dict[str, str]], header: list[str] | None = None) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header or HEADER)
        writer.writeheader()
        writer.writerows(rows)


def _make_dataset(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _write_csv(
        folder / "marketing_requests.csv",
        [
            _row("case_01"),
            _row("case_02", budget_usd="", campaign_id="campaign_2"),
            _row("case_03", budget_usd="0", objective="net_value", outcome_value_usd="12.5"),
            _row("case_04", objective="net_value", decision_deadline="2026-02-27"),
            _row("case_05", budget_usd="75.5", incentive_cost_usd="3", secondary_limit_pct="7.5"),
        ],
    )
    _write_csv(
        folder / "sample_marketing_requests.csv",
        [
            _row(
                "case_01",
                question="A test needs at least $24 of media per arm plus a one-time $6 setup fee. "
                "The cap took effect on 2026-09-29 and a report lands Jun 8.",
                budget_usd="150",
            ),
            _row("case_636", question="Stress-test one more return. Gap of 3 percentage points."),
        ],
    )


def test_profile_counts_budgets_objectives_and_dates(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    _make_dataset(dataset)
    scored = inspection.load_request_table(dataset / "marketing_requests.csv", "scored")
    rows = scored.rows

    budget = inspection.profile_numbers(rows, "budget_usd")
    assert (budget.rows, budget.empty, budget.zeros, budget.non_integer) == (5, 1, 1, 1)
    assert (budget.minimum, budget.maximum) == (0.0, 100.0)

    objectives = inspection.column_counts(rows, "objective")
    assert objectives == {"cost_per_outcome": 3, "net_value": 2}

    dates = inspection.profile_dates(rows)
    assert dates.gaps == {3: 4, -2: 1}
    assert dates.deadline_before_as_of == (("case_04", "2026-03-01", "2026-02-27"),)

    text = "\n".join(inspection.format_presence_by_objective(rows))
    assert "net_value rows with an EMPTY outcome_value_usd (1): case_04" in text
    assert "rows with incentive_cost_usd set: 1" in text


def test_question_patterns_and_test_prices() -> None:
    question = (
        "A test needs at least $24 of media per arm plus a one-time $6 setup fee. "
        "The cap took effect on 2026-09-29 and a report lands Jun 8. Split the $150."
    )
    rows = [{"case_id": "case_01", "question": question, "budget_usd": "150"}]
    by_name = {result.name: result for result in inspection.scan_patterns(rows)}
    for name in (
        "test_or_experiment",
        "dollar_amount",
        "per_arm_or_block_price",
        "one_time_setup_fee",
        "iso_date",
        "month_name_date",
    ):
        assert by_name[name].requests == 1, name
    assert by_name["stress"].requests == 0
    assert by_name["dollar_amount"].matches == 3
    assert len(by_name["iso_date"].examples[0].snippet) <= inspection.SNIPPET_LIMIT + 6

    hits = inspection.find_test_prices(rows)
    assert [hit.amounts for hit in hits] == [(24.0, 6.0)]
    assert hits[0].case_id == "case_01"


def test_profile_report_covers_both_files_and_overlap(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    _make_dataset(dataset)
    (tmp_path / "dataset" / "before.txt").write_text("x", encoding="utf-8")
    before = sorted(p.name for p in dataset.iterdir())

    root = tmp_path / "code"
    root.mkdir()
    report = inspection.run_profile_requests(root)

    assert sorted(p.name for p in dataset.iterdir()) == before
    written = (root / inspection.REQUEST_PROFILE_FILE).read_bytes()
    assert written == report.encode("utf-8")
    assert b"\r" not in written
    assert "rows: 5" in report
    assert "rows: 2" in report
    assert "headers identical (same names in the same order): yes" in report
    assert "case_ids present in BOTH files (overlap): 1" in report
    assert "SAMPLE REQUESTS THAT GIVE TEST PRICES" in report
    assert "case_01 (budget 150; amounts $24, $6" in report


def test_missing_files_are_reported_not_fatal(tmp_path: Path) -> None:
    (tmp_path / "dataset").mkdir()
    root = tmp_path / "code"
    root.mkdir()
    report = inspection.run_profile_requests(root)
    assert "MISSING FILE: marketing_requests.csv" in report
    assert "MISSING FILE: sample_marketing_requests.csv" in report


def test_main_runs_profile_requests(tmp_path: Path) -> None:
    _make_dataset(tmp_path / "dataset")
    root = tmp_path / "code"
    root.mkdir()
    assert inspection.main(["--profile-requests"], root=root) == 0
    assert (root / inspection.REQUEST_PROFILE_FILE).is_file()
