"""Property tests for the ``output.csv`` format invariants (task 2.9).

Feature: adpilot-campaign-agent, Property 2: CSV format invariants.
**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5**

For any valid list of PlanRow values, the written file starts with the exact required header,
decodes as UTF-8, contains no carriage return, and each ``_json`` cell is compact single-line
JSON (or ``[]`` when empty). A metric value of ``None`` is written as ``null``, a Decimal zero
as ``0``, a whole-dollar amount as an integer, and any other amount equals ``round2(value)``
(round-half-even to 2 decimal places).

The checks run on the bytes the CSV_Writer produces. Each ``_json`` cell is checked twice:

- Lexically, by a small scanner that walks the cell outside string literals: only
  ``[]{},:``, ``true``/``false``/``null``, canonical string literals, and numbers of the
  form ``-?int`` or ``-?int.dd`` may appear (so no whitespace, no exponent, no NaN).
- Structurally, by parsing the cell with numbers kept as their raw token text and walking it
  next to the PlanRow's own values: every number in the model is a JSON number (never a
  string) whose token is the expected text for its source value, and ``null`` appears only
  for a required nullable field (absent optional fields stay absent).

``strategies.plan_row_lists`` only builds amounts with at most two decimals. To exercise
rounding, ``precise_plan_row_lists`` wraps it and replaces some amounts with values that have
up to nine decimals, exact half cents (``x.xx5``), or zeros in several forms. No Dataset file
is read.
"""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from strategies import plan_row_lists

from adpilot.domain.outputs import (
    JSON_COLUMNS,
    NO_VALUE_STATUSES,
    OUTPUT_COLUMNS,
    Allocation,
    CreativeRecommendation,
    DecisionMetric,
    PlanRow,
    PrimaryMetric,
    ScopeRef,
    SecondaryMetric,
)
from adpilot.domain.rounding import round2
from adpilot.io.csv_writer import write_plan_rows

SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

HEADER = ",".join(OUTPUT_COLUMNS)

NULLABLE_KEYS: Mapping[str, frozenset[str]] = {
    "allocations_json": frozenset(),
    "decision_metrics_json": frozenset({"value", "meets_limit"}),
    "creative_recommendations_json": frozenset({"ad_variant_id"}),
    "comparisons_json": frozenset({"comparison_id"}),
    "evidence_refs_json": frozenset(),
}
"""The required nullable fields of each ``_json`` column: the only keys that may be null."""

# --------------------------------------------------------------------------- strategies

MAX_COEFFICIENT = 10**12


def _many_places() -> st.SearchStrategy[Decimal]:
    """Three to nine decimal places (``12.3456``, ``0.001``)."""
    return st.builds(
        lambda coefficient, exponent: Decimal(f"{coefficient}E{exponent}"),
        st.integers(min_value=0, max_value=MAX_COEFFICIENT),
        st.integers(min_value=-9, max_value=-3),
    )


def _half_cents() -> st.SearchStrategy[Decimal]:
    """Exactly halfway between two cents (``5.125``, ``9.87500``): the half-even ties."""
    return st.builds(
        lambda cents, zeros: Decimal(f"{(10 * cents + 5) * 10**zeros}E{-3 - zeros}"),
        st.integers(min_value=0, max_value=MAX_COEFFICIENT),
        st.integers(min_value=0, max_value=3),
    )


ZEROS = ("0", "0.00", "0.000", "0E+2", "0E-5")


def precise_amounts() -> st.SearchStrategy[Decimal]:
    """A non-negative amount that rounding changes, or a zero in one of its Decimal forms."""
    return st.one_of(_many_places(), _half_cents(), st.sampled_from(ZEROS).map(Decimal))


