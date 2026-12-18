"""Checks the shape of `docs/data_findings.md` (Requirements 1.12 to 1.17)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "data_findings.md"

REQUIRED_HEADINGS = [
    "Summary",
    "Tools and environment",
    "Structure per table",
    "ID formats and primary keys",
    "Date ranges",
    "Media",
    "Request profile",
    "Answer to Q8",
    "Answer to Q9",
    "Answer to Q10",
    "How caps combine",
    "Language fields",
    "Snapshot versioning",
    "Peer and archive marking",
    "Does the Gold_Set pooling reproduce",
    "Where the real data differs from the spec",
    "Anything that changes the plan",
    "Open questions for the user",
]


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def _section(title: str) -> str:
    """Return the text between `## title` and the next `## ` heading."""
    lines = _text().split("\n")
    start = lines.index(f"## {title}")
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def test_document_exists() -> None:
    assert DOC.is_file()


@pytest.mark.parametrize("title", REQUIRED_HEADINGS)
def test_heading_appears_exactly_once(title: str) -> None:
    lines = _text().split("\n")
    assert lines.count(f"## {title}") == 1


def test_no_unfinished_markers() -> None:
    text = _text()
    assert "TODO" not in text
    assert "TBD" not in text
    assert re.search(r"\btbd\b", text) is None
    assert "[FILL IN]" not in text


def test_differences_section_has_table_with_enough_rows() -> None:
    lines = _section("Where the real data differs from the spec").split("\n")
    table = [line for line in lines if line.startswith("|")]
    assert len(table) >= 2
    header = table[0]
    for column in ("#", "Spec/design says", "Real data shows", "Impact"):
        assert column in header
    # Separator line, then data rows: lines whose first cell is a number.
    rows = [line for line in table[2:] if re.match(r"^\|\s*\d+\s*\|", line)]
    assert len(rows) >= 8


def test_plan_section_has_enough_numbered_items() -> None:
    lines = _section("Anything that changes the plan").split("\n")
    items = [line for line in lines if re.match(r"^\d+\. ", line)]
    assert len(items) >= 8


def test_file_is_utf8_with_lf_only() -> None:
    raw = DOC.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    raw.decode("utf-8")
