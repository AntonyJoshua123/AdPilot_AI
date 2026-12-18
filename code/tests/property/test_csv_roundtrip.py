"""Property tests for the plan row CSV round trip (task 2.8).

Feature: adpilot-campaign-agent, Property 1: Plan row CSV round trip.
**Validates: Requirements 3.9, 3.10**

For any valid list of PlanRow values with unique case IDs, writing them with the CSV_Writer
and reading the file back with the CSV reader produces rows equivalent to the originals, and
the number of parsed data records equals the number of rows written. The 37 Gold_Set rows are
a concrete instance (task 2.11); here the rows come from ``strategies.plan_row_lists``.

Rounding is not tested here: every generated amount already has at most two decimal places,
so ``round2`` leaves it unchanged and the round trip must be exact. Round-half-even
behaviour is Property 35 (``test_rounding_props.py``). No Dataset file is read.
"""

from __future__ import annotations

import csv
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from strategies import plan_row_lists

from adpilot.domain.outputs import OUTPUT_COLUMNS, PlanRow
from adpilot.io.csv_writer import CsvWriter, read_plan_rows, write_plan_rows

SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


@contextmanager
def output_path() -> Iterator[Path]:
    """A fresh ``output.csv`` path in a temporary folder (one per hypothesis example)."""
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder) / "output.csv"


# Feature: adpilot-campaign-agent, Property 1: Plan row CSV round trip
@SETTINGS
@given(rows=plan_row_lists())
def test_read_after_write_gives_back_the_rows(rows: list[PlanRow]) -> None:
    """**Validates: Requirements 3.9, 3.10**"""
    with output_path() as path:
        write_plan_rows(rows, path)
        read_back = read_plan_rows(path)
    assert read_back == rows
    assert [row.to_columns() for row in read_back] == [row.to_columns() for row in rows]


# Feature: adpilot-campaign-agent, Property 1: Plan row CSV round trip
@SETTINGS
@given(rows=plan_row_lists())
def test_file_has_header_then_one_record_per_row(rows: list[PlanRow]) -> None:
    """**Validates: Requirements 3.9, 3.10**"""
    with output_path() as path:
        CsvWriter().write(rows, path)
        with path.open("r", encoding="utf-8", newline="") as handle:
            records = list(csv.reader(handle))
    assert records[0] == list(OUTPUT_COLUMNS)
    data_records = records[1:]
    assert len(data_records) == len(rows)
    assert [record[0] for record in data_records] == [row.case_id for row in rows]
    assert all(len(record) == len(OUTPUT_COLUMNS) for record in data_records)


# Feature: adpilot-campaign-agent, Property 1: Plan row CSV round trip
@SETTINGS
@given(rows=plan_row_lists())
def test_write_read_write_gives_identical_bytes(rows: list[PlanRow]) -> None:
    """**Validates: Requirements 3.9, 3.10**"""
    with output_path() as first, output_path() as second:
        write_plan_rows(rows, first)
        write_plan_rows(read_plan_rows(first), second)
        assert second.read_bytes() == first.read_bytes()
