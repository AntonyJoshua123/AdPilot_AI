"""Unit tests for the CSV writer and reader (task 2.7; Requirements 3.1-3.5, 3.10, 5.11).

All rows are synthetic. ``dataset/output.csv`` is opened read-only to compare its header.
The 37-row Gold_Set round trip is task 2.11 and the property tests are tasks 2.8-2.10/2.16.
"""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import adpilot.io.csv_writer as csv_writer_module
from adpilot.domain.outputs import JSON_COLUMNS, OUTPUT_COLUMNS, PlanRow, ProposedComparison
from adpilot.domain.rounding import round2
from adpilot.io.csv_writer import (
    CsvWriter,
    format_number,
    read_plan_rows,
    to_compact_json,
    write_plan_rows,
)

# tests/unit/<this file> -> code/ -> repository root -> dataset/
DATASET = Path(__file__).resolve().parents[3] / "dataset"

HEADER_LINE = (
    "case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,"
    "creative_recommendations_json,comparisons_json,evidence_refs_json,rationale"
)


def metric(
    *,
    primary_value: Decimal | None,
    primary_status: str,
    secondary_value: Decimal | None,
    secondary_status: str,
    meets_limit: bool | None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "ad_variant_id": "ad_901",
        "scope": {"scope_id": "scope_901"},
        **extra,
        "primary": {
            "name": "cost_per_outcome",
            "value": primary_value,
            "unit": "USD",
            "status": primary_status,
        },
        "secondary": {
            "name": "synthetic_rate",
            "value": secondary_value,
            "unit": "percent",
            "status": secondary_status,
            "operator": "<=",
            "limit": Decimal("10"),
            "meets_limit": meets_limit,
        },
    }


def full_row(case_id: str = "case_901") -> PlanRow:
    """A row that uses every formatting rule once."""
    return PlanRow.model_validate(
        {
            "case_id": case_id,
            "allocations": [
                {
                    "ad_variant_id": "ad_901",
                    "scope": {"scope_id": "scope_901"},
                    "allocation_usd": Decimal("55"),
                },
                {
                    "ad_variant_id": "ad_902",
                    "scope": {"scope_id": "scope_902"},
                    "allocation_usd": Decimal("110.0"),
                },
            ],
            "unallocated_budget_usd": Decimal("15"),
            "decision_metrics": [
                metric(
                    primary_value=Decimal("6.0"),
                    primary_status="confirmed",
                    secondary_value=Decimal("3.333333"),
                    secondary_status="confirmed",
                    meets_limit=True,
                    spend_usd=Decimal("120.0"),
                    qualifying_outcomes=20,
                ),
                metric(
                    primary_value=Decimal("5.125"),
                    primary_status="confirmed",
                    secondary_value=Decimal("0"),
                    secondary_status="confirmed",
                    meets_limit=True,
                ),
                metric(
                    primary_value=Decimal("9.875"),
                    primary_status="confirmed",
                    secondary_value=None,
                    secondary_status="pending",
                    meets_limit=None,
                ),
            ],
            "creative_recommendations": [
                {
                    "ad_variant_id": None,
                    "element": "opening scene",
                    "proposed_change": 'Show the "café" sign, then the offer, at 0:02',
                },
            ],
            "comparisons": [
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "arms": ["arm_a", "arm_b"],
                    "varied": ["opening scene"],
                    "held_fixed": ["copy", "CTA"],
                    "estimated_cost_usd": Decimal("40"),
                    "available_for_test_usd": Decimal("-2.675"),
                    "fits_budget": False,
                    "decision_rule": "Switch if cost falls, rate stays <= 10%.",
                },
            ],
            "evidence_refs": [],
            "rationale": 'Funds ad_901, keeps "15" back; rate, cost, and budget checked.',
        }
    )


def write_and_read_raw(tmp_path: Path, rows: list[PlanRow]) -> tuple[bytes, list[list[str]]]:
    path = tmp_path / "output.csv"
    write_plan_rows(rows, path)
    raw = path.read_bytes()
    records = list(csv.reader(io.StringIO(raw.decode("utf-8"), newline="")))
    return raw, records


def cells(record: list[str]) -> dict[str, str]:
    return dict(zip(OUTPUT_COLUMNS, record, strict=True))


# --------------------------------------------------------------------------- header and file


def test_header_matches_the_contract_and_the_kickoff_template() -> None:
    assert ",".join(OUTPUT_COLUMNS) == HEADER_LINE
    assert CsvWriter.HEADER == OUTPUT_COLUMNS
    template = (DATASET / "output.csv").read_bytes().decode("utf-8")
    assert template.splitlines()[0] == HEADER_LINE