def _rewrite(draw: st.DrawFn, value: Any) -> Any:
    """Copy a dumped model, replacing some Decimal amounts with precise ones of the same
    sign (so non-negative fields stay non-negative and the row stays valid)."""
    if isinstance(value, Decimal):
        if not draw(st.booleans()):
            return value
        amount = draw(precise_amounts())
        return -amount if value < 0 else amount
    if isinstance(value, dict):
        return {key: _rewrite(draw, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rewrite(draw, item) for item in value]
    return value


@st.composite
def precise_plan_row_lists(draw: st.DrawFn) -> list[PlanRow]:
    """``plan_row_lists`` with some amounts given more than two decimals or a zero form."""
    rows = draw(plan_row_lists(max_size=3))
    return [PlanRow.model_validate(_rewrite(draw, row.model_dump(mode="python"))) for row in rows]


# --------------------------------------------------------------------------- helpers


def written_bytes(rows: list[PlanRow]) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "output.csv"
        write_plan_rows(rows, path)
        return path.read_bytes()


def is_whole(value: Decimal) -> bool:
    return value == value.to_integral_value()


def expected_token(value: Decimal | int) -> str:
    """The number text Property 2 requires for one source value."""
    if isinstance(value, int):
        return str(value)
    if is_whole(value):
        return str(int(value))  # whole dollars and every zero form: an integer
    rounded = round2(value)
    # A value that rounds to zero is written without a sign (-0.001 -> 0.00).
    return str(rounded.copy_abs() if rounded.is_zero() else rounded)


def check_number_token(token: str, value: Decimal | int) -> None:
    assert token == expected_token(value), (token, value)
    if isinstance(value, Decimal) and not is_whole(value):
        assert re.fullmatch(r"-?\d+\.\d{2}", token), token
        written = Decimal(token)
        assert written == round2(value)
        assert abs(written - value) <= Decimal("0.005")
        if abs(written - value) == Decimal("0.005"):  # an exact tie went to the even cent
            assert int(token[-1]) % 2 == 0, (token, value)
    else:
        assert re.fullmatch(r"-?\d+", token), token
        assert Decimal(token) == value


class NumberToken(str):
    """The raw text of a JSON number, so it can be told apart from a JSON string."""


def _reject_constant(name: str) -> object:
    raise AssertionError(f"non-standard JSON constant {name!r} in an output cell")


def parse_raw(cell: str) -> Any:
    return json.loads(
        cell, parse_float=NumberToken, parse_int=NumberToken, parse_constant=_reject_constant
    )


_LITERAL = re.compile(r"true|false|null")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{2})?(?![0-9.eE+-])")


def scan_numbers(cell: str) -> list[str]:
    """Walk a JSON cell outside string literals and return its number tokens in order.

    Fails on whitespace or any other character outside a string, on a number that is not
    ``-?int`` or ``-?int.dd``, and on a string literal that is not in compact form (the
    ``json.dumps(..., ensure_ascii=False)`` text of its value)."""
    numbers: list[str] = []
    index = 0
    while index < len(cell):
        char = cell[index]
        if char == '"':
            end = index + 1
            while cell[end] != '"':
                end += 2 if cell[end] == "\\" else 1
            literal = cell[index : end + 1]
            assert literal == json.dumps(json.loads(literal), ensure_ascii=False), literal
            index = end + 1
        elif char in "[]{},:":
            index += 1
        elif literal_match := _LITERAL.match(cell, index):
            index = literal_match.end()
        else:
            number_match = _NUMBER.match(cell, index)
            assert number_match, f"unexpected text at {index} in {cell!r}"
            numbers.append(number_match.group())
            index = number_match.end()
    return numbers


def walk(source: Any, parsed: Any, nullable: frozenset[str], key: str | None) -> list[str]:
    """Compare a parsed cell to the model's own value and return the number tokens in
    document order."""
    if source is None:
        assert parsed is None, (key, parsed)
        assert key in nullable, f"null written for {key!r}, which is not a required nullable field"
        return []
    if isinstance(source, bool):
        assert parsed is source, (key, parsed)
        return []
    if isinstance(source, int | Decimal):
        assert isinstance(parsed, NumberToken), f"{key!r}: {parsed!r} is not a JSON number"
        check_number_token(str(parsed), source)
        return [str(parsed)]
    if isinstance(source, str):
        assert type(parsed) is str and parsed == source, (key, parsed)
        return []
    if isinstance(source, dict):
        assert isinstance(parsed, dict)
        assert list(parsed) == list(source)  # absent optional fields stay absent
        return [
            token
            for name, item in source.items()
            for token in walk(item, parsed[name], nullable, name)
        ]
    assert isinstance(source, list) and isinstance(parsed, list)
    assert len(parsed) == len(source)
    return [
        token
        for item, entry in zip(source, parsed, strict=True)
        for token in walk(item, entry, nullable, key)
    ]


