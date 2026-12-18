"""Round-trip the 37 Gold_Set rows through the output models and the CSV writer (task 2.11;
Requirement 3.9).

``dataset/sample_output.csv`` is read once, read-only, with ``read_plan_rows`` (PlanRow
models) and written with ``write_plan_rows`` into a temporary folder. Nothing is written
under ``dataset/``. The module fixture checks the file-level format of the written file
(exact header, UTF-8 without BOM, LF only, final LF, 37 records); the per-row test compares
every cell of one case:

- each ``_json`` cell has the same JSON content (numbers compared as ``Decimal``, so ``6.0``
  equals ``6``), with ``null``, booleans, numbers, and strings kept apart (``None`` never
  becomes ``0``, ``true`` never becomes ``1``), and the written cell is compact JSON;
- ``unallocated_budget_usd`` is equal as a ``Decimal``;
- ``case_id`` and ``rationale`` are equal strings.

A missing ``dataset/`` folder makes the test fail, never skip.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest

from adpilot.domain.outputs import JSON_COLUMNS, OUTPUT_COLUMNS
from adpilot.io.csv_writer import read_plan_rows, to_compact_json, write_plan_rows

# tests/gold/<this file> -> code/ -> repository root -> dataset/
DATASET = Path(__file__).resolve().parents[3] / "dataset"
GOLD_PATH = DATASET / "sample_output.csv"
GOLD_ROW_COUNT = 37
MISSING_GOLD = "<gold file missing>"


def _read_raw(path: Path) -> list[list[str]]:
    """Every CSV record of ``path`` (header first), read-only."""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def _gold_case_ids() -> list[str]:
    """Case IDs from the gold file at collection time. A missing file gives one sentinel
    case, so the run fails with a clear message instead of skipping."""
    if not GOLD_PATH.is_file():
        return [MISSING_GOLD]
    return [record[0] for record in _read_raw(GOLD_PATH)[1:]]


@dataclass(frozen=True)
class RoundTrip:
    original: dict[str, dict[str, str]]
    written: dict[str, dict[str, str]]
    written_path: Path


def _by_case(records: list[list[str]]) -> dict[str, dict[str, str]]:
    cells = {record[0]: dict(zip(OUTPUT_COLUMNS, record, strict=True)) for record in records}
    assert len(cells) == len(records), "duplicate case_id values"
    return cells


@pytest.fixture(scope="module")
def roundtrip(tmp_path_factory: pytest.TempPathFactory) -> RoundTrip:
    if not GOLD_PATH.is_file():
        pytest.fail(f"The Gold_Set file is missing: {GOLD_PATH}")

    original_records = _read_raw(GOLD_PATH)
    assert tuple(original_records[0]) == OUTPUT_COLUMNS
    assert len(original_records) - 1 == GOLD_ROW_COUNT

    rows = read_plan_rows(GOLD_PATH)
    assert len(rows) == GOLD_ROW_COUNT

    written_path = tmp_path_factory.mktemp("gold_roundtrip") / "output.csv"
    write_plan_rows(rows, written_path)

    data = written_path.read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf"), "the written file starts with a UTF-8 BOM"
    data.decode("utf-8")  # raises if the file is not valid UTF-8
    assert b"\r" not in data, "the written file contains a carriage return"
    assert data.endswith(b"\n"), "the written file does not end with LF"

    written_records = _read_raw(written_path)
    assert tuple(written_records[0]) == OUTPUT_COLUMNS
    assert len(written_records) - 1 == GOLD_ROW_COUNT
    assert [r[0] for r in written_records[1:]] == [r[0] for r in original_records[1:]]

    # Reading the written file back gives the same models.
    assert read_plan_rows(written_path) == rows

    return RoundTrip(
        original=_by_case(original_records[1:]),
        written=_by_case(written_records[1:]),
        written_path=written_path,
    )


def _assert_same_json(original: object, written: object, where: str) -> None:
    """Equal JSON content with JSON kinds kept apart (``bool``, ``null``, number, string,
    object, array). Numbers compare by value, so ``Decimal("6.0")`` equals ``6``."""

    def kind(value: object) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "bool"
        if isinstance(value, int | Decimal):
            return "number"
        if isinstance(value, str):
            return "string"
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        raise AssertionError(f"{where}: unexpected JSON value type {type(value).__name__}")

    original_kind, written_kind = kind(original), kind(written)
    assert original_kind == written_kind, (
        f"{where}: {original_kind} {original!r} became {written_kind} {written!r}"
    )
    if isinstance(original, dict):
        assert isinstance(written, dict)
        assert set(original) == set(written), (
            f"{where}: keys {sorted(original)} became {sorted(written)}"
        )
        for key in original:
            _assert_same_json(original[key], written[key], f"{where}.{key}")
    elif isinstance(original, list):
        assert isinstance(written, list)
        assert len(original) == len(written), (
            f"{where}: array length {len(original)} became {len(written)}"
        )
        for index, (a, b) in enumerate(zip(original, written, strict=True)):
            _assert_same_json(a, b, f"{where}[{index}]")
    else:
        assert original == written, f"{where}: {original!r} became {written!r}"


@pytest.mark.parametrize("case_id", _gold_case_ids())
def test_gold_row_roundtrips_with_identical_content(case_id: str, roundtrip: RoundTrip) -> None:
    assert case_id != MISSING_GOLD, f"The Gold_Set file is missing: {GOLD_PATH}"
    original = roundtrip.original[case_id]
    written = roundtrip.written[case_id]

    assert written["case_id"] == original["case_id"] == case_id
    assert written["rationale"] == original["rationale"]
    assert Decimal(written["unallocated_budget_usd"]) == Decimal(
        original["unallocated_budget_usd"]
    )

    for column in JSON_COLUMNS:
        original_value = json.loads(original[column], parse_float=Decimal)
        written_value = json.loads(written[column], parse_float=Decimal)
        assert original_value == written_value, f"{case_id}: {column} content differs"
        _assert_same_json(original_value, written_value, f"{case_id}.{column}")
        # Compact single-line JSON: re-emitting the parsed cell reproduces it exactly.
        assert "\n" not in written[column]
        assert to_compact_json(written_value) == written[column], (
            f"{case_id}: {column} is not compact JSON"
        )
