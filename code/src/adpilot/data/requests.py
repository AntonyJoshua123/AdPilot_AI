"""Reader for ``marketing_requests.csv`` and ``sample_marketing_requests.csv``.

A blank cell in a nullable column becomes ``None``; a ``0`` stays ``0``. No default replaces
a missing value. Decimal values are written in one canonical form, so ``180.0`` and ``180``
give the same Decimal (equal value and equal text).
"""

from __future__ import annotations

import csv
import types
from decimal import Decimal
from pathlib import Path
from typing import get_args

from adpilot.domain.inputs import DataValidationError, Request, parse_row

_NULLABLE = frozenset(
    name
    for name, field in Request.model_fields.items()
    if types.NoneType in get_args(field.annotation)
)


def canonical_decimal(value: Decimal) -> Decimal:
    """Drop trailing fractional zeros without changing the value: ``180.0`` -> ``180``."""
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= 0:
        return value
    if value == value.to_integral_value():
        return value.quantize(Decimal(1))
    return value.normalize()


class RequestReader:
    """Parses a Request CSV file (UTF-8) into ``Request`` models, in file order."""

    def read(self, csv_path: Path) -> list[Request]:
        table = csv_path.name
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        requests: list[Request] = []
        for line_number, raw in enumerate(rows, start=2):
            row_id = raw.get("case_id") or f"line {line_number}"
            if None in raw:
                raise DataValidationError(table, row_id, "<row>", "more cells than header columns")
            row: dict[str, object] = {}
            for column, cell in raw.items():
                if column in _NULLABLE and isinstance(cell, str) and cell.strip() == "":
                    row[column] = None
                else:
                    row[column] = cell
            request = parse_row(Request, row, table=table, row_id=row_id)
            canonical = {
                name: canonical_decimal(value)
                for name in Request.model_fields
                if isinstance(value := getattr(request, name), Decimal)
            }
            requests.append(request.model_copy(update=canonical))
        return requests
