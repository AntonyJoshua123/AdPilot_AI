"""Proves the Inspection_Script leaves the real `dataset/` folder untouched.

The test hashes every file under `dataset/` (SHA-256), runs every Inspection_Script option
against the real Dataset, hashes again and compares. Reports go to a temporary output folder,
so the repository's `docs/inspection/` files are not rewritten. The Dataset itself is only ever
read here.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from adpilot import inspection

SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")
# Options that must run first because later options read their output.
RUN_FIRST = ("--gold-pooling",)
# Combined runs that are exercised in addition to each single option.
COMBINED_RUNS = (("--q10", "--caps"),)


@dataclass(frozen=True)
class FileState:
    size: int
    sha256: str
    mtime_ns: int


@dataclass(frozen=True)
class Snapshot:
    files: dict[str, FileState]
    directories: frozenset[str]


@dataclass(frozen=True)
class Comparison:
    differences: list[str]  # pass/fail criterion: list, size, hash, directories, sidecars
    mtime_notes: list[str]  # informational only


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_folder(folder: Path) -> Snapshot:
    """Hash every file and list every directory under `folder`. Reads only."""
    files: dict[str, FileState] = {}
    directories: set[str] = set()
    for current, dir_names, file_names in os.walk(folder):
        current_path = Path(current)
        for name in dir_names:
            directories.add((current_path / name).relative_to(folder).as_posix())
        for name in file_names:
            path = current_path / name
            stat = path.stat()
            files[path.relative_to(folder).as_posix()] = FileState(
                size=stat.st_size, sha256=hash_file(path), mtime_ns=stat.st_mtime_ns
            )
    return Snapshot(files=files, directories=frozenset(directories))


def compare_snapshots(before: Snapshot, after: Snapshot) -> Comparison:
    differences: list[str] = []
    mtime_notes: list[str] = []
    for name in sorted(after.files.keys() - before.files.keys()):
        kind = "NEW sqlite sidecar file" if name.endswith(SIDECAR_SUFFIXES) else "NEW file"
        differences.append(f"{kind}: {name}")
    for name in sorted(before.files.keys() - after.files.keys()):
        differences.append(f"DELETED file: {name}")
    for name in sorted(before.files.keys() & after.files.keys()):
        old, new = before.files[name], after.files[name]
        if old.size != new.size:
            differences.append(f"CHANGED size: {name} ({old.size} -> {new.size})")
        if old.sha256 != new.sha256:
            differences.append(f"CHANGED sha256: {name}")
        if old.mtime_ns != new.mtime_ns:
            mtime_notes.append(f"mtime differs (informational): {name}")
    for name in sorted(after.directories - before.directories):
        differences.append(f"NEW directory: {name}")
    for name in sorted(before.directories - after.directories):
        differences.append(f"DELETED directory: {name}")
    return Comparison(differences=differences, mtime_notes=mtime_notes)


def discover_options(parser: argparse.ArgumentParser) -> list[str]:
    """Every long option of the parser, found by introspection. Fails on an unknown kind."""
    options: list[str] = []
    for action in parser._actions:  # noqa: SLF001 - introspection is the point here
        if isinstance(action, argparse._HelpAction):  # noqa: SLF001
            continue
        if not isinstance(action, argparse._StoreTrueAction):  # noqa: SLF001
            pytest.fail(
                f"The parser exposes {action.option_strings or action.dest!r} "
                f"({type(action).__name__}), which test_dataset_untouched.py cannot run. "
                "Teach the test how to run it so it is never silently skipped."
            )
        options.extend(action.option_strings)
    return options


def ordered_runs(options: list[str]) -> list[list[str]]:
    first = [option for option in RUN_FIRST if option in options]
    rest = [option for option in options if option not in first]
    runs = [[option] for option in first + rest]
    runs.extend(list(combo) for combo in COMBINED_RUNS if all(opt in options for opt in combo))
    return runs


def real_dataset() -> Path:
    dataset = inspection.dataset_dir()
    if not dataset.is_dir():
        pytest.fail(f"The Dataset folder is missing: {dataset}")
    return dataset


def test_every_option_leaves_the_real_dataset_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = real_dataset()
    options = discover_options(inspection.build_parser())
    assert options, "the parser exposes no options"
    runs = ordered_runs(options)

    # Reports go to a temporary output root. The Dataset path stays the real one.
    output_root = tmp_path / "code"
    output_root.mkdir()
    monkeypatch.setattr(inspection, "dataset_dir", lambda root=None: dataset)

    before = snapshot_folder(dataset)
    assert before.files, f"no files found under {dataset}"

    for run in runs:
        exit_code = inspection.main(run, root=output_root)
        assert exit_code == 0, f"{' '.join(run)} exited with {exit_code}"
    capsys.readouterr()

    after = snapshot_folder(dataset)
    comparison = compare_snapshots(before, after)
    print(f"files hashed: {len(before.files)}; runs: {[' '.join(run) for run in runs]}")
    for note in comparison.mtime_notes:
        print(note)
    assert not comparison.differences, "Dataset changed:\n" + "\n".join(comparison.differences)

    # The real docs/inspection output files were not the ones written by this test.
    assert (output_root / "docs" / "inspection").is_dir()


def test_checker_reports_added_changed_and_deleted_files(tmp_path: Path) -> None:
    fake = tmp_path / "dataset"
    (fake / "media").mkdir(parents=True)
    (fake / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (fake / "b.sqlite").write_bytes(b"not really sqlite")
    (fake / "media" / "clip.bin").write_bytes(b"\x00\x01\x02")

    before = snapshot_folder(fake)
    assert not compare_snapshots(before, snapshot_folder(fake)).differences

    (fake / "a.csv").write_text("x,y\n1,3\n", encoding="utf-8")  # changed, same size
    (fake / "media" / "clip.bin").unlink()  # deleted
    (fake / "b.sqlite-wal").write_bytes(b"w")  # new sidecar
    (fake / "new.txt").write_text("n", encoding="utf-8")  # new
    (fake / "extra").mkdir()  # new directory

    differences = compare_snapshots(before, snapshot_folder(fake)).differences
    assert "CHANGED sha256: a.csv" in differences
    assert "DELETED file: media/clip.bin" in differences
    assert "NEW sqlite sidecar file: b.sqlite-wal" in differences
    assert "NEW file: new.txt" in differences
    assert "NEW directory: extra" in differences


def test_discovery_covers_known_options_and_rejects_unknown_kinds() -> None:
    options = discover_options(inspection.build_parser())
    for expected in ("--check-tools", "--structure", "--q9", "--q10", "--caps", "--misc-facts"):
        assert expected in options
    parser = argparse.ArgumentParser()
    parser.add_argument("--needs-value")
    with pytest.raises(pytest.fail.Exception, match="cannot run"):
        discover_options(parser)
