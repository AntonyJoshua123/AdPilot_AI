"""Checks that the repository `.gitignore` lists the required entries (Requirement 1.4)."""
from __future__ import annotations

from pathlib import Path

import pytest

GITIGNORE = Path(__file__).resolve().parents[3] / ".gitignore"

REQUIRED_ENTRIES = [
    ".venv",
    ".cache",
    "runs/",
    "node_modules",
    "dist",
    ".env",
    "log.txt",
    "*.zip",
]


def test_gitignore_file_exists() -> None:
    assert GITIGNORE.is_file()


@pytest.mark.parametrize("entry", REQUIRED_ENTRIES)
def test_gitignore_contains_entry(entry: str) -> None:
    lines = {line.strip() for line in GITIGNORE.read_text(encoding="utf-8").splitlines()}
    assert entry in lines