def test_file_is_utf8_lf_only_no_bom_with_exact_header(tmp_path: Path) -> None:
    raw, _ = write_and_read_raw(tmp_path, [full_row()])
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert text.startswith(HEADER_LINE + "\n")
    assert text.endswith("\n")
    assert "café" in text  # non-ASCII kept as is, not \u-escaped


def test_one_record_per_row(tmp_path: Path) -> None:
    rows = [full_row("case_901"), full_row("case_902"), full_row("case_903")]
    raw, records = write_and_read_raw(tmp_path, rows)
    assert records[0] == list(OUTPUT_COLUMNS)
    assert [record[0] for record in records[1:]] == ["case_901", "case_902", "case_903"]
    assert raw.count(b"\n") == 4


def test_duplicate_case_ids_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate case_id"):
        write_plan_rows([full_row("case_901"), full_row("case_901")], tmp_path / "o.csv")


# --------------------------------------------------------------------------- JSON cells


def test_json_cells_are_compact_single_line_and_empty_is_brackets(tmp_path: Path) -> None:
    _, records = write_and_read_raw(tmp_path, [full_row()])
    row = cells(records[1])
    for column in JSON_COLUMNS:
        cell = row[column]
        assert "\n" not in cell
        parsed = json.loads(cell, parse_float=Decimal)
        assert isinstance(parsed, list)
        # identical to the standard library's compact form of the same content
        assert cell == json.dumps(json.loads(cell), separators=(",", ":"), ensure_ascii=False)
    assert row["evidence_refs_json"] == "[]"


def test_pending_is_null_and_measured_zero_is_0(tmp_path: Path) -> None:
    _, records = write_and_read_raw(tmp_path, [full_row()])
    metrics = cells(records[1])["decision_metrics_json"]
    assert '"value":null,"unit":"percent","status":"pending"' in metrics
    assert '"meets_limit":null' in metrics
    assert '"value":0,"unit":"percent","status":"confirmed"' in metrics
    # a creative with no base variant keeps its required null; absent optionals stay absent
    creative = json.loads(cells(records[1])["creative_recommendations_json"])
    assert creative[0]["ad_variant_id"] is None
    assert "reason" not in creative[0]


def test_whole_dollars_are_integers_and_other_amounts_use_round2(tmp_path: Path) -> None:
    _, records = write_and_read_raw(tmp_path, [full_row()])
    row = cells(records[1])
    assert row["unallocated_budget_usd"] == "15"
    assert '"allocation_usd":55}' in row["allocations_json"]
    assert '"allocation_usd":110}' in row["allocations_json"]
    metrics = row["decision_metrics_json"]
    assert '"spend_usd":120,"qualifying_outcomes":20' in metrics
    assert '"value":6,"unit":"USD"' in metrics
    assert '"limit":10,' in metrics
    assert '"value":3.33,' in metrics
    assert '"value":5.12,' in metrics  # 5.125 half-even
    assert '"value":9.88,' in metrics  # 9.875 half-even
    comparisons = row["comparisons_json"]
    assert '"estimated_cost_usd":40,' in comparisons
    assert '"available_for_test_usd":-2.68,' in comparisons
    assert '"fits_budget":false,' in comparisons


def test_numbers_are_json_numbers_not_strings(tmp_path: Path) -> None:
    _, records = write_and_read_raw(tmp_path, [full_row()])
    row = cells(records[1])
    allocation = json.loads(row["allocations_json"], parse_float=Decimal)[0]
    assert allocation["allocation_usd"] == 55 and isinstance(allocation["allocation_usd"], int)
    metric0 = json.loads(row["decision_metrics_json"], parse_float=Decimal)[0]
    assert metric0["secondary"]["value"] == Decimal("3.33")
    assert isinstance(metric0["secondary"]["value"], Decimal)
    assert isinstance(metric0["secondary"]["meets_limit"], bool)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("15"), "15"),
        (Decimal("6.0"), "6"),
        (Decimal("0.00"), "0"),
        (Decimal("-0"), "0"),
        (Decimal("1E+2"), "100"),
        (Decimal("4.5"), "4.50"),
        (Decimal("6.004"), "6.00"),
        (Decimal("5.125"), "5.12"),
        (Decimal("9.875"), "9.88"),
        (Decimal("-0.001"), "0.00"),
        (Decimal("1.23E-7"), "0.00"),
        (20, "20"),
    ],
)
def test_format_number(value: Decimal | int, text: str) -> None:
    assert format_number(value) == text
    assert "E" not in text and "e" not in text


def test_non_whole_text_equals_str_of_round2() -> None:
    for raw in ("3.333333", "4.5", "6.004", "2.675", "-2.675", "0.015"):
        assert format_number(Decimal(raw)) == str(round2(Decimal(raw)))


