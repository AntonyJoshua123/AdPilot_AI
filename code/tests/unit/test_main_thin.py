"""Checks that `code/main.py` stays a thin entry point (Requirement 1.3)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

MAIN_PY = Path(__file__).resolve().parents[2] / "main.py"


def _imported_top_level_modules(source: str) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative imports are not allowed in main.py"
            assert node.module is not None
            modules.add(node.module.split(".")[0])
    return modules


def test_main_py_has_fewer_than_30_lines() -> None:
    lines = MAIN_PY.read_text(encoding="utf-8").splitlines()
    assert len(lines) < 30


def test_main_py_imports_only_adpilot_and_stdlib() -> None:
    modules = _imported_top_level_modules(MAIN_PY.read_text(encoding="utf-8"))
    assert "adpilot" in modules
    allowed = set(sys.stdlib_module_names) | {"adpilot"}
    assert modules <= allowed, f"unexpected imports: {sorted(modules - allowed)}"
