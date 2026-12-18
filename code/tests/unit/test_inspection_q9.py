"""Tests for `--q9` (Q8 and Q9 answers), using temporary CSV, sqlite and text fixtures."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest

from adpilot import inspection

HEADER = list(inspection.EXPECTED_REQUEST_COLUMNS)

GOLD_POOLING_TEXT = """Gold_Set versus simple pooling (fixture)

MATCH inclusive_as_of: 3/3   (best variant: cutoff=inclusive)
MATCH exclusive_as_of: 2/3   (best variant: cutoff=exclusive)
MATCH inclusive_as_of reference (rule=latest, no other switches): 1/3

8. PER-CASE STATUS
========================================================================
  case_01: inclusive=MATCH exclusive=MATCH | reference rule=latest: inclusive=MATCH exclusive=DIFF
  case_02: inclusive=MATCH exclusive=DIFF | reference rule=latest: inclusive=MATCH exclusive=DIFF
  case_03: inclusive=MATCH exclusive=MATCH | reference rule=latest: inclusive=MATCH exclusive=MATCH

9. DETAILS, EXCLUSIVE CUTOFF (cutoff=exclusive)
========================================================================
  case_01: MATCH (1 entries)
  case_02: DIFF (1 of 1 entries differ)
    ad_1 @ scope_1: secondary_status expected confirmed got pending
      delivery_1 (date 2026-02-20, outcomes [2026-02-27:18], secondary [2026-03-01:2/100])
  case_03: MATCH (1 entries)

10. DETAILS, INCLUSIVE CUTOFF, REFERENCE (cutoff=inclusive)
========================================================================
  case_01: MATCH (1 entries)