def check_no_value_statuses(column: str, parsed: list[Any]) -> None:
    """Pending and unavailable metrics have null values; proposed comparisons a null ID."""
    if column == "decision_metrics_json":
        for metric in parsed:
            for part in ("primary", "secondary"):
                if metric[part]["status"] in NO_VALUE_STATUSES:
                    assert metric[part]["value"] is None
                    if part == "secondary":
                        assert metric[part]["meets_limit"] is None
    if column == "comparisons_json":
        for comparison in parsed:
            if comparison["status"] == "proposed":
                assert comparison["comparison_id"] is None


# --------------------------------------------------------------------------- properties


def check_file_bytes(data: bytes) -> str:
    """UTF-8 without a BOM, LF only, ends with a newline, starts with the exact header."""
    assert not data.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in data
    assert data.endswith(b"\n")
    text = data.decode("utf-8")  # strict: fails on any invalid byte
    assert text.split("\n", 1)[0] == HEADER
    return text


# One property test covers both the file bytes and the cells, so each generated row list
# (the slow part) is drawn once.
# Feature: adpilot-campaign-agent, Property 2: CSV format invariants
@SETTINGS
@given(rows=precise_plan_row_lists())
def test_written_file_meets_the_format_invariants(rows: list[PlanRow]) -> None:
    """**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5**"""
    text = check_file_bytes(written_bytes(rows))
    records = list(csv.reader(io.StringIO(text, newline="")))
    assert records[0] == list(OUTPUT_COLUMNS)
    assert len(records) == len(rows) + 1
    for row, record in zip(rows, records[1:], strict=True):
        cells = dict(zip(OUTPUT_COLUMNS, record, strict=True))
        columns = row.to_columns()
        assert cells["case_id"] == row.case_id
        assert cells["rationale"] == row.rationale
        budget = cells["unallocated_budget_usd"]
        assert re.fullmatch(r"\d+(?:\.\d{2})?", budget), budget
        check_number_token(budget, row.unallocated_budget_usd)
        for column in JSON_COLUMNS:
            cell = cells[column]
            assert "\n" not in cell and "\r" not in cell
            if not columns[column]:
                assert cell == "[]"
            scanned = scan_numbers(cell)
            parsed = parse_raw(cell)
            assert isinstance(parsed, list)
            assert all(isinstance(entry, dict) for entry in parsed)
            assert walk(columns[column], parsed, NULLABLE_KEYS[column], None) == scanned
            check_no_value_statuses(column, parsed)


# --------------------------------------------------------------------------- examples


def test_design_example_row_is_written_exactly() -> None:
    """**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5**"""
    row = PlanRow(
        case_id="C-1",
        allocations=[
            Allocation(
                ad_variant_id="AV1",
                scope=ScopeRef(scope_id="S1"),
                allocation_usd=Decimal("1500.00"),
            )
        ],
        unallocated_budget_usd=Decimal("5.125"),
        decision_metrics=[
            DecisionMetric(
                ad_variant_id="AV1",
                scope=ScopeRef(scope_id="S1"),
                spend_usd=Decimal("0.00"),
                qualifying_outcomes=0,
                primary=PrimaryMetric(name="CPA", value=None, unit="USD", status="pending"),
                secondary=SecondaryMetric(
                    name="CTR",
                    value=None,
                    unit="%",
                    status="unavailable",
                    operator=">=",
                    limit=Decimal("9.875"),
                    meets_limit=None,
                ),
            )
        ],
        creative_recommendations=[
            CreativeRecommendation(ad_variant_id=None, element="hook", proposed_change="名 é")
        ],
        comparisons=[],
        evidence_refs=[],
        rationale="one, two\nthree",
    )
    expected = (
        HEADER
        + "\n"
        + "C-1,"
        + '"[{""ad_variant_id"":""AV1"",""scope"":{""scope_id"":""S1""},'
        + '""allocation_usd"":1500}]",'
        + "5.12,"
        + '"[{""ad_variant_id"":""AV1"",""scope"":{""scope_id"":""S1""},""spend_usd"":0,'
        + '""qualifying_outcomes"":0,""primary"":{""name"":""CPA"",""value"":null,'
        + '""unit"":""USD"",""status"":""pending""},""secondary"":{""name"":""CTR"",'
        + '""value"":null,""unit"":""%"",""status"":""unavailable"",""operator"":"">="",'
        + '""limit"":9.88,""meets_limit"":null}}]",'
        + '"[{""ad_variant_id"":null,""element"":""hook"",""proposed_change"":""名 é""}]",'
        + "[],"
        + "[],"
        + '"one, two\nthree"\n'
    )
    assert written_bytes([row]) == expected.encode("utf-8")
