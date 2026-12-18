"""Checks the M1 tooling settings in pyproject.toml (Requirement 2.9)."""

import tomllib
from pathlib import Path
from typing import Any

import pytest

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


@pytest.fixture(scope="module")
def pyproject() -> dict[str, Any]:
    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)


def test_requires_python_floor_is_312(pyproject: dict[str, Any]) -> None:
    assert pyproject["project"]["requires-python"] == ">=3.12"


def test_ruff_targets_py312(pyproject: dict[str, Any]) -> None:
    assert pyproject["tool"]["ruff"]["target-version"] == "py312"


def test_mypy_targets_312(pyproject: dict[str, Any]) -> None:
    assert pyproject["tool"]["mypy"]["python_version"] == "3.12"


def test_extras_are_dev_api_video(pyproject: dict[str, Any]) -> None:
    extras = pyproject["project"]["optional-dependencies"]
    assert set(extras) == {"dev", "api", "video"}
    assert extras["video"] == ["imageio-ffmpeg"]


def test_dev_and_api_extras_unchanged(pyproject: dict[str, Any]) -> None:
    extras = pyproject["project"]["optional-dependencies"]
    assert extras["dev"] == ["pytest", "hypothesis", "httpx", "ruff", "mypy"]
    assert extras["api"] == ["fastapi", "uvicorn"]
