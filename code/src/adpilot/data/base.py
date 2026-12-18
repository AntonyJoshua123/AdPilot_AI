"""Read-only sqlite access shared by every repository.

Every connection is opened with ``file:<path>?mode=ro`` and ``uri=True`` and set to
``query_only``, so no repository can write to the Dataset or create a missing file.
Identifiers are quoted and values are always bound as parameters.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from adpilot.domain.ids import id_sort_key
from adpilot.domain.inputs import DataValidationError, parse_row

type _SortKey = tuple[tuple[tuple[str, int], str], ...]
"""Per key column: ``(id_sort_key(value), value)``; the raw text breaks ``_01``/``_1`` ties."""


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open an existing sqlite file strictly read-only. A missing file is an error."""
    if not path.is_file():
        raise FileNotFoundError(f"sqlite file not found (it is never created): {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def quote_identifier(name: str) -> str:
    """Quote a sqlite identifier (table or column name)."""
    return '"' + name.replace('"', '""') + '"'


class SqliteRepo[T: BaseModel]:
    """One read-only table. Subclasses set ``TABLE``, ``KEY``, and ``MODEL``.

    Rows come back as typed models, ordered by ``id_sort_key`` of the key columns.
    """

    TABLE: ClassVar[str]
    KEY: ClassVar[tuple[str, ...]]
    MODEL: type[T]

    def __init__(self, path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"{self.TABLE}: sqlite file not found: {path}")
        self.path = path

    def all(self) -> list[T]:
        """Every row of the table."""
        return self._select({})

    def _select(self, equals: Mapping[str, str | None]) -> list[T]:
        """Rows where every given column equals its value (``None`` means ``IS NULL``)."""
        clauses: list[str] = []
        params: list[str] = []
        for column, value in equals.items():
            if value is None:
                clauses.append(f"{quote_identifier(column)} IS NULL")
            else:
                clauses.append(f"{quote_identifier(column)} = ?")
                params.append(value)
        sql = f"SELECT * FROM {quote_identifier(self.TABLE)}"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        with closing(open_readonly(self.path)) as conn:
            raw_rows = conn.execute(sql, params).fetchall()
        keyed = [self._parse(dict(row)) for row in raw_rows]
        keyed.sort(key=lambda pair: pair[0])
        return [model for _, model in keyed]

    def _parse(self, row: dict[str, Any]) -> tuple[_SortKey, T]:
        row_id = "/".join(str(row.get(column)) for column in self.KEY)
        model = parse_row(self.MODEL, row, table=self.TABLE, row_id=row_id)
        sort_key: list[tuple[tuple[str, int], str]] = []
        for column in self.KEY:
            value = getattr(model, column)
            try:
                sort_key.append((id_sort_key(value), value))
            except ValueError as exc:
                raise DataValidationError(self.TABLE, row_id, column, str(exc)) from exc
        return tuple(sort_key), model


class KeyedRepo[T: BaseModel](SqliteRepo[T]):
    """A table with a single-column primary key."""

    def get(self, record_id: str) -> T | None:
        """The row with this key, or ``None``."""
        rows = self._select({self.KEY[0]: record_id})
        if len(rows) > 1:
            raise DataValidationError(
                self.TABLE, record_id, self.KEY[0], f"key appears {len(rows)} times"
            )
        return rows[0] if rows else None