"""


def _row(case_id: str, **overrides: str) -> dict[str, str]:
    row = {
        "case_id": case_id,
        "campaign_id": "campaign_01",
        "question": f"Split the budget for {case_id}.",
        "as_of": "2026-03-01",
        "decision_deadline": "2026-03-04",
        "budget_usd": "100",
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


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)


def _make_dataset(
    root: Path,
    scored_ids: list[str],
    sample_ids: list[str],
    scope_case_ids: list[str | None],
) -> None:
    dataset = root.parent / "dataset"
    dataset.mkdir(parents=True)
    _write_csv(dataset / "marketing_requests.csv", [_row(item) for item in scored_ids])
    _write_csv(dataset / "sample_marketing_requests.csv", [_row(item) for item in sample_ids])
    conn = sqlite3.connect(dataset / "case_scopes.sqlite")
    conn.execute("CREATE TABLE case_scopes (scope_id TEXT PRIMARY KEY, case_id TEXT)")
    conn.executemany(
        "INSERT INTO case_scopes VALUES (?, ?)",
        [(f"scope_{index}", item) for index, item in enumerate(scope_case_ids)],
    )
    conn.commit()
    conn.close()
    briefs = dataset / "campaign_briefs"
    briefs.mkdir()
    (briefs / "one.md").write_text("# One\n- **Campaign ID** `campaign_01`\n", encoding="utf-8")


def _put_gold_pooling(root: Path, text: str) -> None:
    path = root / inspection.GOLD_POOLING_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_non_overlapping_ids_answer_no_and_write_both_files(tmp_path: Path) -> None:
    root = tmp_path / "code"
    _make_dataset(
        root,
        scored_ids=["case_10", "case_11", "case_13"],
        sample_ids=["case_01", "case_02", "case_12"],
        scope_case_ids=["case_10", "case_10", "case_01", "case_14", None],
    )
    _put_gold_pooling(root, GOLD_POOLING_TEXT)

    assert inspection.main(["--q9"], root=root) == 0

    report = (root / inspection.Q9_FILE).read_text(encoding="utf-8")
    assert "case_ids in both files (overlap): 0" in report
    assert "contiguous: no" in report  # scored 10, 11, 13 leave 12 unused
    assert "in neither set: 1" in report  # case_14 is in case_scopes only
    assert "rows with NULL case_id: 1" in report
    assert "sample case_ids inside the scored numeric range 10..13: 1" in report

    answers = (root / inspection.Q8_Q9_ANSWERS_FILE).read_text(encoding="utf-8")
    lines = answers.splitlines()
    assert [line for line in lines if line.startswith("Q8:")] == [lines[0]]
    assert [line for line in lines if line.startswith("Q9:")] == [lines[1]]
    assert lines[0].startswith("Q8: YES")
    assert "3/3" in lines[0] and "2/3" in lines[0]
    assert lines[1].startswith("Q9: NO")
    assert "case_02 as_of 2026-03-01" in answers  # the report on as_of explains the failure
    assert b"\r" not in (root / inspection.Q8_Q9_ANSWERS_FILE).read_bytes()


def test_overlapping_ids_are_counted_and_listed(tmp_path: Path) -> None:
    root = tmp_path / "code"
    _make_dataset(
        root,
        scored_ids=["case_10", "case_11", "case_12"],
        sample_ids=["case_01", "case_11", "case_12"],
        scope_case_ids=["case_11"],
    )
    _put_gold_pooling(root, GOLD_POOLING_TEXT)

    assert inspection.main(["--q9"], root=root) == 0

    report = (root / inspection.Q9_FILE).read_text(encoding="utf-8")
    assert "case_ids in both files (overlap): 2" in report
    assert "overlapping case_ids: case_11, case_12" in report
    assert "contiguous: yes" in report
    answers = (root / inspection.Q8_Q9_ANSWERS_FILE).read_text(encoding="utf-8").splitlines()
    assert answers[1].startswith("Q9: YES, 2 of the 3 sample case_ids")
    assert "case_11, case_12" in answers[1]


def test_missing_match_lines_fail_with_a_clear_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "code"
    _make_dataset(root, ["case_10"], ["case_01"], ["case_10"])
    _put_gold_pooling(root, "no match lines in this file\n")

    assert inspection.main(["--q9"], root=root) == 1

    assert "MATCH inclusive_as_of" in capsys.readouterr().err
    assert (root / inspection.Q9_FILE).is_file()
    assert not (root / inspection.Q8_Q9_ANSWERS_FILE).exists()


def test_missing_gold_pooling_file_fails_with_a_clear_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "code"
    _make_dataset(root, ["case_10"], ["case_01"], ["case_10"])

    assert inspection.main(["--q9"], root=root) == 1

    assert "--gold-pooling" in capsys.readouterr().err


def test_q8_answer_follows_the_counts() -> None:
    def evidence(inclusive: int, exclusive: int) -> inspection.Q8Evidence:
        return inspection.Q8Evidence(inclusive, exclusive, 37, (), (), 0)

    assert inspection.q8_answer_line(evidence(37, 33)).startswith("Q8: YES")
    assert inspection.q8_answer_line(evidence(30, 37)).startswith("Q8: NO")
    with pytest.raises(inspection.AnswerError):
        inspection.q8_answer_line(evidence(37, 37))


def test_parse_q8_evidence_reads_counts_failures_and_dates() -> None:
    evidence = inspection.parse_q8_evidence(GOLD_POOLING_TEXT)

    assert (evidence.inclusive_matched, evidence.exclusive_matched, evidence.total) == (3, 2, 3)
    assert evidence.exclusive_failures == ("case_02",)
    assert evidence.failure_report_dates == (("case_02", ("2026-03-01",)),)
    assert evidence.status_flips == 1


def test_analyze_q9_scope_levels() -> None:
    scored = [_row("case_5"), _row("case_6")]
    sample = [_row("case_1"), _row("case_6")]
    analysis = inspection.analyze_q9(scored, sample, ["case_5", "case_1", "case_9"], 2)

    assert analysis.overlap == ("case_6",)
    scopes = analysis.scopes
    assert scopes is not None
    assert scopes.in_scored == ("case_5",)
    assert scopes.in_sample == ("case_1",)
    assert scopes.in_both == ()
    assert scopes.in_neither == ("case_9",)
    assert scopes.scored_without_scopes == 1
    assert scopes.null_rows == 2
