"""Tests for ID format derivation, primary-key facts and gold ID checks in the Inspection_Script."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from adpilot import inspection


def _make_dataset(folder: Path) -> None:
    conn = sqlite3.connect(folder / "scopes.sqlite")
    conn.executescript(
        """
        CREATE TABLE scopes (scope_id TEXT PRIMARY KEY NOT NULL, case_id TEXT);
        INSERT INTO scopes VALUES ('scope_1', 'case_01'), ('scope_22', 'case_01'),
            ('scope_110', NULL);
        """
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(folder / "reports.sqlite")
    conn.executescript(
        """
        CREATE TABLE reports (
            report_id TEXT NOT NULL, scope_id TEXT NOT NULL, reported_on TEXT NOT NULL,
            settles_on TEXT
        );
        INSERT INTO reports VALUES ('report_01', 'scope_1', '2026-01-05', NULL),
            ('report_02', 'scope_1', '2026-02-10', '2026-02-12');
        CREATE TABLE tests (
            comparison_id TEXT NOT NULL, arm_id TEXT NOT NULL,
            PRIMARY KEY (comparison_id, arm_id)
        );
        INSERT INTO tests VALUES ('ab-test_01', 'arm_01'), ('ab-test_01', 'arm_02');
        """
    )
    conn.commit()
    conn.close()
    (folder / "marketing_requests.csv").write_text(
        "case_id,campaign_id,as_of,decision_deadline\n"
        "case_01,campaign_1,2026-01-05,2026-01-07\n"
        "case_02,campaign_1,2026-03-01,2026-03-09\n",
        encoding="utf-8",
        newline="\n",
    )
    refs = [
        {"source_id": "scope_1", "detail": "x"},
        {"source_id": "scope_99", "detail": "x"},
        {"source_id": "ab-test_01", "detail": "x"},
        {"source_id": "case_02", "detail": "x"},
    ]
    gold = folder / "sample_output.csv"
    gold.write_text(
        "case_id,evidence_refs_json\ncase_01," + '"' + json.dumps(refs).replace('"', '""') + '"\n',
        encoding="utf-8",
        newline="\n",
    )


def _load(folder: Path) -> inspection.InspectionData:
    return inspection.load_inspection_data(folder)


def _column(data: inspection.InspectionData, label: str) -> inspection.TableColumn:
    return next(column for column in data.id_columns if column.label == label)


def test_id_shapes_replace_digit_runs() -> None:
    assert inspection.id_shape("scope_110") == "scope_N"
    assert inspection.id_shape("ad-limit_01") == "ad-limit_N"
    assert inspection.id_prefix("video-segment_05") == "video-segment"
    assert inspection.id_prefix("not an id") is None
    stats = inspection.format_stats(["case_01", "case_12", "case_9", "odd"])
    by_shape = {stat.shape: stat for stat in stats}
    assert by_shape["case_N"].count == 3
    assert (by_shape["case_N"].min_width, by_shape["case_N"].max_width) == (1, 2)
    assert (by_shape["case_N"].min_number, by_shape["case_N"].max_number) == (1, 12)
    assert by_shape["odd"].count == 1


def test_date_summary_reports_range_nulls_and_bad_values() -> None:
    summary = inspection.summarize_dates(
        ["2026-02-10", "2025-12-31", None, "2026-13-40", "10/02/2026"]
    )
    assert (summary.earliest, summary.latest) == ("2025-12-31", "2026-02-10")
    assert summary.nulls == 1
    assert summary.invalid_count == 2


def test_primary_key_facts_keep_declared_and_unique_separate(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    data = _load(tmp_path)
    scope = inspection.key_facts(_column(data, "scopes.scope_id"))
    assert scope.declared_single and scope.unique_non_null and scope.real_primary_key
    # Unique and non-null in every row, but the schema does not declare it.
    report = inspection.key_facts(_column(data, "reports.report_id"))
    assert not report.declared_single and report.unique_non_null and report.real_primary_key
    # Repeated values and a NULL: neither fact holds.
    case = inspection.key_facts(_column(data, "scopes.case_id"))
    assert not case.declared_single and not case.unique_non_null and not case.real_primary_key
    # Member of a declared composite key: not a key by itself.
    comparison = inspection.key_facts(_column(data, "tests.comparison_id"))
    assert comparison.declared_composite and not comparison.real_primary_key
    tests_table = next(table for table in data.tables if table.name == "tests")
    assert tests_table.composite_distinct == 2


def test_gold_ids_are_looked_up_in_the_owning_key_column(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    data = _load(tmp_path)
    gold = inspection.read_gold_refs(tmp_path / "sample_output.csv")
    assert len(gold.source_ids) == 4
    checks = {
        check.prefix: check for check in inspection.check_gold_ids(gold.source_ids, data.id_columns)
    }
    scope = checks["scope"].owners[0]
    assert scope.label == "scopes.scope_id"
    assert (scope.found, scope.not_found) == (1, ("scope_99",))
    assert "reports.scope_id" in checks["scope"].referenced_in
    # Composite key: comparison_id values are checked as distinct values.
    assert checks["ab-test"].owners[0].label == "tests.comparison_id"
    assert checks["ab-test"].owners[0].found == 1
    # case_NN is a key only in the request CSV, not in any sqlite table.
    assert [owner.label for owner in checks["case"].owners] == ["marketing_requests.csv.case_id"]
    assert checks["case"].owners[0].found == 1


def test_report_and_cli_write_lf_utf8_file_and_leave_dataset_alone(tmp_path: Path) -> None:
    root = tmp_path / "code"
    dataset = tmp_path / "dataset"
    root.mkdir()
    dataset.mkdir()
    _make_dataset(dataset)
    before = sorted((item.name, item.stat().st_size) for item in dataset.iterdir())
    assert inspection.main(["--ids-and-dates"], root=root) == 0
    after = sorted((item.name, item.stat().st_size) for item in dataset.iterdir())
    assert before == after
    raw = (root / inspection.IDS_AND_DATES_FILE).read_bytes()
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert "reports.reported_on: rows=2 null=0 earliest=2026-01-05 latest=2026-02-10" in text
    assert "marketing_requests.csv.as_of: rows=2" in text
    assert "scope_N x3" in text
