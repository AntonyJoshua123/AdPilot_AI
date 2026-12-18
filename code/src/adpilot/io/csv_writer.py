"""Write and read ``output.csv`` (Requirement 3; contract in ``dataset/output_json.md``).

File format written by :func:`write_plan_rows`:

- Header exactly ``OUTPUT_COLUMNS``, then one record per PlanRow, in the given order.
  Duplicate ``case_id`` values are rejected, so N rows give N records, one per case.
- UTF-8 without a BOM, LF line endings (``csv`` with ``lineterminator="\\n"``), default
  ``QUOTE_MINIMAL`` quoting: a cell with a comma, quote, or newline is quoted and inner
  quotes are doubled. No cell may contain a carriage return, so the file never has one.
- Each ``_json`` cell is compact single-line JSON (the ``separators=(",", ":")`` form,
  non-ASCII text kept as is, like ``ensure_ascii=False``). An empty list is ``[]``.
- ``rationale`` is written as is. A line feed inside it stays inside the quoted field (one
  parsed CSV record per row); a carriage return is rejected.

Numbers (JSON cells and the ``unallocated_budget_usd`` cell) never pass through a float and
are always JSON numbers, never strings, exponent forms, ``NaN``, or infinity:

- ``None`` is ``null``; ``True``/``False`` are ``true``/``false``.
- ``int`` values (counts) are written as integers.
- A whole ``Decimal`` (``15``, ``6.0``, ``0.00``, ``1E+2``) is written as an integer
  (``15``, ``6``, ``0``, ``100``). A measured zero is therefore ``0``.
- Any other ``Decimal`` is written as ``round2(value)`` in fixed-point text with exactly two
  decimals (``3.3333`` -> ``3.33``, ``4.5`` -> ``4.50``, ``5.125`` -> ``5.12``). A non-whole
  value whose rounded form is whole is written with its two decimals (``6.004`` -> ``6.00``),
  which equals the text ``str(round2(value))``. A rounded negative zero is written ``0.00``.

The writer has no rounding code of its own; all rounding goes through
:func:`adpilot.domain.rounding.round2`.

:func:`read_plan_rows` reads such a file back into PlanRows. It accepts LF or CRLF line
endings (the Gold_Set file uses CRLF), requires the exact header, and parses ``_json`` cells
with JSON floats as ``Decimal``.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

from adpilot.domain.outputs import JSON_COLUMNS, OUTPUT_COLUMNS, PlanRow
from adpilot.domain.rounding import round2

LINE_TERMINATOR = "\n"
_BOM = "\ufeff"


def format_number(value: Decimal | int) -> str:
    """The JSON number text for one output number (see the module docstring)."""
    if isinstance(value, bool):
        raise TypeError("a boolean is not a number")
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, Decimal):
        raise TypeError(f"expected Decimal or int, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"NaN and infinity cannot be written: {value!r}")
    if value == value.to_integral_value():
        return str(int(value))
    rounded = round2(value)
    if rounded.is_zero():
        rounded = rounded.copy_abs()
    return format(rounded, "f")


def to_compact_json(value: object) -> str:
    """Compact single-line JSON for a value built from dicts, lists, str, bool, None, int,
    and Decimal. Floats are rejected so no value passes through a binary float."""
    parts: list[str] = []
    _emit(value, parts)
    return "".join(parts)


def _emit(value: object, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int | Decimal):
        out.append(format_number(value))
    elif isinstance(value, str):
        out.append(json.dumps(value, ensure_ascii=False))
    elif isinstance(value, Mapping):
        out.append("{")
        for index, (key, item) in enumerate(value.items()):
            if not isinstance(key, str):
                raise TypeError(f"JSON object keys must be str, got {type(key).__name__}")
            if index:
                out.append(",")
            out.append(json.dumps(key, ensure_ascii=False))
            out.append(":")
            _emit(item, out)
        out.append("}")
    elif isinstance(value, list | tuple):
        out.append("[")
        for index, item in enumerate(value):
            if index:
                out.append(",")
            _emit(item, out)
        out.append("]")
    else:
        raise TypeError(f"cannot write {type(value).__name__} to an output cell")


def render_cells(row: PlanRow) -> list[str]:
    """The 8 cell strings of one row, in contract order."""
    columns = row.to_columns()
    cells: list[str] = []
    for column in OUTPUT_COLUMNS:
        value = columns[column]
        if column in JSON_COLUMNS:
            cell = to_compact_json(value)
        elif column == "unallocated_budget_usd":
            cell = format_number(value)
        else:
            cell = value
        if "\r" in cell:
            raise ValueError(
                f"case {row.case_id!r}: column {column} contains a carriage return; "
                "output.csv must use LF only"
            )
        cells.append(cell)
    return cells


def write_plan_rows(rows: Iterable[PlanRow], path: Path) -> None:
    """Write ``output.csv``: the exact header and one record per row (see module docstring)."""
    rows = list(rows)
    seen: set[str] = set()
    for row in rows:
        if row.case_id in seen:
            raise ValueError(f"duplicate case_id {row.case_id!r}: one row per case is required")
        seen.add(row.case_id)
    records = [render_cells(row) for row in rows]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator=LINE_TERMINATOR)
        writer.writerow(OUTPUT_COLUMNS)
        writer.writerows(records)


def read_plan_rows(path: Path) -> list[PlanRow]:
    """Read an ``output.csv`` file (LF or CRLF line endings) into PlanRows, in file order."""
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"{path}: the file is empty; the header is missing")
        if header and header[0].startswith(_BOM):
            raise ValueError(f"{path}: the file starts with a UTF-8 BOM")
        if tuple(header) != OUTPUT_COLUMNS:
            raise ValueError(
                f"{path}: header {header} differs from the contract {list(OUTPUT_COLUMNS)}"
            )
        rows: list[PlanRow] = []
        for record in reader:
            if len(record) != len(OUTPUT_COLUMNS):
                raise ValueError(
                    f"{path}: record ending on line {reader.line_num} has {len(record)} "
                    f"fields, expected {len(OUTPUT_COLUMNS)}"
                )
            rows.append(PlanRow.from_csv_row(dict(zip(OUTPUT_COLUMNS, record, strict=True))))
    return rows


class CsvWriter:
    """The CSV_Writer of the design: ``write`` and ``read`` over ``output.csv``."""

    HEADER: ClassVar[tuple[str, ...]] = OUTPUT_COLUMNS

    def write(self, rows: Sequence[PlanRow], path: Path) -> None:
        write_plan_rows(rows, path)

    def read(self, path: Path) -> list[PlanRow]:
        return read_plan_rows(path)
