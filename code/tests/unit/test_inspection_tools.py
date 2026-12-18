"""Tests for the tool-version check, using a fake command lookup (nothing is installed)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from adpilot import inspection


def _lookup_from(installed: dict[str, str]) -> inspection.CommandLookup:
    return lambda name: installed.get(name)


def _fake_runner(outputs: dict[str, str]) -> inspection.VersionRunner:
    def runner(command: Sequence[str]) -> str | None:
        return outputs.get(command[0])

    return runner


def _no_package(_name: str) -> str | None:
    return None


def test_all_tools_found_reports_no_missing() -> None:
    lookup = _lookup_from({"node": "/n/node", "npm": "/n/npm", "ffmpeg": "/f/ffmpeg"})
    runner = _fake_runner({"/n/node": "v20.11.0", "/n/npm": "10.2.4", "/f/ffmpeg": "ffmpeg 6.1"})
    statuses = inspection.check_tools(lookup, runner, _no_package)
    report = inspection.format_tool_report(statuses)
    assert inspection.missing_tool_names(statuses) == []
    assert "node: v20.11.0 (LTS release)" in report
    assert "npm: 10.2.4" in report
    assert "Missing tools: none" in report


def test_every_missing_tool_is_named() -> None:
    statuses = inspection.check_tools(_lookup_from({}), _fake_runner({}), _no_package)
    report = inspection.format_tool_report(statuses)
    assert inspection.missing_tool_names(statuses) == ["node", "npm", "ffmpeg"]
    for name in ("node", "npm", "ffmpeg"):
        assert f"MISSING: {name}" in report
    assert "Missing tools: node, npm, ffmpeg" in report
    assert "python:" in report  # Python is always present


def test_imageio_ffmpeg_package_satisfies_ffmpeg_check() -> None:
    statuses = inspection.check_tools(
        _lookup_from({}), _fake_runner({}), lambda name: "0.5.1" if "imageio" in name else None
    )
    ffmpeg = next(s for s in statuses if s.name == "ffmpeg")
    assert ffmpeg.found
    assert ffmpeg.version == "imageio-ffmpeg 0.5.1"


def test_odd_node_major_is_flagged_not_lts() -> None:
    lookup = _lookup_from({"node": "/n/node"})
    statuses = inspection.check_tools(lookup, _fake_runner({"/n/node": "v21.0.0"}), _no_package)
    node = next(s for s in statuses if s.name == "node")
    assert node.found
    assert "NOT an LTS" in node.note


def test_run_check_tools_writes_file_with_missing_names(tmp_path: Path) -> None:
    report = inspection.run_check_tools(tmp_path, _lookup_from({}), _fake_runner({}), _no_package)
    written = (tmp_path / inspection.TOOL_VERSIONS_FILE).read_bytes()
    assert written.decode("utf-8") == report
    assert b"\r" not in written
    assert b"MISSING: node" in written


def test_main_check_tools_exits_zero_and_writes_file(tmp_path: Path) -> None:
    assert inspection.main(["--check-tools"], root=tmp_path) == 0
    assert (tmp_path / inspection.TOOL_VERSIONS_FILE).is_file()


def test_dataset_dir_is_beside_code_folder(tmp_path: Path) -> None:
    assert inspection.dataset_dir(tmp_path / "code") == (tmp_path / "dataset").resolve()
