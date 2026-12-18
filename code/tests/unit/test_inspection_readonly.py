"""Tests that the Inspection_Script opens sqlite files strictly read-only."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from adpilot import inspection


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE items (id TEXT PRIMARY KEY, note TEXT)")
    conn.execute('CREATE TABLE "odd ""name"" table" (a INTEGER)')
    conn.execute("INSERT INTO items VALUES ('a', 'first')")
    conn.commit()
    conn.close()


def test_write_through_opener_raises_operational_error(tmp_path: Path) -> None:
    db = tmp_path / "temp.sqlite"
    _make_db(db)
    conn = inspection.open_readonly(db)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO items VALUES ('b', 'second')")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE extra (x INTEGER)")
    finally:
        conn.close()
    check = sqlite3.connect(db)
    assert check.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    check.close()


def test_missing_file_is_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        inspection.open_readonly(missing)
    assert not missing.exists()


def test_structure_report_lists_files_columns_and_leaves_folder_untouched(
    tmp_path: Path,
) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    _make_db(dataset / "temp.sqlite")
    before = sorted(p.name for p in dataset.iterdir())
    root = tmp_path / "code"
    root.mkdir()

    assert inspection.main(["--structure"], root=root) == 0

    report = (root / inspection.STRUCTURE_FILE).read_bytes()
    assert b"\r" not in report
    text = report.decode("utf-8")
    assert "FILE temp.sqlite" in text
    assert "TABLE items" in text
    assert "row count: 1" in text
    assert "id | TEXT" in text
    assert "note = 'first'" in text
    assert 'TABLE odd "name" table' in text
    assert sorted(p.name for p in dataset.iterdir()) == before


def test_quote_identifier_doubles_embedded_quotes() -> None:
    assert inspection.quote_identifier('a"b') == '"a""b"'