@pytest.mark.parametrize("bad", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_non_finite_numbers_are_rejected(bad: Decimal) -> None:
    with pytest.raises(ValueError):
        format_number(bad)


def test_floats_and_unknown_types_are_rejected() -> None:
    with pytest.raises(TypeError):
        to_compact_json([{"x": 1.5}])
    with pytest.raises(TypeError):
        to_compact_json({1: "a"})
    with pytest.raises(TypeError):
        format_number(True)


def test_to_compact_json_keeps_null_and_booleans() -> None:
    value = [{"a": None, "b": True, "c": False, "d": 'x,"y"', "e": [], "f": {}}]
    assert to_compact_json(value) == '[{"a":null,"b":true,"c":false,"d":"x,\\"y\\"","e":[],"f":{}}]'


def test_writer_has_no_rounding_code_of_its_own() -> None:
    source = Path(csv_writer_module.__file__).read_text(encoding="utf-8")
    assert "quantize" not in source
    assert "ROUND_" not in source
    assert "from adpilot.domain.rounding import round2" in source


# --------------------------------------------------------------------------- rationale


def test_rationale_with_comma_quote_and_newline_stays_one_record(tmp_path: Path) -> None:
    base = full_row()
    rationale = 'First line, with "quotes".\nSecond line.'
    row = base.model_copy(update={"rationale": rationale})
    raw, records = write_and_read_raw(tmp_path, [row])
    assert b"\r" not in raw
    assert len(records) == 2
    assert cells(records[1])["rationale"] == rationale
    assert read_plan_rows(tmp_path / "output.csv")[0].rationale == rationale


def test_carriage_return_in_a_cell_is_rejected(tmp_path: Path) -> None:
    row = full_row().model_copy(update={"rationale": "one\r\ntwo"})
    with pytest.raises(ValueError, match="carriage return"):
        write_plan_rows([row], tmp_path / "output.csv")


# --------------------------------------------------------------------------- reader


def test_reader_round_trips_what_the_writer_wrote(tmp_path: Path) -> None:
    rows = [full_row("case_901"), full_row("case_902")]
    path = tmp_path / "output.csv"
    CsvWriter().write(rows, path)
    back = CsvWriter().read(path)
    assert [r.case_id for r in back] == ["case_901", "case_902"]
    first = back[0]
    assert first.unallocated_budget_usd == Decimal("15")
    assert first.allocations == rows[0].allocations
    assert first.decision_metrics[0].secondary.value == Decimal("3.33")
    assert first.decision_metrics[1].primary.value == Decimal("5.12")
    assert first.decision_metrics[2].secondary.value is None
    proposed = first.comparisons[0]
    assert isinstance(proposed, ProposedComparison)
    assert proposed.comparison_id is None
    assert proposed.estimated_cost_usd == Decimal("40")
    assert proposed.available_for_test_usd == Decimal("-2.68")
    assert proposed.fits_budget is False
    assert first.evidence_refs == []
    assert first.rationale == rows[0].rationale
    # writing what was read gives the same bytes: the written form is a fixed point
    second = tmp_path / "again.csv"
    write_plan_rows(back, second)
    assert second.read_bytes() == path.read_bytes()


def test_reader_accepts_crlf_input(tmp_path: Path) -> None:
    lf_path = tmp_path / "lf.csv"
    write_plan_rows([full_row("case_901"), full_row("case_902")], lf_path)
    crlf_path = tmp_path / "crlf.csv"
    crlf_path.write_bytes(lf_path.read_bytes().replace(b"\n", b"\r\n"))
    assert read_plan_rows(crlf_path) == read_plan_rows(lf_path)


def test_reader_rejects_a_wrong_header_a_bom_and_a_short_record(tmp_path: Path) -> None:
    good = tmp_path / "good.csv"
    write_plan_rows([full_row()], good)
    text = good.read_text(encoding="utf-8")

    wrong = tmp_path / "wrong.csv"
    wrong.write_text(text.replace("rationale", "notes", 1), encoding="utf-8", newline="")
    with pytest.raises(ValueError, match="header"):
        read_plan_rows(wrong)

    bom = tmp_path / "bom.csv"
    bom.write_bytes(b"\xef\xbb\xbf" + good.read_bytes())
    with pytest.raises(ValueError, match="BOM"):
        read_plan_rows(bom)

    short = tmp_path / "short.csv"
    short.write_text(HEADER_LINE + "\ncase_901,[]\n", encoding="utf-8", newline="")
    with pytest.raises(ValueError, match="fields"):
        read_plan_rows(short)

    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        read_plan_rows(empty)
