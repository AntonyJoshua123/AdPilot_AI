"""Read-only Inspection_Script for the AdPilot Dataset (standard library only).

Each inspection step is a command line option. This module currently implements
`--check-tools`, `--structure`, `--ids-and-dates`, `--media`, `--profile-requests`,
`--gold-pooling`, `--q9`, `--q10`, `--caps` and `--misc-facts`. Later M0 steps add their own
options to `build_parser` and a branch in `main`.

Usage (from the `code/` folder):
    python -m adpilot.inspection --check-tools
    python -m adpilot.inspection --structure
    python -m adpilot.inspection --ids-and-dates
    python -m adpilot.inspection --media
    python -m adpilot.inspection --profile-requests
    python -m adpilot.inspection --gold-pooling
    python -m adpilot.inspection --q9
"""

from __future__ import annotations

import argparse
import csv
import importlib.metadata
import json
import math
import platform
import re
import shutil
import sqlite3
import statistics
import struct
import subprocess
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO, NamedTuple

# A command lookup maps a program name to its path, or None when it is not installed.
CommandLookup = Callable[[str], str | None]
# A version runner runs a command and returns its first output line, or None on failure.
VersionRunner = Callable[[Sequence[str]], str | None]
# Returns the installed version of the pip package imageio-ffmpeg, or None.
PackageVersion = Callable[[str], str | None]

TOOL_VERSIONS_FILE = Path("docs") / "inspection" / "tool_versions.txt"
STRUCTURE_FILE = Path("docs") / "inspection" / "structure.txt"
IDS_AND_DATES_FILE = Path("docs") / "inspection" / "ids_and_dates.txt"
MEDIA_FILE = Path("docs") / "inspection" / "media.txt"
# Sqlite columns that hold publication dates and delivery dates (requirement 1.8).
SQLITE_DATE_COLUMNS = ("reported_on", "effective_on", "settles_on", "delivery_date")
# Request CSV columns that hold dates, and the CSV files that carry them.
CSV_DATE_COLUMNS = ("as_of", "decision_deadline")
REQUEST_CSV_NAMES = ("marketing_requests.csv", "sample_marketing_requests.csv")
GOLD_FILE_NAME = "sample_output.csv"
# The ID prefixes named by requirement 1.9. Only used to cross-check what the data shows.
EXPECTED_ID_PREFIXES = (
    "case",
    "scope",
    "delivery",
    "outcome-report",
    "secondary-report",
    "ad-limit",
    "ab-test",
    "video-segment",
    "ad",
)
NOT_FOUND_LIST_LIMIT = 10
SAMPLE_ROW_COUNT = 5
SAMPLE_CELL_LIMIT = 100
IMAGEIO_FFMPEG_PACKAGE = "imageio-ffmpeg"


@dataclass(frozen=True)
class ToolStatus:
    """The result of checking one tool."""

    name: str
    version: str | None  # None means the tool is missing
    note: str = ""

    @property
    def found(self) -> bool:
        return self.version is not None


def project_root() -> Path:
    """The `code/` folder (this file is `code/src/adpilot/inspection.py`)."""
    return Path(__file__).resolve().parents[2]


def dataset_dir(root: Path | None = None) -> Path:
    """The single place that resolves the Dataset folder (`../dataset` beside `code/`)."""
    return ((root or project_root()).parent / "dataset").resolve()


def run_version_command(command: Sequence[str]) -> str | None:
    """Run a version command and return its first non-empty output line, or None."""
    try:
        completed = subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    for line in (completed.stdout + "\n" + completed.stderr).splitlines():
        if line.strip():
            return line.strip()
    return None


def installed_package_version(package: str) -> str | None:
    """Return the installed pip package version, or None if it is not installed."""
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _is_node_lts(version: str) -> bool:
    """Node long-term-support releases have an even major version (for example v20)."""
    match = re.match(r"v?(\d+)\.", version)
    return match is not None and int(match.group(1)) % 2 == 0


def check_python() -> ToolStatus:
    return ToolStatus("python", platform.python_version(), f"executable={sys.executable}")


def check_node(lookup: CommandLookup, runner: VersionRunner) -> ToolStatus:
    path = lookup("node")
    version = runner([path, "--version"]) if path else None
    if version is None:
        return ToolStatus("node", None)
    note = "LTS release" if _is_node_lts(version) else "NOT an LTS release (odd major version)"
    return ToolStatus("node", version, note)


def check_npm(lookup: CommandLookup, runner: VersionRunner) -> ToolStatus:
    path = lookup("npm")
    version = runner([path, "--version"]) if path else None
    return ToolStatus("npm", version)


def check_ffmpeg(
    lookup: CommandLookup, runner: VersionRunner, package_version: PackageVersion
) -> ToolStatus:
    """ffmpeg on PATH, or else the pip package imageio-ffmpeg, satisfies the check."""
    path = lookup("ffmpeg")
    version = runner([path, "-version"]) if path else None
    if version is not None:
        return ToolStatus("ffmpeg", version, "found on PATH")
    package = package_version(IMAGEIO_FFMPEG_PACKAGE)
    if package is not None:
        return ToolStatus("ffmpeg", f"imageio-ffmpeg {package}", "pip package, no ffmpeg on PATH")
    return ToolStatus("ffmpeg", None, "neither ffmpeg on PATH nor pip package imageio-ffmpeg")


def check_tools(
    lookup: CommandLookup = shutil.which,
    runner: VersionRunner = run_version_command,
    package_version: PackageVersion = installed_package_version,
) -> list[ToolStatus]:
    """Check Python, Node (LTS) with npm, and ffmpeg or imageio-ffmpeg."""
    return [
        check_python(),
        check_node(lookup, runner),
        check_npm(lookup, runner),
        check_ffmpeg(lookup, runner, package_version),
    ]


def missing_tool_names(statuses: Sequence[ToolStatus]) -> list[str]:
    return [status.name for status in statuses if not status.found]


def format_tool_report(statuses: Sequence[ToolStatus]) -> str:
    """Render the report. Every missing tool is named on its own `MISSING:` line."""
    lines = ["Tool versions"]
    for status in statuses:
        if status.found:
            suffix = f" ({status.note})" if status.note else ""
            lines.append(f"{status.name}: {status.version}{suffix}")
        else:
            suffix = f" ({status.note})" if status.note else ""
            lines.append(f"MISSING: {status.name}{suffix}")
    missing = missing_tool_names(statuses)
    lines.append("")
    lines.append(f"Missing tools: {', '.join(missing) if missing else 'none'}")
    return "\n".join(lines) + "\n"


def write_text_lf(path: Path, text: str) -> None:
    """Write UTF-8 text with LF line endings, creating parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def run_check_tools(
    root: Path,
    lookup: CommandLookup = shutil.which,
    runner: VersionRunner = run_version_command,
    package_version: PackageVersion = installed_package_version,
) -> str:
    """Run the tool check, write `docs/inspection/tool_versions.txt`, return the report."""
    report = format_tool_report(check_tools(lookup, runner, package_version))
    write_text_lf(root / TOOL_VERSIONS_FILE, report)
    return report


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open a sqlite file strictly read-only (`file:<path>?mode=ro`, `uri=True`).

    Any write through the returned connection raises `sqlite3.OperationalError`.
    """
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def quote_identifier(name: str) -> str:
    """Quote a table or column name for use inside SQL (doubles embedded quotes)."""
    return '"' + name.replace('"', '""') + '"'


def find_sqlite_files(folder: Path) -> list[Path]:
    """Every `*.sqlite` file directly inside `folder`, discovered by globbing, sorted by name."""
    return sorted(folder.glob("*.sqlite"), key=lambda item: item.name)


def format_cell(value: object) -> str:
    """Render one sample cell on a single line, truncating long text."""
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return f"<blob {len(value)} bytes>"
    text = repr(value) if isinstance(value, str) else str(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    if len(text) > SAMPLE_CELL_LIMIT:
        return text[:SAMPLE_CELL_LIMIT] + f"...[{len(text) - SAMPLE_CELL_LIMIT} more chars]"
    return text


def describe_table(conn: sqlite3.Connection, name: str, sql: str | None) -> list[str]:
    """Describe one table: schema, columns, primary key, indexes, row count, sample rows."""
    lines = [f"TABLE {name}"]
    columns = conn.execute(
        "SELECT cid, name, type, \"notnull\", dflt_value, pk FROM pragma_table_info(?) "
        "ORDER BY cid",
        (name,),
    ).fetchall()
    pk_columns = [str(col[1]) for col in sorted(columns, key=lambda col: col[5]) if col[5]]
    row_count = conn.execute(f"SELECT COUNT(*) FROM {quote_identifier(name)}").fetchone()[0]
    lines.append(f"  row count: {row_count}")
    lines.append("  declared schema:")
    for sql_line in (sql or "(none)").splitlines():
        lines.append(f"    {sql_line}")
    lines.append("  columns (name | declared type | not null | default | pk position):")
    for cid, col_name, col_type, notnull, default, pk in columns:
        lines.append(
            f"    {cid}: {col_name} | {col_type or '(no type)'} | "
            f"{'NOT NULL' if notnull else 'nullable'} | "
            f"{'default ' + str(default) if default is not None else 'no default'} | "
            f"{pk if pk else '-'}"
        )
    lines.append(
        f"  declared primary key: {', '.join(pk_columns) if pk_columns else '(none declared)'}"
    )
    indexes = conn.execute(
        "SELECT name, \"unique\", origin FROM pragma_index_list(?) ORDER BY seq", (name,)
    ).fetchall()
    if indexes:
        lines.append("  indexes:")
        for index_name, is_unique, origin in indexes:
            index_cols = [
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index_name,)
                )
            ]
            lines.append(
                f"    {index_name} | {'unique' if is_unique else 'non-unique'} | "
                f"origin={origin} | columns: {', '.join(index_cols)}"
            )
    else:
        lines.append("  indexes: (none)")
    col_names = [str(col[1]) for col in columns]
    cursor = conn.execute(f"SELECT * FROM {quote_identifier(name)} LIMIT {SAMPLE_ROW_COUNT}")
    samples = cursor.fetchall()
    lines.append(f"  sample rows (first {SAMPLE_ROW_COUNT}, showing {len(samples)}):")
    if not samples:
        lines.append("    (table is empty)")
    for number, row in enumerate(samples, start=1):
        lines.append(f"    row {number}:")
        for col_name, value in zip(col_names, row, strict=True):
            lines.append(f"      {col_name} = {format_cell(value)}")
    return lines


def describe_database(path: Path) -> list[str]:
    """Describe every table (and view) of one sqlite file, opened read-only."""
    lines = [f"FILE {path.name}"]
    conn = open_readonly(path)
    try:
        objects = conn.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' "
            "ORDER BY type, name"
        ).fetchall()
        tables = [obj for obj in objects if obj[0] == "table"]
        views = [obj for obj in objects if obj[0] == "view"]
        lines.append(f"  tables: {', '.join(obj[1] for obj in tables) or '(none)'}")
        if views:
            lines.append(f"  views: {', '.join(obj[1] for obj in views)}")
        for _type, name, sql in tables:
            lines.append("")
            lines.extend(describe_table(conn, name, sql))
    finally:
        conn.close()
    return lines


def format_structure_report(files: Sequence[Path]) -> str:
    """Render the structure of every given sqlite file."""
    lines = ["Dataset sqlite structure (opened read-only)", f"sqlite files found: {len(files)}"]
    for path in files:
        lines.append(f"  - {path.name}")
    for path in files:
        lines.append("")
        lines.append("=" * 72)
        lines.extend(describe_database(path))
    return "\n".join(lines) + "\n"


def run_structure(root: Path) -> str:
    """Dump the structure of every sqlite file in `dataset/` to `docs/inspection/structure.txt`."""
    report = format_structure_report(find_sqlite_files(dataset_dir(root)))
    write_text_lf(root / STRUCTURE_FILE, report)
    return report


# ---------------------------------------------------------------------------
# --ids-and-dates: date ranges, ID formats, primary keys, gold ID existence
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TableColumn:
    """Every value of one column in row order (None for NULL or an empty CSV cell)."""

    source: str  # sqlite table name, or CSV file name
    column: str
    values: tuple[str | None, ...]
    declared_pk: tuple[str, ...] = ()  # declared PRIMARY KEY columns of the table
    is_csv: bool = False

    @property
    def label(self) -> str:
        return f"{self.source}.{self.column}"


@dataclass(frozen=True)
class TableInfo:
    """Row count and declared key of one sqlite table."""

    name: str
    row_count: int
    declared_pk: tuple[str, ...]
    composite_distinct: int | None  # distinct key tuples when the declared key has 2+ columns


@dataclass
class InspectionData:
    """Everything `--ids-and-dates` reads from the Dataset."""

    tables: list[TableInfo] = field(default_factory=list)
    date_columns: list[TableColumn] = field(default_factory=list)
    id_columns: list[TableColumn] = field(default_factory=list)
    csv_row_counts: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class KeyFacts:
    """The two separate primary-key facts about one ID column."""

    rows: int
    non_null: int
    distinct: int
    declared_single: bool  # the table declares exactly this column as its PRIMARY KEY
    declared_composite: bool  # the column is one member of a declared composite PRIMARY KEY
    unique_non_null: bool  # non-null and distinct in every row

    @property
    def real_primary_key(self) -> bool:
        """This column alone identifies a row: declared single-column PK, or unique non-null."""
        return self.declared_single or self.unique_non_null


@dataclass(frozen=True)
class FormatStat:
    """One ID format (digit runs replaced by `N`) with its count."""

    shape: str
    count: int
    example: str
    min_width: int
    max_width: int
    min_number: int | None
    max_number: int | None


@dataclass(frozen=True)
class DateSummary:
    rows: int
    nulls: int
    earliest: str | None
    latest: str | None
    shapes: tuple[tuple[str, int], ...]
    invalid_count: int
    invalid_examples: tuple[str, ...]


@dataclass(frozen=True)
class GoldRefs:
    """The `source_id` values cited in `evidence_refs_json` of the gold file."""

    rows: int
    unreadable_rows: int
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class OwnerCheck:
    """How many cited IDs exist among the key values of one owner column."""

    label: str
    key_kind: str
    is_csv: bool
    found: int
    not_found: tuple[str, ...]


@dataclass(frozen=True)
class PrefixCheck:
    prefix: str | None  # None groups IDs that do not look like `<prefix>_<digits>`
    citations: int
    cited: tuple[str, ...]  # distinct cited IDs, sorted
    owners: tuple[OwnerCheck, ...]
    referenced_in: tuple[str, ...]  # non-key columns that also hold this prefix


ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
INVALID_EXAMPLE_LIMIT = 5


def is_id_column(name: str) -> bool:
    return name == "id" or name.endswith("_id")


def id_shape(value: str) -> str:
    """The ID format of a value: each run of digits becomes `N` (`scope_110` -> `scope_N`)."""
    return re.sub(r"\d+", "N", value)


def id_prefix(value: str) -> str | None:
    """The part before the trailing `_<digits>` (`ad-limit_01` -> `ad-limit`), else None."""
    match = re.fullmatch(r"(.+)_\d+", value)
    return match.group(1) if match else None


def key_facts(column: TableColumn) -> KeyFacts:
    present = [value for value in column.values if value is not None]
    rows = len(column.values)
    distinct = len(set(present))
    return KeyFacts(
        rows=rows,
        non_null=len(present),
        distinct=distinct,
        declared_single=column.declared_pk == (column.column,),
        declared_composite=column.column in column.declared_pk and len(column.declared_pk) > 1,
        unique_non_null=rows > 0 and len(present) == rows and distinct == rows,
    )


def format_stats(values: Iterable[str]) -> list[FormatStat]:
    """Group values by derived format. Largest group first."""
    groups: dict[str, list[str]] = {}
    for value in values:
        groups.setdefault(id_shape(value), []).append(value)
    stats: list[FormatStat] = []
    for shape, items in groups.items():
        runs = [re.findall(r"\d+", item) for item in items]
        widths = [len(run) for item_runs in runs for run in item_runs]
        numbers = [int(item_runs[0]) for item_runs in runs if len(item_runs) == 1]
        stats.append(
            FormatStat(
                shape=shape,
                count=len(items),
                example=items[0],
                min_width=min(widths, default=0),
                max_width=max(widths, default=0),
                min_number=min(numbers) if numbers else None,
                max_number=max(numbers) if numbers else None,
            )
        )
    stats.sort(key=lambda stat: (-stat.count, stat.shape))
    return stats


def summarize_dates(values: Sequence[str | None]) -> DateSummary:
    """Earliest and latest valid `YYYY-MM-DD` date, null count, and any non-ISO values."""
    valid: list[date] = []
    invalid: list[str] = []
    shapes: Counter[str] = Counter()
    nulls = 0
    for value in values:
        if value is None:
            nulls += 1
            continue
        shapes[re.sub(r"\d", "N", value)] += 1
        if ISO_DATE.fullmatch(value):
            try:
                valid.append(date.fromisoformat(value))
                continue
            except ValueError:
                pass
        invalid.append(value)
    return DateSummary(
        rows=len(values),
        nulls=nulls,
        earliest=min(valid).isoformat() if valid else None,
        latest=max(valid).isoformat() if valid else None,
        shapes=tuple(sorted(shapes.items(), key=lambda item: (-item[1], item[0]))),
        invalid_count=len(invalid),
        invalid_examples=tuple(sorted(set(invalid))[:INVALID_EXAMPLE_LIMIT]),
    )


def _text_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def load_sqlite_file(path: Path, data: InspectionData) -> None:
    """Read the date and ID columns of every table in one sqlite file (read-only)."""
    conn = open_readonly(path)
    try:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
            )
        ]
        for name in names:
            info = conn.execute(
                "SELECT name, pk FROM pragma_table_info(?) ORDER BY cid", (name,)
            ).fetchall()
            pk = tuple(str(col) for col, position in sorted(info, key=lambda c: c[1]) if position)
            table = quote_identifier(name)
            row_count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            composite_distinct: int | None = None
            if len(pk) > 1:
                key_list = ", ".join(quote_identifier(col) for col in pk)
                composite_distinct = conn.execute(
                    f"SELECT COUNT(*) FROM (SELECT DISTINCT {key_list} FROM {table})"
                ).fetchone()[0]
            data.tables.append(TableInfo(name, row_count, pk, composite_distinct))
            wanted = [
                str(col)
                for col, _position in info
                if col in SQLITE_DATE_COLUMNS or is_id_column(str(col))
            ]
            if not wanted:
                continue
            select_list = ", ".join(quote_identifier(col) for col in wanted)
            rows = conn.execute(f"SELECT {select_list} FROM {table}").fetchall()
            for index, col in enumerate(wanted):
                column = TableColumn(
                    name, col, tuple(_text_or_none(row[index]) for row in rows), pk
                )
                if col in SQLITE_DATE_COLUMNS:
                    data.date_columns.append(column)
                else:
                    data.id_columns.append(column)
    finally:
        conn.close()


def read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str | None]]]:
    """Read a CSV as UTF-8 (a leading BOM is dropped). Returns the header and the rows."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [dict(row) for row in reader]
        return list(reader.fieldnames or []), rows


def load_request_csv(path: Path, data: InspectionData) -> None:
    """Read the `as_of`, `decision_deadline` and ID columns of one request CSV."""
    header, rows = read_csv_rows(path)
    data.csv_row_counts[path.name] = len(rows)
    for col in header:
        if col not in CSV_DATE_COLUMNS and not is_id_column(col):
            continue
        values = tuple((row.get(col) or None) for row in rows)
        column = TableColumn(path.name, col, values, is_csv=True)
        if col in CSV_DATE_COLUMNS:
            data.date_columns.append(column)
        else:
            data.id_columns.append(column)


def load_inspection_data(dataset: Path) -> InspectionData:
    data = InspectionData()
    for sqlite_path in find_sqlite_files(dataset):
        load_sqlite_file(sqlite_path, data)
    for csv_name in REQUEST_CSV_NAMES:
        csv_path = dataset / csv_name
        if csv_path.is_file():
            load_request_csv(csv_path, data)
        else:
            data.notes.append(f"MISSING FILE: {csv_name}")
    return data


def read_gold_refs(path: Path) -> GoldRefs:
    """Collect every `source_id` cited in `evidence_refs_json` (duplicates kept)."""
    _header, rows = read_csv_rows(path)
    source_ids: list[str] = []
    unreadable = 0
    for row in rows:
        try:
            refs = json.loads(row.get("evidence_refs_json") or "")
        except json.JSONDecodeError:
            unreadable += 1
            continue
        if not isinstance(refs, list):
            unreadable += 1
            continue
        for ref in refs:
            if isinstance(ref, dict) and isinstance(ref.get("source_id"), str):
                source_ids.append(ref["source_id"])
    return GoldRefs(rows=len(rows), unreadable_rows=unreadable, source_ids=tuple(source_ids))


def _key_kind(facts: KeyFacts) -> str:
    if facts.declared_single:
        return "declared PRIMARY KEY"
    if facts.unique_non_null:
        return "unique non-null (not declared)"
    return "member of a declared composite PRIMARY KEY (distinct values only)"


def check_gold_ids(
    source_ids: Sequence[str], id_columns: Sequence[TableColumn]
) -> list[PrefixCheck]:
    """Look up each cited ID among the key values of the column that owns its prefix.

    The owner of a prefix is every column holding that prefix which is a real primary key.
    Only when there is none do declared composite-key members count as owners.
    """
    by_prefix: dict[str | None, list[str]] = {}
    for source_id in source_ids:
        by_prefix.setdefault(id_prefix(source_id), []).append(source_id)
    checks: list[PrefixCheck] = []
    for prefix in sorted(by_prefix, key=lambda item: (item is None, item or "")):
        cited = sorted(set(by_prefix[prefix]))
        matching = [
            column
            for column in id_columns
            if prefix is not None
            and any(value is not None and id_prefix(value) == prefix for value in column.values)
        ]
        owners = [column for column in matching if key_facts(column).real_primary_key]
        if not owners:
            owners = [column for column in matching if key_facts(column).declared_composite]
        owner_labels = {column.label for column in owners}
        owner_checks: list[OwnerCheck] = []
        for column in owners:
            present = {value for value in column.values if value is not None}
            missing = tuple(item for item in cited if item not in present)
            owner_checks.append(
                OwnerCheck(
                    label=column.label,
                    key_kind="listed in CSV, unique non-null"
                    if column.is_csv
                    else _key_kind(key_facts(column)),
                    is_csv=column.is_csv,
                    found=len(cited) - len(missing),
                    not_found=missing,
                )
            )
        checks.append(
            PrefixCheck(
                prefix=prefix,
                citations=len(by_prefix[prefix]),
                cited=tuple(cited),
                owners=tuple(owner_checks),
                referenced_in=tuple(
                    column.label for column in matching if column.label not in owner_labels
                ),
            )
        )
    return checks


def _format_date_line(label: str, summary: DateSummary) -> str:
    shapes = ", ".join(f"{shape} x{count}" for shape, count in summary.shapes) or "(none)"
    line = (
        f"{label}: rows={summary.rows} null={summary.nulls} "
        f"earliest={summary.earliest or '-'} latest={summary.latest or '-'} "
        f"shapes=[{shapes}]"
    )
    if summary.invalid_count:
        line += (
            f" NON-ISO={summary.invalid_count} "
            f"(examples: {', '.join(summary.invalid_examples)})"
        )
    return line


def _format_stat_line(stat: FormatStat) -> str:
    width = (
        str(stat.min_width)
        if stat.min_width == stat.max_width
        else f"{stat.min_width}-{stat.max_width}"
    )
    number = (
        f", number {stat.min_number}..{stat.max_number}" if stat.min_number is not None else ""
    )
    return f"{stat.shape} x{stat.count} (digit width {width}{number}, e.g. {stat.example})"


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def format_date_section(data: InspectionData) -> list[str]:
    lines = ["1. DATE RANGES", "=" * 72]
    groups = (
        ("publication and delivery dates in sqlite", False),
        ("as_of and decision_deadline in the request CSV files", True),
    )
    for title, is_csv in groups:
        lines.append("")
        lines.append(f"-- {title}")
        columns = [column for column in data.date_columns if column.is_csv == is_csv]
        if not columns:
            lines.append("(no such columns found)")
        for column in columns:
            lines.append(_format_date_line(column.label, summarize_dates(column.values)))
    return lines


def format_id_section(data: InspectionData) -> list[str]:
    lines = ["2. ID COLUMNS: FORMATS AND PRIMARY KEYS", "=" * 72]
    lines.append("An ID column is any column named `id` or ending in `_id`.")
    lines.append(
        "Two facts are reported separately: (a) declared PRIMARY KEY in the table schema, "
        "(b) unique non-null values in every row."
    )
    lines.append(
        "real primary key = (a) single-column PRIMARY KEY, or (b). CSV files declare no key, "
        "so only (b) applies to them."
    )
    for column in data.id_columns:
        facts = key_facts(column)
        lines.append("")
        lines.append(column.label)
        lines.append(
            f"  rows={facts.rows} non-null={facts.non_null} "
            f"null={facts.rows - facts.non_null} distinct={facts.distinct}"
        )
        if column.is_csv:
            declared = "n/a (CSV has no schema)"
        elif facts.declared_single:
            declared = "yes (single-column PRIMARY KEY)"
        elif facts.declared_composite:
            declared = f"part of composite PRIMARY KEY ({', '.join(column.declared_pk)})"
        else:
            declared = "no"
        lines.append(f"  declared PRIMARY KEY: {declared}")
        lines.append(f"  unique and non-null in every row: {_yes_no(facts.unique_non_null)}")
        lines.append(f"  real primary key by itself: {_yes_no(facts.real_primary_key)}")
        present = [value for value in column.values if value is not None]
        lines.append("  formats seen:")
        for stat in format_stats(present):
            lines.append(f"    {_format_stat_line(stat)}")
    lines.append("")
    lines.append("Declared composite keys (distinct key tuples versus rows):")
    composites = [table for table in data.tables if table.composite_distinct is not None]
    for table in composites:
        lines.append(
            f"  {table.name}: PRIMARY KEY ({', '.join(table.declared_pk)}) "
            f"distinct tuples={table.composite_distinct} rows={table.row_count}"
        )
    if not composites:
        lines.append("  (none)")
    return lines


def format_summary_section(data: InspectionData) -> list[str]:
    lines = ["3. ID FORMATS ACROSS THE WHOLE DATASET", "=" * 72]
    lines.append(
        "occurrences counts every cell in every ID column (foreign-key columns repeat IDs); "
        "distinct IDs counts each ID once."
    )
    occurrences: Counter[str] = Counter()
    distinct: dict[str, set[str]] = {}
    where: dict[str, list[str]] = {}
    for column in data.id_columns:
        for value in column.values:
            if value is None:
                continue
            shape = id_shape(value)
            occurrences[shape] += 1
            distinct.setdefault(shape, set()).add(value)
            if column.label not in where.setdefault(shape, []):
                where[shape].append(column.label)
    lines.append("")
    for shape, count in sorted(occurrences.items(), key=lambda item: (-item[1], item[0])):
        lines.append(
            f"{shape}: occurrences={count} distinct IDs={len(distinct[shape])} "
            f"columns: {', '.join(where[shape])}"
        )
    lines.append("")
    lines.append("Cross-check against the formats named in requirement 1.9:")
    all_ids = {value for column in data.id_columns for value in column.values if value}
    for prefix in EXPECTED_ID_PREFIXES:
        ids = [value for value in all_ids if id_prefix(value) == prefix]
        shapes = sorted({id_shape(value) for value in ids})
        if ids:
            lines.append(
                f"  {prefix}_N: seen, {len(ids)} distinct IDs, derived format(s): "
                f"{', '.join(shapes)}"
            )
        else:
            lines.append(f"  {prefix}_N: NOT SEEN in any ID column")
    other_prefixes = {id_prefix(value) for value in all_ids}
    extra = sorted(
        item for item in other_prefixes if item is not None and item not in EXPECTED_ID_PREFIXES
    )
    unmatched = sorted(value for value in all_ids if id_prefix(value) is None)
    lines.append(f"  other `<prefix>_N` formats seen: {', '.join(extra) or 'none'}")
    lines.append(f"  IDs not of the form `<prefix>_N`: {len(unmatched)}")
    return lines


def format_gold_section(
    gold: GoldRefs | None, checks: Sequence[PrefixCheck], gold_name: str
) -> list[str]:
    lines = ["4. GOLD FILE IDS VERSUS PRIMARY-KEY VALUES", "=" * 72]
    if gold is None:
        lines.append(f"MISSING FILE: {gold_name} (gold ID existence not checked)")
        return lines
    distinct_ids = len(set(gold.source_ids))
    lines.append(
        f"{gold_name}: rows={gold.rows} rows with unreadable evidence_refs_json="
        f"{gold.unreadable_rows} citations={len(gold.source_ids)} distinct IDs={distinct_ids}"
    )
    lines.append(
        "Each cited ID is looked up among the values of the column that is the real primary "
        "key for its prefix. Counts are distinct IDs."
    )
    for check in checks:
        lines.append("")
        name = f"{check.prefix}_N" if check.prefix is not None else "(not <prefix>_N)"
        lines.append(
            f"prefix {name}: citations={check.citations} distinct IDs={len(check.cited)}"
        )
        if not check.owners:
            lines.append("  NO TABLE OR CSV holds these IDs as a primary key")
            lines.append(f"  not found: {', '.join(check.cited[:NOT_FOUND_LIST_LIMIT])}")
        sqlite_owned = any(not owner.is_csv for owner in check.owners)
        for owner in check.owners:
            lines.append(f"  maps to {owner.label} ({owner.key_kind})")
            lines.append(f"    found={owner.found} not found={len(owner.not_found)}")
            if owner.not_found:
                shown = ", ".join(owner.not_found[:NOT_FOUND_LIST_LIMIT])
                more = len(owner.not_found) - NOT_FOUND_LIST_LIMIT
                lines.append(f"    not found (up to {NOT_FOUND_LIST_LIMIT}): {shown}")
                if more > 0:
                    lines.append(f"    ... and {more} more")
        if check.owners and not sqlite_owned:
            lines.append("  NOTE: not a primary key in any sqlite table; records come from CSV")
        if check.referenced_in:
            refs = ", ".join(check.referenced_in)
            lines.append(f"  also appears as non-key reference in: {refs}")
    return lines


def format_ids_and_dates_report(
    data: InspectionData, gold: GoldRefs | None, gold_name: str = GOLD_FILE_NAME
) -> str:
    """Render the whole `--ids-and-dates` report."""
    lines = ["Dataset ID formats, primary keys and date ranges (sqlite opened read-only)"]
    lines.append("sqlite tables:")
    for table in data.tables:
        key = ", ".join(table.declared_pk) or "(none declared)"
        lines.append(f"  {table.name}: rows={table.row_count} declared PRIMARY KEY: {key}")
    for csv_name, count in data.csv_row_counts.items():
        lines.append(f"  {csv_name}: rows={count}")
    lines.extend(f"  {note}" for note in data.notes)
    checks = check_gold_ids(gold.source_ids, data.id_columns) if gold is not None else []
    for section in (
        format_date_section(data),
        format_id_section(data),
        format_summary_section(data),
        format_gold_section(gold, checks, gold_name),
    ):
        lines.append("")
        lines.extend(section)
    return "\n".join(lines) + "\n"


def run_ids_and_dates(root: Path) -> str:
    """Write `docs/inspection/ids_and_dates.txt` from the Dataset and return the report."""
    dataset = dataset_dir(root)
    data = load_inspection_data(dataset)
    gold_path = dataset / GOLD_FILE_NAME
    gold = read_gold_refs(gold_path) if gold_path.is_file() else None
    report = format_ids_and_dates_report(data, gold)
    write_text_lf(root / IDS_AND_DATES_FILE, report)
    return report


# ---------------------------------------------------------------------------
# --media: media inventory, ads.media_path mapping, video_segment_metrics references
# ---------------------------------------------------------------------------

VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".mpg", ".mpeg"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"})
NO_EXTENSION = "(none)"
TOP_LEVEL_BRAND = "(directly in media/)"
MEDIA_EXAMPLE_LIMIT = 20
MIB = 1024 * 1024

# Resolution statuses of one `ads.media_path` value.
STATUS_EMPTY = "empty"
STATUS_EXACT = "exists, relative to dataset/"
STATUS_MEDIA_RELATIVE = "exists, relative to dataset/media/ only"
STATUS_CASE_ONLY = "exists only when upper/lower case is ignored"
STATUS_MISSING = "missing"

# Reads the duration in milliseconds from a video file, or None when not determined.
DurationReader = Callable[[Path], int | None]


@dataclass(frozen=True)
class MediaFile:
    """One file under `dataset/media/`."""

    rel: str  # path relative to `dataset/`, with `/` separators (for example `media/att/a.jpg`)
    path: Path
    brand: str  # top-level folder under `media/`
    extension: str  # lower-case with the dot, or `(none)`
    size: int

    @property
    def kind(self) -> str:
        return media_kind(self.extension)


@dataclass(frozen=True)
class MediaResolution:
    status: str
    file: MediaFile | None


@dataclass(frozen=True)
class AdMedia:
    ad_id: str
    media_path: str
    ad_source: str


@dataclass(frozen=True)
class SegmentRow:
    segment_report_id: str
    delivery_id: str
    start_ms: int
    end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int


@dataclass
class MediaDbData:
    """The rows `--media` reads from `ads`, `delivery_report` and `video_segment_metrics`."""

    ads: list[AdMedia] = field(default_factory=list)
    delivery_ad: dict[str, str] = field(default_factory=dict)
    segments: list[SegmentRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MediaIndex:
    """Lookup of the real files by exact path and by case-folded path."""

    exact: dict[str, MediaFile]
    folded: dict[str, MediaFile]


@dataclass(frozen=True)
class AdMediaStats:
    total_ads: int
    statuses: Counter[str]  # per ad; with several paths the weakest path decides
    status_by_source: Counter[tuple[str, str]]
    path_statuses: Counter[str]  # per individual path (a value can hold several, one per line)
    multi_path_ads: int
    max_paths_in_one_ad: int
    extensions: Counter[str]  # extensions of non-empty paths
    kinds: Counter[str]  # image / video / other, for non-empty paths
    referenced: frozenset[str]  # `MediaFile.rel` of every file some ad points at
    distinct_paths: int
    ads_sharing_a_file: int  # ads whose resolved file is also used by another ad
    missing_examples: tuple[str, ...]
    prefixes: Counter[str]  # first path segment of non-empty values
    backslashes: int
    absolute: int
    dot_prefixed: int
    with_upper_case: int
    with_space: int
    non_ascii: int


@dataclass(frozen=True)
class VideoDuration:
    rel: str
    duration_ms: int | None
    max_end_ms: int  # latest segment end over every delivery that reaches this video
    deliveries: int
    ads: int


@dataclass(frozen=True)
class OffsetDelivery:
    """A delivery whose first segment does not start at 0 ms."""

    delivery_id: str
    ad_id: str
    ad_source: str
    rel: str
    first_start_ms: int
    last_end_ms: int
    video_duration_ms: int | None


@dataclass(frozen=True)
class SegmentAnalysis:
    different_boundary_ads: tuple[str, ...]
    offset_deliveries: tuple[OffsetDelivery, ...]
    offset_start_values: Counter[int]
    ads_mixing_start_offsets: int  # ads with deliveries both at and not at 0 ms
    deliveries_end_after_duration: int
    rows: int
    distinct_deliveries: int
    deliveries_without_report: int
    distinct_ads: int
    ads_not_found: int
    row_outcomes: Counter[str]
    distinct_videos: int  # distinct existing files reached
    video_kinds: Counter[str]  # per distinct file reached: video / image / other
    video_extensions: Counter[str]
    min_start_ms: int | None
    max_end_ms: int | None
    length_stats: tuple[int, float, int] | None  # min, median, max segment length (ms)
    common_lengths: tuple[tuple[int, int], ...]
    layouts: Counter[str]  # per delivery: how its segments sit on the timeline
    ads_with_several_deliveries: int
    ads_with_different_boundaries: int
    videos_shared_by_several_ads: int
    durations: tuple[VideoDuration, ...]
    segment_end_after_duration: tuple[VideoDuration, ...]
    duration_not_determined: int


def media_kind(extension: str) -> str:
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    return "other"


def _fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def scan_media(dataset: Path) -> list[MediaFile]:
    """Every file below `dataset/media/`, sorted by path. Only names and sizes are read."""
    media = dataset / "media"
    if not media.is_dir():
        return []
    files: list[MediaFile] = []
    for path in sorted(media.rglob("*")):
        if not path.is_file():
            continue
        parts = path.relative_to(media).parts
        extension = path.suffix.lower() or NO_EXTENSION
        files.append(
            MediaFile(
                rel=path.relative_to(dataset).as_posix(),
                path=path,
                brand=parts[0] if len(parts) > 1 else TOP_LEVEL_BRAND,
                extension=extension,
                size=path.stat().st_size,
            )
        )
    return files


def build_media_index(files: Iterable[MediaFile]) -> MediaIndex:
    items = list(files)
    exact = {unicodedata.normalize("NFC", item.rel): item for item in items}
    folded = {_fold(item.rel): item for item in items}
    return MediaIndex(exact=exact, folded=folded)


def resolve_media_path(media_path: str, index: MediaIndex) -> MediaResolution:
    """Map one `ads.media_path` value to a real file.

    Tried in order: relative to `dataset/` (exact case), relative to `dataset/media/`
    (exact case), then both again ignoring upper/lower case. Backslashes count as `/`.
    """
    text = media_path.strip()
    if not text:
        return MediaResolution(STATUS_EMPTY, None)
    normal = unicodedata.normalize("NFC", text.replace("\\", "/"))
    while normal.startswith("./"):
        normal = normal[2:]
    from_dataset = normal.lstrip("/")
    from_media = "media/" + from_dataset
    for candidate, status in ((from_dataset, STATUS_EXACT), (from_media, STATUS_MEDIA_RELATIVE)):
        found = index.exact.get(candidate)
        if found is not None:
            return MediaResolution(status, found)
    for candidate in (from_dataset, from_media):
        found = index.folded.get(_fold(candidate))
        if found is not None:
            return MediaResolution(STATUS_CASE_ONLY, found)
    return MediaResolution(STATUS_MISSING, None)


def _read_box_header(handle: BinaryIO, pos: int, end: int) -> tuple[bytes, int, int] | None:
    """Return (type, header size, total size) of the MP4 box at `pos`, or None."""
    handle.seek(pos)
    header = handle.read(8)
    if len(header) < 8:
        return None
    size, box_type = struct.unpack(">I4s", header)
    header_size = 8
    if size == 1:
        large = handle.read(8)
        if len(large) < 8:
            return None
        size = struct.unpack(">Q", large)[0]
        header_size = 16
    elif size == 0:
        size = end - pos
    if size < header_size:
        return None
    return box_type, header_size, size


def _find_mvhd_duration(handle: BinaryIO, start: int, end: int) -> int | None:
    pos = start
    while pos + 8 <= end:
        box = _read_box_header(handle, pos, end)
        if box is None:
            return None
        box_type, header_size, size = box
        body = pos + header_size
        box_end = min(pos + size, end)
        if box_type == b"moov":
            found = _find_mvhd_duration(handle, body, box_end)
            if found is not None:
                return found
        elif box_type == b"mvhd":
            handle.seek(body)
            version = handle.read(1)
            handle.read(3)  # flags
            if version == b"\x01":
                handle.read(16)  # creation and modification time (64-bit)
                raw = handle.read(12)
                if len(raw) < 12:
                    return None
                timescale, duration = struct.unpack(">IQ", raw)
            else:
                handle.read(8)  # creation and modification time (32-bit)
                raw = handle.read(8)
                if len(raw) < 8:
                    return None
                timescale, duration = struct.unpack(">II", raw)
            return duration * 1000 // timescale if timescale else None
        pos += size
    return None


def read_mp4_duration_ms(path: Path) -> int | None:
    """Duration from the `mvhd` box of an MP4/MOV file (headers only), or None."""
    try:
        with path.open("rb") as handle:
            return _find_mvhd_duration(handle, 0, path.stat().st_size)
    except (OSError, struct.error):
        return None


def extension_counts(files: Iterable[MediaFile]) -> Counter[str]:
    return Counter(item.extension for item in files)


def split_media_paths(value: str) -> list[str]:
    """An `ads.media_path` value holds one path, or several paths one per line (a carousel)."""
    return [line.strip() for line in value.splitlines() if line.strip()]


_STATUS_ORDER = (STATUS_MISSING, STATUS_CASE_ONLY, STATUS_MEDIA_RELATIVE, STATUS_EXACT)


def _weakest_status(resolutions: Sequence[MediaResolution]) -> str:
    found = {resolution.status for resolution in resolutions}
    return next(status for status in _STATUS_ORDER if status in found)


def analyze_ad_media(ads: Sequence[AdMedia], index: MediaIndex) -> AdMediaStats:
    statuses: Counter[str] = Counter()
    by_source: Counter[tuple[str, str]] = Counter()
    extensions: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    prefixes: Counter[str] = Counter()
    paths_seen: set[str] = set()
    file_use: Counter[str] = Counter()
    missing: list[str] = []
    style = Counter[str]()
    path_statuses: Counter[str] = Counter()
    users_of_file: dict[str, set[str]] = {}
    multi_path_ads = 0
    max_paths = 0
    for ad in ads:
        paths = split_media_paths(ad.media_path)
        max_paths = max(max_paths, len(paths))
        multi_path_ads += len(paths) > 1
        resolutions = [resolve_media_path(path, index) for path in paths]
        ad_status = STATUS_EMPTY if not paths else _weakest_status(resolutions)
        statuses[ad_status] += 1
        by_source[(ad.ad_source, ad_status)] += 1
        for text, resolution in zip(paths, resolutions, strict=True):
            path_statuses[resolution.status] += 1
            paths_seen.add(text)
            extension = Path(text.replace("\\", "/")).suffix.lower() or NO_EXTENSION
            extensions[extension] += 1
            kinds[media_kind(extension)] += 1
            prefixes[re.sub(r"^(\./|/)+", "", text.replace("\\", "/")).split("/")[0]] += 1
            style["backslash"] += "\\" in text
            style["absolute"] += text.startswith(("/", "\\")) or bool(re.match(r"[A-Za-z]:", text))
            style["dot"] += text.startswith("./")
            style["upper"] += text != text.lower()
            style["space"] += " " in text
            style["non_ascii"] += not text.isascii()
            if resolution.file is not None:
                file_use[resolution.file.rel] += 1
                users_of_file.setdefault(resolution.file.rel, set()).add(ad.ad_id)
            elif resolution.status == STATUS_MISSING:
                missing.append(text)
    shared_ads = {
        ad_id for users in users_of_file.values() if len(users) > 1 for ad_id in users
    }
    return AdMediaStats(
        total_ads=len(ads),
        statuses=statuses,
        status_by_source=by_source,
        path_statuses=path_statuses,
        multi_path_ads=multi_path_ads,
        max_paths_in_one_ad=max_paths,
        extensions=extensions,
        kinds=kinds,
        referenced=frozenset(file_use),
        distinct_paths=len(paths_seen),
        ads_sharing_a_file=len(shared_ads),
        missing_examples=tuple(missing[:MEDIA_EXAMPLE_LIMIT]),
        prefixes=prefixes,
        backslashes=style["backslash"],
        absolute=style["absolute"],
        dot_prefixed=style["dot"],
        with_upper_case=style["upper"],
        with_space=style["space"],
        non_ascii=style["non_ascii"],
    )


def _segment_layout(rows: Sequence[SegmentRow]) -> str:
    ordered = sorted(rows, key=lambda row: (row.start_ms, row.end_ms))
    starts = "starts at 0" if ordered[0].start_ms == 0 else "does not start at 0"
    pairs = list(zip(ordered, ordered[1:], strict=False))
    overlap = any(nxt.start_ms < prev.end_ms for prev, nxt in pairs)
    gap = any(nxt.start_ms > prev.end_ms for prev, nxt in pairs)
    parts = [starts]
    if overlap:
        parts.append("has overlaps")
    if gap:
        parts.append("has gaps")
    if not overlap and not gap:
        parts.append("tiles with no gaps or overlaps")
    return ", ".join(parts)


def analyze_segments(
    db: MediaDbData,
    index: MediaIndex,
    ads_by_id: dict[str, AdMedia],
    duration_reader: DurationReader = read_mp4_duration_ms,
) -> SegmentAnalysis:
    outcomes: Counter[str] = Counter()
    by_delivery: dict[str, list[SegmentRow]] = {}
    reached: dict[str, MediaFile] = {}
    delivery_file: dict[str, str] = {}
    for row in db.segments:
        by_delivery.setdefault(row.delivery_id, []).append(row)
    for delivery_id, rows in by_delivery.items():
        ad_id = db.delivery_ad.get(delivery_id)
        if ad_id is None:
            outcome = "delivery_id not in delivery_report"
            file: MediaFile | None = None
        elif ad_id not in ads_by_id:
            outcome = "delivery_report.ad_id not in ads"
            file = None
        else:
            paths = split_media_paths(ads_by_id[ad_id].media_path)
            resolution = (
                resolve_media_path(paths[0], index)
                if paths
                else MediaResolution(STATUS_EMPTY, None)
            )
            file = resolution.file
            if resolution.status == STATUS_EMPTY:
                outcome = "ad has an empty media_path"
            elif file is None:
                outcome = "ad media_path points at a missing file"
            elif file.kind != "video":
                outcome = f"ends at an existing file that is not a video type ({file.extension})"
            else:
                outcome = "ends at an existing video file"
        outcomes[outcome] += len(rows)
        if file is not None:
            reached[file.rel] = file
            delivery_file[delivery_id] = file.rel
    ad_ids = {db.delivery_ad[d] for d in by_delivery if d in db.delivery_ad}
    lengths = [row.end_ms - row.start_ms for row in db.segments]
    length_stats = (
        (min(lengths), float(statistics.median(lengths)), max(lengths)) if lengths else None
    )
    layouts: Counter[str] = Counter(_segment_layout(rows) for rows in by_delivery.values())
    # Several deliveries of one ad that have segment rows.
    deliveries_of_ad: dict[str, list[str]] = {}
    for delivery_id in by_delivery:
        ad_id = db.delivery_ad.get(delivery_id)
        if ad_id is not None:
            deliveries_of_ad.setdefault(ad_id, []).append(delivery_id)
    several = {ad: ids for ad, ids in deliveries_of_ad.items() if len(ids) > 1}
    different_ads: list[str] = []
    for ad_key, ids in sorted(several.items()):
        shapes = {
            tuple(sorted((r.start_ms, r.end_ms) for r in by_delivery[delivery_id]))
            for delivery_id in ids
        }
        if len(shapes) > 1:
            different_ads.append(ad_key)
    different = len(different_ads)
    ads_of_video: dict[str, set[str]] = {}
    for delivery_id, rel in delivery_file.items():
        ads_of_video.setdefault(rel, set()).add(db.delivery_ad[delivery_id])
    max_end: dict[str, int] = {}
    for delivery_id, rel in delivery_file.items():
        end = max(row.end_ms for row in by_delivery[delivery_id])
        max_end[rel] = max(max_end.get(rel, 0), end)
    durations = tuple(
        VideoDuration(
            rel=rel,
            duration_ms=(
                duration_reader(reached[rel].path) if reached[rel].kind == "video" else None
            ),
            max_end_ms=max_end[rel],
            deliveries=sum(1 for value in delivery_file.values() if value == rel),
            ads=len(ads_of_video[rel]),
        )
        for rel in sorted(reached)
    )
    duration_of = {item.rel: item.duration_ms for item in durations}
    span: dict[str, tuple[int, int]] = {}
    offsets: list[OffsetDelivery] = []
    end_after = 0
    for delivery_id, rel in delivery_file.items():
        rows = by_delivery[delivery_id]
        first = min(row.start_ms for row in rows)
        last = max(row.end_ms for row in rows)
        span[delivery_id] = (first, last)
        total = duration_of[rel]
        if total is not None and last > total:
            end_after += 1
        if first != 0:
            ad_id = db.delivery_ad[delivery_id]
            offsets.append(
                OffsetDelivery(
                    delivery_id, ad_id, ads_by_id[ad_id].ad_source, rel, first, last, total
                )
            )
    starts_of_ad: dict[str, set[bool]] = {}
    for delivery_id, (first, _last) in span.items():
        starts_of_ad.setdefault(db.delivery_ad[delivery_id], set()).add(first == 0)
    return SegmentAnalysis(
        different_boundary_ads=tuple(different_ads),
        offset_deliveries=tuple(offsets),
        offset_start_values=Counter(item.first_start_ms for item in offsets),
        ads_mixing_start_offsets=sum(1 for flags in starts_of_ad.values() if len(flags) > 1),
        deliveries_end_after_duration=end_after,
        rows=len(db.segments),
        distinct_deliveries=len(by_delivery),
        deliveries_without_report=sum(1 for d in by_delivery if d not in db.delivery_ad),
        distinct_ads=len(ad_ids),
        ads_not_found=sum(1 for ad in ad_ids if ad not in ads_by_id),
        row_outcomes=outcomes,
        distinct_videos=len(reached),
        video_kinds=Counter(item.kind for item in reached.values()),
        video_extensions=Counter(item.extension for item in reached.values()),
        min_start_ms=min((row.start_ms for row in db.segments), default=None),
        max_end_ms=max((row.end_ms for row in db.segments), default=None),
        length_stats=length_stats,
        common_lengths=tuple(Counter(lengths).most_common(5)),
        layouts=layouts,
        ads_with_several_deliveries=len(several),
        ads_with_different_boundaries=different,
        videos_shared_by_several_ads=sum(1 for ads in ads_of_video.values() if len(ads) > 1),
        durations=durations,
        segment_end_after_duration=tuple(
            item
            for item in durations
            if item.duration_ms is not None and item.max_end_ms > item.duration_ms
        ),
        duration_not_determined=sum(1 for item in durations if item.duration_ms is None),
    )


def load_media_db(dataset: Path) -> MediaDbData:
    """Read ads, delivery_report and video_segment_metrics (each opened read-only)."""
    data = MediaDbData()
    queries = (
        ("ads.sqlite", "SELECT ad_id, media_path, ad_source FROM ads ORDER BY ad_id"),
        ("delivery_report.sqlite", "SELECT delivery_id, ad_id FROM delivery_report"),
        (
            "video_segment_metrics.sqlite",
            "SELECT segment_report_id, delivery_id, segment_start_ms, segment_end_ms, "
            "playbacks_at_start, playbacks_at_end FROM video_segment_metrics "
            "ORDER BY segment_report_id",
        ),
    )
    for file_name, query in queries:
        path = dataset / file_name
        if not path.is_file():
            data.notes.append(f"MISSING FILE: {file_name}")
            continue
        conn = open_readonly(path)
        try:
            rows = conn.execute(query).fetchall()
        finally:
            conn.close()
        if file_name == "ads.sqlite":
            data.ads = [AdMedia(str(r[0]), str(r[1] or ""), str(r[2])) for r in rows]
        elif file_name == "delivery_report.sqlite":
            data.delivery_ad = {str(r[0]): str(r[1]) for r in rows}
        else:
            data.segments = [
                SegmentRow(str(r[0]), str(r[1]), int(r[2]), int(r[3]), int(r[4]), int(r[5]))
                for r in rows
            ]
    return data


def _mib(size: int) -> str:
    return f"{size / MIB:.2f} MiB ({size} bytes)"


def _counter_line(counter: Counter[str]) -> str:
    return ", ".join(f"{key} x{count}" for key, count in sorted(counter.items())) or "(none)"


def format_inventory_section(files: Sequence[MediaFile]) -> list[str]:
    lines = ["1. MEDIA FILES UNDER dataset/media/", "=" * 72]
    lines.append(f"files: {len(files)}   total size: {_mib(sum(item.size for item in files))}")
    lines.append("by extension (lower-cased):")
    for extension, count in sorted(extension_counts(files).items()):
        size = sum(item.size for item in files if item.extension == extension)
        lines.append(f"  {extension}: {count} files, {_mib(size)}, type={media_kind(extension)}")
    kinds = Counter(item.kind for item in files)
    lines.append(f"by type: {_counter_line(kinds)}")
    raw = Counter(item.path.suffix for item in files)
    if len(raw) != len(extension_counts(files)):
        lines.append(f"extensions as written (case differs): {_counter_line(raw)}")
    lines.append("")
    brands = sorted({item.brand for item in files})
    lines.append(f"top-level brand folders: {len(brands)}")
    for brand in brands:
        own = [item for item in files if item.brand == brand]
        by_ext = _counter_line(extension_counts(own))
        lines.append(f"  {brand}: {len(own)} files, {_mib(sum(i.size for i in own))}; {by_ext}")
    return lines


def format_ad_section(files: Sequence[MediaFile], stats: AdMediaStats) -> list[str]:
    lines = ["2. HOW ads.media_path MAPS TO FILES", "=" * 72]
    non_empty = stats.total_ads - stats.statuses[STATUS_EMPTY]
    lines.append(f"ads: {stats.total_ads}")
    lines.append(f"  with a non-empty media_path: {non_empty}")
    lines.append(f"  with an empty media_path: {stats.statuses[STATUS_EMPTY]}")
    for status in (STATUS_EXACT, STATUS_MEDIA_RELATIVE, STATUS_CASE_ONLY, STATUS_MISSING):
        lines.append(f"  {status}: {stats.statuses[status]}")
    lines.append(
        "  (a value may hold several paths, one per line; an ad with several paths counts under "
        "its weakest path: missing, then case-only, then media-relative, then exact)"
    )
    lines.append(
        f"ads whose media_path holds several paths (one per line): {stats.multi_path_ads} "
        f"(most paths in one ad: {stats.max_paths_in_one_ad})"
    )
    lines.append("individual paths (after splitting on lines):")
    for status in (STATUS_EXACT, STATUS_MEDIA_RELATIVE, STATUS_CASE_ONLY, STATUS_MISSING):
        lines.append(f"  {status}: {stats.path_statuses[status]}")
    lines.append("by ad_source (status x count):")
    for (source, status), count in sorted(stats.status_by_source.items()):
        lines.append(f"  {source}: {status} x{count}")
    lines.append(f"distinct paths: {stats.distinct_paths}")
    lines.append(f"ads sharing at least one file with another ad: {stats.ads_sharing_a_file}")
    lines.append(f"extensions used by individual paths: {_counter_line(stats.extensions)}")
    lines.append(f"types used by individual paths: {_counter_line(stats.kinds)}")
    lines.append("path style of individual paths:")
    lines.append(f"  first path segment: {_counter_line(stats.prefixes)}")
    lines.append(f"  contain a backslash: {stats.backslashes}")
    lines.append(f"  absolute or drive-letter paths: {stats.absolute}")
    lines.append(f"  start with ./: {stats.dot_prefixed}")
    lines.append(f"  contain an upper-case letter: {stats.with_upper_case}")
    lines.append(f"  contain a space: {stats.with_space}")
    lines.append(f"  contain non-ASCII characters: {stats.non_ascii}")
    if stats.missing_examples:
        lines.append(f"missing-file examples (first {len(stats.missing_examples)}):")
        lines.extend(f"  {example}" for example in stats.missing_examples)
    unreferenced = [item for item in files if item.rel not in stats.referenced]
    lines.append(
        f"media files referenced by at least one ad: {len(stats.referenced)} of {len(files)}"
    )
    lines.append(f"media files not referenced by any ad: {len(unreferenced)}")
    lines.append(f"  by type: {_counter_line(Counter(item.kind for item in unreferenced))}")
    for item in unreferenced[:MEDIA_EXAMPLE_LIMIT]:
        lines.append(f"  {item.rel}")
    if len(unreferenced) > MEDIA_EXAMPLE_LIMIT:
        lines.append(f"  ... {len(unreferenced) - MEDIA_EXAMPLE_LIMIT} more")
    return lines


def _ms(value: float | int | None) -> str:
    return "-" if value is None else f"{value:g} ms"


def format_segment_section(analysis: SegmentAnalysis, notes: Sequence[str]) -> list[str]:
    lines = ["3. WHAT video_segment_metrics ROWS REFERENCE", "=" * 72]
    lines.extend(notes)
    lines.append(
        "video_segment_metrics has no file or ad column. Its only link is delivery_id, which "
        "names a delivery (delivery_report.delivery_id)."
    )
    lines.append(
        "Chain followed: video_segment_metrics.delivery_id -> delivery_report.ad_id -> "
        "ads.media_path -> file under dataset/."
    )
    lines.append(f"segment rows: {analysis.rows}")
    lines.append(f"distinct deliveries: {analysis.distinct_deliveries}")
    lines.append(f"  deliveries missing from delivery_report: {analysis.deliveries_without_report}")
    lines.append(f"distinct ads reached through those deliveries: {analysis.distinct_ads}")
    lines.append(f"  ads missing from the ads table: {analysis.ads_not_found}")
    lines.append("where each segment row ends (rows):")
    for outcome, count in sorted(analysis.row_outcomes.items()):
        lines.append(f"  {outcome}: {count}")
    lines.append(f"distinct existing files reached: {analysis.distinct_videos}")
    lines.append(f"  by type: {_counter_line(analysis.video_kinds)}")
    lines.append(f"  by extension: {_counter_line(analysis.video_extensions)}")
    lines.append(
        f"ads with segment rows on more than one delivery: {analysis.ads_with_several_deliveries}"
    )
    lines.append(
        "  of those, ads whose deliveries have different segment boundaries: "
        f"{analysis.ads_with_different_boundaries} "
        f"({', '.join(analysis.different_boundary_ads) or 'none'})"
    )
    lines.append(f"video files shared by more than one ad: {analysis.videos_shared_by_several_ads}")
    lines.append("")
    lines.append("segment time ranges (milliseconds from the start of the video):")
    lines.append(f"  earliest segment_start_ms: {_ms(analysis.min_start_ms)}")
    lines.append(f"  latest segment_end_ms: {_ms(analysis.max_end_ms)}")
    if analysis.length_stats is not None:
        low, median, high = analysis.length_stats
        lines.append(
            f"  segment length min / median / max: {_ms(low)} / {_ms(median)} / {_ms(high)}"
        )
    common = ", ".join(f"{length} ms x{count}" for length, count in analysis.common_lengths)
    lines.append(f"  most common segment lengths: {common or '(none)'}")
    lines.append("segments within one delivery (deliveries):")
    for layout, count in sorted(analysis.layouts.items()):
        lines.append(f"  {layout}: {count}")
    lines.append("")
    lines.append("video durations read from the MP4 `mvhd` box (headers only):")
    known = [item for item in analysis.durations if item.duration_ms is not None]
    lines.append(f"  videos checked: {len(analysis.durations)}")
    lines.append(f"  duration determined: {len(known)}")
    lines.append(f"  duration not determined: {analysis.duration_not_determined}")
    if known:
        gaps = [(item.duration_ms or 0) - item.max_end_ms for item in known]
        lines.append(
            "  video duration minus latest segment end, min / median / max: "
            f"{_ms(min(gaps))} / {_ms(statistics.median(gaps))} / {_ms(max(gaps))}"
        )
    after = analysis.segment_end_after_duration
    lines.append(f"  videos where a segment ends after the video ends: {len(after)}")
    for item in after[:MEDIA_EXAMPLE_LIMIT]:
        lines.append(
            f"    {item.rel}: duration {item.duration_ms} ms, "
            f"latest segment end {item.max_end_ms} ms"
        )
    lines.append(
        "  deliveries whose last segment ends after their video ends: "
        f"{analysis.deliveries_end_after_duration}"
    )
    lines.append("")
    lines.append("per video (duration; latest segment end; deliveries and ads with segments):")
    for item in analysis.durations:
        lines.append(
            f"  {item.rel}: duration={_ms(item.duration_ms)} latest_end={_ms(item.max_end_ms)} "
            f"deliveries={item.deliveries} ads={item.ads}"
        )
    lines.append("")
    lines.append("deliveries whose first segment does not start at 0 ms (possible clip offset):")
    lines.append(f"  deliveries: {len(analysis.offset_deliveries)}")
    lines.append(
        "  first segment_start_ms values: "
        + (
            ", ".join(
                f"{value} ms x{count}"
                for value, count in sorted(analysis.offset_start_values.items())
            )
            or "(none)"
        )
    )
    lines.append(
        "  ads that have both zero-start and non-zero-start deliveries: "
        f"{analysis.ads_mixing_start_offsets}"
    )
    sources = Counter(offset.ad_source for offset in analysis.offset_deliveries)
    lines.append(f"  by ad_source of the ad: {_counter_line(sources)}")
    for offset in analysis.offset_deliveries[:MEDIA_EXAMPLE_LIMIT]:
        lines.append(
            f"    {offset.delivery_id} ({offset.ad_id}, {offset.ad_source}, {offset.rel}): "
            f"first start {offset.first_start_ms} ms, last end {offset.last_end_ms} ms, "
            f"video duration {_ms(offset.video_duration_ms)}"
        )
    if len(analysis.offset_deliveries) > MEDIA_EXAMPLE_LIMIT:
        lines.append(f"    ... {len(analysis.offset_deliveries) - MEDIA_EXAMPLE_LIMIT} more")
    if not known:
        lines.append("  durations were not determined, so segment ends cannot be compared.")
    elif analysis.segment_end_after_duration:
        lines.append("  Some segments extend past the file: a clip offset is possible.")
    else:
        lines.append("  No segment extends past its video file.")
    return lines


def format_media_report(
    files: Sequence[MediaFile], db: MediaDbData, duration_reader: DurationReader
) -> str:
    index = build_media_index(files)
    stats = analyze_ad_media(db.ads, index)
    ads_by_id = {ad.ad_id: ad for ad in db.ads}
    analysis = analyze_segments(db, index, ads_by_id, duration_reader)
    lines = ["Dataset media inventory (file names, sizes and MP4 headers only; nothing decoded)"]
    for section in (
        format_inventory_section(files),
        format_ad_section(files, stats),
        format_segment_section(analysis, db.notes),
    ):
        lines.append("")
        lines.extend(section)
    return "\n".join(lines) + "\n"


def run_media(root: Path, duration_reader: DurationReader = read_mp4_duration_ms) -> str:
    """Write `docs/inspection/media.txt` from `dataset/media/` and return the report."""
    dataset = dataset_dir(root)
    report = format_media_report(scan_media(dataset), load_media_db(dataset), duration_reader)
    write_text_lf(root / MEDIA_FILE, report)
    return report


# ---------------------------------------------------------------------------
# --profile-requests: objectives, operators, budgets, dates and question-text patterns
# ---------------------------------------------------------------------------

REQUEST_PROFILE_FILE = Path("docs") / "inspection" / "request_profile.txt"
# The 13 Request columns named by the requirements. Only used to cross-check the real header.
EXPECTED_REQUEST_COLUMNS = (
    "case_id",
    "campaign_id",
    "question",
    "as_of",
    "decision_deadline",
    "budget_usd",
    "objective",
    "success_event",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)
CATEGORY_COLUMNS = ("objective", "secondary_operator", "secondary_metric", "success_event")
CATEGORY_LIST_LIMIT = 40
GAP_LIST_LIMIT = 40
ID_LIST_LIMIT = 10
SNIPPET_LIMIT = 160
PATTERN_EXAMPLE_LIMIT = 5
CASE_ID_PATTERN = re.compile(r"case_\d+")
EMPTY_LABEL = "(empty)"

Row = dict[str, str | None]


@dataclass(frozen=True)
class RequestTable:
    """One request CSV: its header and rows."""

    name: str
    label: str  # scored, sample or combined
    header: tuple[str, ...]
    rows: tuple[Row, ...]
    present: bool = True


@dataclass(frozen=True)
class NumberProfile:
    rows: int
    empty: int
    non_numeric: tuple[str, ...]
    numeric: int
    distinct: int
    zeros: int
    negatives: int
    non_integer: int
    non_integer_examples: tuple[str, ...]
    with_decimal_point: int
    minimum: float | None
    median: float | None
    maximum: float | None


@dataclass(frozen=True)
class DateProfile:
    as_of_shapes: Counter[str]
    deadline_shapes: Counter[str]
    unparseable: int
    gaps: Counter[int]  # days from as_of to decision_deadline
    deadline_before_as_of: tuple[tuple[str, str, str], ...]  # case_id, as_of, deadline


@dataclass(frozen=True)
class QuestionPattern:
    name: str
    description: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class PatternExample:
    case_id: str
    snippet: str


@dataclass(frozen=True)
class PatternResult:
    name: str
    description: str
    requests: int
    matches: int
    examples: tuple[PatternExample, ...]


@dataclass(frozen=True)
class PriceHit:
    """A sentence that names a test (or per-arm or fee wording) and a dollar amount."""

    case_id: str
    budget: float | None
    amounts: tuple[float, ...]  # dollar amounts that differ from the request budget
    triggers: tuple[str, ...]
    snippet: str


_TEST_WORDS = r"\b(?:tests?|testing|a/b|experiments?|arms?)\b"
_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
QUESTION_PATTERNS = (
    QuestionPattern(
        "test_or_experiment",
        "test, A/B, experiment or arm wording",
        re.compile(_TEST_WORDS, re.IGNORECASE),
    ),
    QuestionPattern("dollar_amount", "a dollar sign followed by a digit", re.compile(r"\$\s?\d")),
    QuestionPattern(
        "per_arm_or_block_price",
        "per-arm, per-block, per-cell or per-variant wording, with or without a price",
        re.compile(
            r"\bper[- ](?:arm|block|cell|variant)\b"
            r"|\b(?:for|in|to) each (?:arm|block|cell|variant)\b"
            r"|\$\s?\d[\d,]*(?:\.\d+)?(?:\s+of\s+\w+)?\s+(?:per|for each|each|a|an)\s+"
            r"(?:arm|block|cell|variant)\b",
            re.IGNORECASE,
        ),
    ),
    QuestionPattern(
        "one_time_setup_fee",
        "one-time, setup or fee wording",
        re.compile(r"\bone[- ]time\b|\bset[- ]?up\b|\bfees?\b", re.IGNORECASE),
    ),
    QuestionPattern("iso_date", "a date written YYYY-MM-DD", re.compile(r"\b\d{4}-\d{2}-\d{2}\b")),
    QuestionPattern(
        "month_name_date",
        "a month name with a day number (case-sensitive month names)",
        re.compile(rf"\b{_MONTHS}\s+\d{{1,2}}\b|\b\d{{1,2}}\s+{_MONTHS}(?![a-z])"),
    ),
    QuestionPattern(
        "deadline_or_days",
        "deadline or days wording",
        re.compile(r"\bdeadlines?\b|\bdays?\b", re.IGNORECASE),
    ),
    QuestionPattern("stress", "stress wording", re.compile(r"\bstress", re.IGNORECASE)),
    QuestionPattern(
        "one_more",
        "one more, one additional or one extra",
        re.compile(r"\bone (?:more|additional|extra)\b", re.IGNORECASE),
    ),
    QuestionPattern("per_100", "per-$100 wording", re.compile(r"\bper \$100\b", re.IGNORECASE)),
    QuestionPattern(
        "percentage_point",
        "percentage-point wording",
        re.compile(r"\bpercentage[- ]points?\b|\bpp\b", re.IGNORECASE),
    ),
)
_TEST_WORD_REGEX = QUESTION_PATTERNS[0].regex
_PER_ARM_REGEX = QUESTION_PATTERNS[2].regex
_FEE_REGEX = QUESTION_PATTERNS[3].regex
_AMOUNT_REGEX = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def cell(row: Row, column: str) -> str | None:
    """A stripped cell, or None when it is missing or blank."""
    value = row.get(column)
    if value is None:
        return None
    text = value.strip()
    return text or None


def parse_number(text: str) -> float | None:
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:g}"


def load_request_table(path: Path, label: str) -> RequestTable:
    """Read one request CSV. A missing file gives an empty table with `present=False`."""
    if not path.is_file():
        return RequestTable(path.name, label, (), (), present=False)
    header, rows = read_csv_rows(path)
    return RequestTable(path.name, label, tuple(header), tuple(rows))


def profile_numbers(rows: Sequence[Row], column: str) -> NumberProfile:
    values: list[float] = []
    bad: list[str] = []
    empty = 0
    decimal_point = 0
    for row in rows:
        text = cell(row, column)
        if text is None:
            empty += 1
            continue
        number = parse_number(text)
        if number is None:
            bad.append(text)
            continue
        values.append(number)
        decimal_point += "." in text
    fractional = sorted({value for value in values if not value.is_integer()})
    return NumberProfile(
        rows=len(rows),
        empty=empty,
        non_numeric=tuple(bad),
        numeric=len(values),
        distinct=len(set(values)),
        zeros=sum(1 for value in values if value == 0),
        negatives=sum(1 for value in values if value < 0),
        non_integer=sum(1 for value in values if not value.is_integer()),
        non_integer_examples=tuple(_num(value) for value in fractional[:5]),
        with_decimal_point=decimal_point,
        minimum=min(values) if values else None,
        median=float(statistics.median(values)) if values else None,
        maximum=max(values) if values else None,
    )


def _parse_iso(text: str | None) -> date | None:
    if text is None or not ISO_DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def profile_dates(rows: Sequence[Row]) -> DateProfile:
    as_of_shapes: Counter[str] = Counter()
    deadline_shapes: Counter[str] = Counter()
    gaps: Counter[int] = Counter()
    before: list[tuple[str, str, str]] = []
    unparseable = 0
    for row in rows:
        as_of = cell(row, "as_of")
        deadline = cell(row, "decision_deadline")
        as_of_shapes[re.sub(r"\d", "N", as_of) if as_of else EMPTY_LABEL] += 1
        deadline_shapes[re.sub(r"\d", "N", deadline) if deadline else EMPTY_LABEL] += 1
        first, second = _parse_iso(as_of), _parse_iso(deadline)
        if first is None or second is None:
            unparseable += 1
            continue
        gap = (second - first).days
        gaps[gap] += 1
        if gap < 0:
            before.append((cell(row, "case_id") or "(no case_id)", as_of or "", deadline or ""))
    return DateProfile(as_of_shapes, deadline_shapes, unparseable, gaps, tuple(before))


def window_snippet(text: str, start: int, end: int, limit: int = SNIPPET_LIMIT) -> str:
    """A one-line excerpt of `text` around `start:end`, at most `limit` characters long."""
    flat = re.sub(r"\s+", " ", text)
    start = min(start, len(flat))
    end = min(max(end, start), len(flat))
    left = max(0, start - 60)
    right = min(len(flat), max(end + 60, left + limit))
    piece = flat[left:right]
    if len(piece) > limit:
        piece = piece[:limit]
        right = left + limit
    return ("..." if left > 0 else "") + piece + ("..." if right < len(flat) else "")


def scan_patterns(rows: Sequence[Row]) -> list[PatternResult]:
    """Count the requests (and matches) of every question pattern, with first examples."""
    results: list[PatternResult] = []
    for pattern in QUESTION_PATTERNS:
        requests = 0
        matches = 0
        examples: list[PatternExample] = []
        for row in rows:
            question = row.get("question") or ""
            found = list(pattern.regex.finditer(question))
            if not found:
                continue
            requests += 1
            matches += len(found)
            if len(examples) < PATTERN_EXAMPLE_LIMIT:
                first = found[0]
                examples.append(
                    PatternExample(
                        cell(row, "case_id") or "(no case_id)",
                        window_snippet(question, first.start(), first.end()),
                    )
                )
        results.append(
            PatternResult(pattern.name, pattern.description, requests, matches, tuple(examples))
        )
    return results


def find_test_prices(rows: Sequence[Row]) -> list[PriceHit]:
    """Sentences with a dollar amount that is not the request budget, next to test wording.

    Test wording is a test word, a per-arm or per-block price, or one-time/setup/fee wording.
    """
    hits: list[PriceHit] = []
    for row in rows:
        question = re.sub(r"\s+", " ", row.get("question") or "")
        budget_text = cell(row, "budget_usd")
        budget = parse_number(budget_text) if budget_text else None
        for sentence in _SENTENCE_SPLIT.split(question):
            amounts = [
                (match, parse_number(match.group(1).replace(",", "")))
                for match in _AMOUNT_REGEX.finditer(sentence)
            ]
            others = [
                (match, value)
                for match, value in amounts
                if value is not None and (budget is None or value != budget)
            ]
            triggers = tuple(
                name
                for name, regex in (
                    ("test", _TEST_WORD_REGEX),
                    ("per_arm_or_block", _PER_ARM_REGEX),
                    ("one_time_or_fee", _FEE_REGEX),
                )
                if regex.search(sentence)
            )
            if not others or not triggers:
                continue
            first = others[0][0]
            hits.append(
                PriceHit(
                    case_id=cell(row, "case_id") or "(no case_id)",
                    budget=budget,
                    amounts=tuple(value for _match, value in others if value is not None),
                    triggers=triggers,
                    snippet=window_snippet(sentence, first.start(), first.end()),
                )
            )
    return hits


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def _ids_text(ids: Sequence[str], limit: int = ID_LIST_LIMIT) -> str:
    shown = ", ".join(ids[:limit])
    more = len(ids) - limit
    return shown + (f" ... and {more} more" if more > 0 else "")


def format_counts(title: str, counter: Counter[str], limit: int = CATEGORY_LIST_LIMIT) -> list[str]:
    ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    lines = [f"{title}: {len(counter)} distinct values"]
    lines.extend(f"  {value}: {count}" for value, count in ordered[:limit])
    if len(ordered) > limit:
        lines.append(f"  ... {len(ordered) - limit} more distinct values")
    return lines


def column_counts(rows: Sequence[Row], column: str) -> Counter[str]:
    return Counter(cell(row, column) or EMPTY_LABEL for row in rows)


def format_number_profile(column: str, profile: NumberProfile) -> list[str]:
    lines = [
        f"{column}: rows={profile.rows} null/empty={profile.empty} "
        f"non-numeric={len(profile.non_numeric)} numeric={profile.numeric} "
        f"distinct={profile.distinct}",
        f"  min / median / max: {_num(profile.minimum)} / {_num(profile.median)} / "
        f"{_num(profile.maximum)}",
        f"  zero: {profile.zeros}   negative: {profile.negatives}   "
        f"non-integer: {profile.non_integer}"
        + (f" (e.g. {', '.join(profile.non_integer_examples)})" if profile.non_integer else ""),
        f"  written with a decimal point: {profile.with_decimal_point} of {profile.numeric}",
    ]
    if profile.non_numeric:
        lines.append(f"  non-numeric values: {', '.join(sorted(set(profile.non_numeric))[:5])}")
    return lines


def format_pattern_results(
    results: Sequence[PatternResult], total: int, examples: bool
) -> list[str]:
    lines = []
    for result in results:
        lines.append(
            f"  {result.name} ({result.description}): {result.requests} of {total} requests "
            f"({_percent(result.requests, total)}), {result.matches} matches"
        )
        if examples:
            for example in result.examples:
                lines.append(f'    {example.case_id}: "{example.snippet}"')
    return lines


def format_price_hits(hits: Sequence[PriceHit], total: int, limit: int | None) -> list[str]:
    requests = len({hit.case_id for hit in hits})
    lines = [
        f"sentences that pair a non-budget dollar amount with test, per-arm/block or fee wording: "
        f"{len(hits)} sentences in {requests} of {total} requests"
    ]
    shown = hits if limit is None else hits[:limit]
    for hit in shown:
        amounts = ", ".join(f"${_num(amount)}" for amount in hit.amounts)
        lines.append(
            f"  {hit.case_id} (budget {_num(hit.budget)}; amounts {amounts}; "
            f"triggers {'+'.join(hit.triggers)}): \"{hit.snippet}\""
        )
    if limit is not None and len(hits) > limit:
        lines.append(f"  ... {len(hits) - limit} more sentences")
    return lines


def format_presence_by_objective(rows: Sequence[Row]) -> list[str]:
    """Which objectives carry `outcome_value_usd` and `incentive_cost_usd`."""
    lines = ["outcome_value_usd and incentive_cost_usd presence by objective:"]
    by_objective: dict[str, list[Row]] = {}
    for row in rows:
        by_objective.setdefault(cell(row, "objective") or EMPTY_LABEL, []).append(row)
    for objective in sorted(by_objective):
        group = by_objective[objective]
        with_value = [row for row in group if cell(row, "outcome_value_usd")]
        with_incentive = [row for row in group if cell(row, "incentive_cost_usd")]
        values = [
            number
            for row in with_value
            if (number := parse_number(cell(row, "outcome_value_usd") or "")) is not None
        ]
        spread = f" values {_num(min(values))}..{_num(max(values))}" if values else ""
        lines.append(
            f"  {objective}: rows={len(group)} outcome_value set={len(with_value)} "
            f"empty={len(group) - len(with_value)}{spread}; "
            f"incentive_cost set={len(with_incentive)} empty={len(group) - len(with_incentive)}"
        )
        if with_value and len(with_value) < len(group):
            empty_ids = [
                cell(row, "case_id") or "?" for row in group if not cell(row, "outcome_value_usd")
            ]
            lines.append(
                f"    {objective} rows with an EMPTY outcome_value_usd "
                f"({len(empty_ids)}): {_ids_text(empty_ids)}"
            )
    with_incentive_all = [row for row in rows if cell(row, "incentive_cost_usd")]
    lines.append(f"rows with incentive_cost_usd set: {len(with_incentive_all)}")
    for row in with_incentive_all[:ID_LIST_LIMIT]:
        lines.append(
            f"  {cell(row, 'case_id')}: objective={cell(row, 'objective')} "
            f"incentive_cost_usd={cell(row, 'incentive_cost_usd')} "
            f"outcome_value_usd={cell(row, 'outcome_value_usd') or EMPTY_LABEL}"
        )
    if len(with_incentive_all) > ID_LIST_LIMIT:
        lines.append(f"  ... {len(with_incentive_all) - ID_LIST_LIMIT} more")
    return lines


def format_limit_by_operator(rows: Sequence[Row]) -> list[str]:
    lines = ["secondary_limit_pct by secondary_operator (min / max / count):"]
    groups: dict[str, list[float]] = {}
    for row in rows:
        text = cell(row, "secondary_limit_pct")
        number = parse_number(text) if text else None
        values = groups.setdefault(cell(row, "secondary_operator") or EMPTY_LABEL, [])
        if number is not None:
            values.append(number)
    for operator in sorted(groups):
        values = groups[operator]
        low = _num(min(values)) if values else "-"
        high = _num(max(values)) if values else "-"
        lines.append(f"  {operator}: {low} / {high} / {len(values)}")
    return lines


def format_date_profile(profile: DateProfile) -> list[str]:
    lines = []
    for column, shapes in (
        ("as_of", profile.as_of_shapes),
        ("decision_deadline", profile.deadline_shapes),
    ):
        text = ", ".join(f"{shape} x{count}" for shape, count in sorted(shapes.items()))
        lines.append(f"{column} formats: {text or '(none)'}")
    lines.append(f"rows where a date is missing or not YYYY-MM-DD: {profile.unparseable}")
    days = sorted(profile.gaps.elements())
    if days:
        lines.append(
            "gap in days (decision_deadline minus as_of) min / median / max: "
            f"{days[0]} / {_num(float(statistics.median(days)))} / {days[-1]}"
        )
    lines.append(f"gap distribution (days: requests), {len(profile.gaps)} distinct gaps:")
    for gap, count in sorted(profile.gaps.items())[:GAP_LIST_LIMIT]:
        lines.append(f"  {gap}: {count}")
    if len(profile.gaps) > GAP_LIST_LIMIT:
        lines.append(f"  ... {len(profile.gaps) - GAP_LIST_LIMIT} more distinct gaps")
    lines.append(
        f"rows where decision_deadline is earlier than as_of: {len(profile.deadline_before_as_of)}"
    )
    for case_id, as_of, deadline in profile.deadline_before_as_of[:ID_LIST_LIMIT]:
        lines.append(f"  {case_id}: as_of={as_of} decision_deadline={deadline}")
    return lines


def format_table_profile(table: RequestTable, price_hit_limit: int | None) -> list[str]:
    """The full profile of one request file."""
    rows = table.rows
    total = len(rows)
    title = f"{table.label.upper()} FILE: {table.name}"
    lines = [title, "=" * 72]
    if not table.present:
        lines.append(f"MISSING FILE: {table.name}")
        return lines
    lines.append(f"rows: {total}")
    lines.append(f"columns: {len(table.header)}")
    lines.append("column (empty or blank cells):")
    for column in table.header:
        empty = sum(1 for row in rows if cell(row, column) is None)
        lines.append(f"  {column}: {empty}")
    lines.append("")
    for column in CATEGORY_COLUMNS:
        lines.extend(format_counts(column, column_counts(rows, column)))
    lines.append("")
    campaigns = Counter(cell(row, "campaign_id") or EMPTY_LABEL for row in rows)
    per_campaign = sorted(campaigns.values())
    lines.append(f"campaigns (distinct campaign_id): {len(campaigns)}")
    if per_campaign:
        lines.append(
            "requests per campaign min / median / max: "
            f"{per_campaign[0]} / {_num(float(statistics.median(per_campaign)))} / "
            f"{per_campaign[-1]}"
        )
        histogram = Counter(per_campaign)
        lines.append("  campaigns by number of requests:")
        for size, count in sorted(histogram.items()):
            lines.append(f"    {size} requests: {count} campaigns")
    lines.append("")
    lines.extend(format_number_profile("budget_usd", profile_numbers(rows, "budget_usd")))
    budget_ids = {
        "null/empty": [cell(row, "case_id") or "?" for row in rows if not cell(row, "budget_usd")],
        "zero": [
            cell(row, "case_id") or "?"
            for row in rows
            if parse_number(cell(row, "budget_usd") or "") == 0
        ],
    }
    for kind, ids in budget_ids.items():
        lines.append(f"  {kind} budget rows ({len(ids)}): {_ids_text(ids) or '-'}")
    lines.append("")
    lines.extend(format_presence_by_objective(rows))
    lines.append("")
    lines.extend(
        format_number_profile("secondary_limit_pct", profile_numbers(rows, "secondary_limit_pct"))
    )
    lines.extend(format_limit_by_operator(rows))
    lines.append("")
    lines.extend(format_date_profile(profile_dates(rows)))
    lines.append("")
    lines.append("question text patterns (survey only; requests matching, then match count):")
    lines.extend(format_pattern_results(scan_patterns(rows), total, examples=True))
    lines.append("")
    lines.extend(format_price_hits(find_test_prices(rows), total, price_hit_limit))
    return lines


def format_case_id_section(table: RequestTable) -> list[str]:
    ids = [cell(row, "case_id") for row in table.rows]
    present = [value for value in ids if value is not None]
    duplicates = sorted(value for value, count in Counter(present).items() if count > 1)
    outside = sorted({value for value in present if not CASE_ID_PATTERN.fullmatch(value)})
    lines = [
        f"{table.label} file {table.name}: case_id rows={len(ids)} empty={len(ids) - len(present)} "
        f"distinct={len(set(present))}",
        f"  duplicate case_ids within the file: {len(duplicates)}"
        + (f" ({_ids_text(duplicates)})" if duplicates else ""),
        f"  case_ids outside the case_<digits> pattern: {len(outside)}"
        + (f" ({_ids_text(outside)})" if outside else ""),
        "  formats seen:",
    ]
    lines.extend(f"    {_format_stat_line(stat)}" for stat in format_stats(present))
    return lines


def _rows_by_case_id(rows: Sequence[Row]) -> dict[str, Row]:
    """The first row of each non-empty case_id."""
    found: dict[str, Row] = {}
    for row in rows:
        case_id = cell(row, "case_id")
        if case_id is not None and case_id not in found:
            found[case_id] = row
    return found


def format_cross_file_section(scored: RequestTable, sample: RequestTable) -> list[str]:
    lines = ["CROSS-FILE CHECKS", "=" * 72]
    lines.append(f"expected columns ({len(EXPECTED_REQUEST_COLUMNS)}): "
                 f"{', '.join(EXPECTED_REQUEST_COLUMNS)}")
    for table in (scored, sample):
        missing = [col for col in EXPECTED_REQUEST_COLUMNS if col not in table.header]
        extra = [col for col in table.header if col not in EXPECTED_REQUEST_COLUMNS]
        lines.append(
            f"{table.label} header: {len(table.header)} columns; "
            f"missing expected columns: {', '.join(missing) or 'none'}; "
            f"extra columns: {', '.join(extra) or 'none'}"
        )
    if not (scored.present and sample.present):
        lines.append("A file is missing, so the header and id comparison is skipped.")
        return lines
    same_order = scored.header == sample.header
    same_set = set(scored.header) == set(sample.header)
    lines.append(
        f"headers identical (same names in the same order): {_yes_no(same_order)}; "
        f"same names ignoring order: {_yes_no(same_set)}"
    )
    lines.append("")
    lines.extend(format_case_id_section(scored))
    lines.extend(format_case_id_section(sample))
    scored_rows = _rows_by_case_id(scored.rows)
    sample_rows = _rows_by_case_id(sample.rows)
    overlap = sorted(set(scored_rows) & set(sample_rows))
    lines.append("")
    lines.append(f"case_ids present in BOTH files (overlap): {len(overlap)}")
    lines.append(f"  first {ID_LIST_LIMIT}: {_ids_text(overlap) or '-'}")
    columns = [col for col in scored.header if col in sample.header]
    different: Counter[str] = Counter()
    identical = 0
    for case_id in overlap:
        left, right = scored_rows[case_id], sample_rows[case_id]
        differing = [col for col in columns if cell(left, col) != cell(right, col)]
        if differing:
            different.update(differing)
        else:
            identical += 1
    lines.append(f"  overlapping case_ids whose rows are identical in every column: {identical}")
    lines.append(
        f"  overlapping case_ids whose rows differ: {len(overlap) - identical}"
        + (f" (columns that differ: {_counter_line(different)})" if different else "")
    )
    lines.append("  (the formal answer to Q9 comes from a later sub-task)")
    return lines


def format_combined_section(scored: RequestTable, sample: RequestTable) -> list[str]:
    rows = scored.rows + sample.rows
    lines = ["COMBINED SUMMARY (scored + sample rows pooled)", "=" * 72]
    lines.append(f"rows: {len(rows)} (scored {len(scored.rows)} + sample {len(sample.rows)})")
    for column in ("objective", "secondary_operator", "secondary_metric"):
        lines.extend(format_counts(column, column_counts(rows, column)))
    lines.append(f"distinct success_event values: {len(column_counts(rows, 'success_event'))}")
    lines.append(f"distinct campaign_id values: {len(column_counts(rows, 'campaign_id'))}")
    lines.extend(format_number_profile("budget_usd", profile_numbers(rows, "budget_usd")))
    lines.extend(
        format_number_profile("secondary_limit_pct", profile_numbers(rows, "secondary_limit_pct"))
    )
    gaps = profile_dates(rows)
    lines.append(
        f"deadline earlier than as_of: {len(gaps.deadline_before_as_of)}; "
        f"gap distribution: "
        + ", ".join(f"{gap}d x{count}" for gap, count in sorted(gaps.gaps.items())[:GAP_LIST_LIMIT])
    )
    lines.append("question text patterns (requests matching):")
    lines.extend(format_pattern_results(scan_patterns(rows), len(rows), examples=False))
    return lines


def format_sample_price_section(sample: RequestTable) -> list[str]:
    lines = ["SAMPLE REQUESTS THAT GIVE TEST PRICES (for the later Q10 check)", "=" * 72]
    if not sample.present:
        lines.append(f"MISSING FILE: {sample.name}")
        return lines
    lines.append(
        "A request is listed when one sentence holds a dollar amount that is not the request "
        "budget and test wording, a per-arm/block price, or one-time/setup/fee wording."
    )
    lines.extend(format_price_hits(find_test_prices(sample.rows), len(sample.rows), None))
    return lines


def format_request_profile(scored: RequestTable, sample: RequestTable) -> str:
    """Render the whole `--profile-requests` report."""
    lines = [
        "Request profile (marketing_requests.csv and sample_marketing_requests.csv, read-only)",
        "Question-text patterns use regular expressions for profiling only; they are a survey, "
        "not rule logic.",
    ]
    combined = (
        format_table_profile(scored, price_hit_limit=PATTERN_EXAMPLE_LIMIT),
        format_table_profile(sample, price_hit_limit=None),
        format_cross_file_section(scored, sample),
        format_combined_section(scored, sample),
        format_sample_price_section(sample),
    )
    for section in combined:
        lines.append("")
        lines.extend(section)
    return "\n".join(lines) + "\n"


def run_profile_requests(root: Path) -> str:
    """Write `docs/inspection/request_profile.txt` from the request CSV files."""
    dataset = dataset_dir(root)
    scored = load_request_table(dataset / REQUEST_CSV_NAMES[0], "scored")
    sample = load_request_table(dataset / REQUEST_CSV_NAMES[1], "sample")
    report = format_request_profile(scored, sample)
    write_text_lf(root / REQUEST_PROFILE_FILE, report)
    return report


# ======================================================================================
# THROWAWAY ANALYSIS (M0 task 1.9): `--gold-pooling`
#
# This section is NOT reusable library code. It exists only to answer whether the Gold_Set
# `decision_metrics_json` numbers can be reproduced by simple pooling, and under which
# cutoff and snapshot rule. It uses plain sqlite3 and Decimal and nothing else. M2 builds
# the real Rule_Modules. Do not import from here, do not extend it.
# ======================================================================================

GOLD_POOLING_FILE = Path("docs") / "inspection" / "gold_pooling.txt"
SNAPSHOT_RULES = ("latest", "latest_settled", "sum_all")
SNAPSHOT_RULE_TEXT = {
    "latest": "(a) latest snapshot per delivery inside the cutoff; a NULL latest is pending",
    "latest_settled": "(c) latest snapshot with a non-NULL value; NULL (pending) snapshots ignored",
    "sum_all": "(b) sum of every settled snapshot inside the cutoff (double-counting trap)",
}
GOLD_DETAIL_LIMIT = 3
CENT = Decimal("0.01")
# Rounding modes tried for the 2-decimal values. "py_round" is Python `round(float, 2)`.
ROUNDING_MODES = ("half_up", "half_even", "half_down", "py_round")
DECIMAL_ROUNDING = {
    "half_up": ROUND_HALF_UP,
    "half_even": ROUND_HALF_EVEN,
    "half_down": ROUND_HALF_DOWN,
}


@dataclass(frozen=True)
class GoldEntry:
    """One element of a gold `decision_metrics_json` list."""

    case_id: str
    ad_id: str
    scope_id: str
    spend: Decimal | None
    outcomes: int | None
    primary_name: str
    primary_value: Decimal | None
    primary_status: str
    secondary_name: str
    secondary_value: Decimal | None
    secondary_status: str
    secondary_operator: str | None
    secondary_limit: Decimal | None
    secondary_meets: bool | None


@dataclass(frozen=True)
class PoolRequest:
    """The Request fields the pooling comparison needs."""

    case_id: str
    campaign_id: str
    as_of: str
    objective: str
    success_event: str
    outcome_value: Decimal | None
    incentive_cost: Decimal | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit: Decimal | None


@dataclass(frozen=True)
class ReportVersion:
    """One dated version of a report (outcome: numerator=count, denominator=None)."""

    reported_on: str
    numerator: int | None
    denominator: int | None
    settles_on: str | None


@dataclass(frozen=True)
class DeliveryEvidence:
    """One delivery with every version of the two reports that matter for the request."""

    delivery_id: str
    delivery_date: str
    spend: Decimal
    outcomes: tuple[ReportVersion, ...]
    secondaries: tuple[ReportVersion, ...]
    window_days: int | None
    other_stage_rows: int  # rows of the success event whose stage is not 'outcome'


@dataclass(frozen=True)
class PoolVariant:
    """One combination of the choices that decide what simple pooling means."""

    inclusive: bool  # True: reported_on <= as_of; False: reported_on < as_of
    rule: str  # one of SNAPSHOT_RULES
    delivery_filter: bool  # True: drop deliveries with delivery_date > as_of
    missing_pending: bool  # True: a delivery with no report inside the cutoff makes it pending
    rounding: str = "half_up"  # one of ROUNDING_MODES

    def label(self) -> str:
        cutoff = "inclusive" if self.inclusive else "exclusive"
        return (
            f"cutoff={cutoff} rule={self.rule} rounding={self.rounding}"
            f" missing_is_pending={_yes_no(self.missing_pending)}"
            f" delivery_date<=as_of={_yes_no(self.delivery_filter)}"
        )


@dataclass(frozen=True)
class Pooled:
    numerator: int
    denominator: int
    pending: int  # deliveries whose chosen snapshot is NULL (not settled)
    missing: int  # deliveries with no snapshot inside the cutoff


@dataclass(frozen=True)
class PooledMetrics:
    """What simple pooling gives for one gold entry."""

    spend: Decimal
    outcomes: int
    primary_value: Decimal | None
    primary_exact: Fraction | None  # unrounded cost per outcome (cost_per_outcome only)
    primary_status: str
    secondary_value: Decimal | None
    secondary_exact: Fraction | None  # unrounded pooled percent
    secondary_status: str
    secondary_meets: bool | None  # compared on the rounded value
    secondary_meets_exact: bool | None  # compared on the unrounded fraction
    secondary_exact_equals_limit: bool


@dataclass(frozen=True)
class FieldDiff:
    field: str
    expected: str
    got: str


@dataclass(frozen=True)
class PreparedEntry:
    gold: GoldEntry
    request: PoolRequest
    evidence: tuple[DeliveryEvidence, ...]


@dataclass
class VariantResult:
    variant: PoolVariant
    case_diffs: dict[str, list[tuple[GoldEntry, list[FieldDiff]]]]
    cases_matching: int = 0
    entries_matching: int = 0
    entries_total: int = 0
    field_mismatches: Counter[str] = field(default_factory=Counter)


def _dec(value: object) -> Decimal | None:
    """A Decimal from a CSV cell or JSON number, or None when empty."""
    if value is None:
        return None
    text = str(value).strip()
    return Decimal(text) if text else None


def _fmt_value(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def parse_gold_entries(rows: Sequence[dict[str, str | None]]) -> list[GoldEntry]:
    """Parse every `decision_metrics_json` element (floats are kept exact as Decimal)."""
    entries: list[GoldEntry] = []
    for row in rows:
        case_id = row.get("case_id") or ""
        parsed = json.loads(row.get("decision_metrics_json") or "[]", parse_float=Decimal)
        for item in parsed:
            primary = item.get("primary") or {}
            secondary = item.get("secondary") or {}
            scope = item.get("scope") or {}
            outcomes = item.get("qualifying_outcomes")
            entries.append(
                GoldEntry(
                    case_id=case_id,
                    ad_id=str(item.get("ad_variant_id")),
                    scope_id=str(scope.get("scope_id")),
                    spend=_dec(item.get("spend_usd")),
                    outcomes=None if outcomes is None else int(outcomes),
                    primary_name=str(primary.get("name")),
                    primary_value=_dec(primary.get("value")),
                    primary_status=str(primary.get("status")),
                    secondary_name=str(secondary.get("name")),
                    secondary_value=_dec(secondary.get("value")),
                    secondary_status=str(secondary.get("status")),
                    secondary_operator=secondary.get("operator"),
                    secondary_limit=_dec(secondary.get("limit")),
                    secondary_meets=secondary.get("meets_limit"),
                )
            )
    return entries


def build_pool_request(row: dict[str, str | None]) -> PoolRequest:
    return PoolRequest(
        case_id=row.get("case_id") or "",
        campaign_id=row.get("campaign_id") or "",
        as_of=row.get("as_of") or "",
        objective=row.get("objective") or "",
        success_event=row.get("success_event") or "",
        outcome_value=_dec(row.get("outcome_value_usd")),
        incentive_cost=_dec(row.get("incentive_cost_usd")),
        secondary_metric=row.get("secondary_metric") or "",
        secondary_operator=row.get("secondary_operator") or "",
        secondary_limit=_dec(row.get("secondary_limit_pct")),
    )


def within_cutoff(reported_on: str, as_of: str, inclusive: bool) -> bool:
    """ISO dates compare correctly as text."""
    return reported_on <= as_of if inclusive else reported_on < as_of


def pick_versions(
    versions: Sequence[ReportVersion], as_of: str, inclusive: bool, rule: str
) -> tuple[tuple[ReportVersion, ...], str]:
    """Choose which versions of one delivery's report count. State: ok, pending or missing."""
    if rule not in SNAPSHOT_RULES:
        raise ValueError(f"unknown snapshot rule: {rule}")
    seen = sorted(
        (v for v in versions if within_cutoff(v.reported_on, as_of, inclusive)),
        key=lambda v: v.reported_on,
    )
    if not seen:
        return (), "missing"
    settled = [v for v in seen if v.numerator is not None]
    if rule == "latest_settled":
        return ((settled[-1],), "ok") if settled else ((), "pending")
    if seen[-1].numerator is None:
        return (), "pending"
    if rule == "latest":
        return (seen[-1],), "ok"
    return tuple(settled), "ok"


def pool_versions(
    per_delivery: Sequence[Sequence[ReportVersion]], as_of: str, inclusive: bool, rule: str
) -> Pooled:
    """Pooled sums of numerators and denominators over the chosen versions."""
    numerator = denominator = pending = missing = 0
    for versions in per_delivery:
        chosen, state = pick_versions(versions, as_of, inclusive, rule)
        pending += state == "pending"
        missing += state == "missing"
        for version in chosen:
            numerator += version.numerator or 0
            denominator += version.denominator or 0
    return Pooled(numerator, denominator, pending, missing)


def round_fraction(value: Fraction, mode: str) -> Decimal:
    """Round an exact value to 2 decimals with one of ROUNDING_MODES."""
    if mode == "py_round":
        return Decimal(repr(round(float(value), 2)))
    with localcontext() as context:
        context.prec = 60
        quotient = Decimal(value.numerator) / Decimal(value.denominator)
        return quotient.quantize(CENT, rounding=DECIMAL_ROUNDING[mode])


def check_limit(value: Fraction, operator: str, limit: Decimal | None) -> bool | None:
    if limit is None or operator not in ("<=", ">="):
        return None
    bound = Fraction(limit)
    return value <= bound if operator == "<=" else value >= bound


def compute_pooled(
    evidence: Sequence[DeliveryEvidence], request: PoolRequest, variant: PoolVariant
) -> PooledMetrics:
    """Simple pooling for one ad in one scope under one variant."""
    rows = [
        item
        for item in evidence
        if not (variant.delivery_filter and item.delivery_date > request.as_of)
    ]
    spend = sum((item.spend for item in rows), Decimal(0))
    outcome_pool = pool_versions(
        [item.outcomes for item in rows], request.as_of, variant.inclusive, variant.rule
    )
    sec_pool = pool_versions(
        [item.secondaries for item in rows], request.as_of, variant.inclusive, variant.rule
    )
    outcomes = outcome_pool.numerator
    primary_exact: Fraction | None = None
    primary_value: Decimal | None = None
    if request.objective == "cost_per_outcome" and outcomes > 0:
        primary_exact = Fraction(spend) / outcomes
        primary_value = round_fraction(primary_exact, variant.rounding)
    elif request.objective == "max_confirmed_outcomes":
        primary_value = Decimal(outcomes)
    elif request.objective == "net_value" and request.outcome_value is not None:
        incentive = request.incentive_cost or Decimal(0)
        primary_value = Decimal(outcomes) * (request.outcome_value - incentive) - spend
    primary_pending = outcome_pool.pending > 0 or (
        variant.missing_pending and outcome_pool.missing > 0
    )
    if primary_pending:
        primary_status, primary_value = "pending", None
    else:
        primary_status = "confirmed" if primary_value is not None else "unavailable"
    sec_pending = sec_pool.pending > 0 or (variant.missing_pending and sec_pool.missing > 0)
    sec_value: Decimal | None = None
    sec_exact: Fraction | None = None
    meets: bool | None = None
    meets_exact: bool | None = None
    exact_equals = False
    if sec_pending:
        sec_status = "pending"
    elif sec_pool.denominator == 0:
        sec_status = "unavailable"
    else:
        sec_status = "confirmed"
        sec_exact = Fraction(100 * sec_pool.numerator, sec_pool.denominator)
        sec_value = round_fraction(sec_exact, variant.rounding)
        operator, limit = request.secondary_operator, request.secondary_limit
        meets = check_limit(Fraction(sec_value), operator, limit)
        meets_exact = check_limit(sec_exact, operator, limit)
        exact_equals = request.secondary_limit is not None and sec_exact == Fraction(
            request.secondary_limit
        )
    return PooledMetrics(
        spend=spend,
        outcomes=outcomes,
        primary_value=primary_value,
        primary_exact=None if primary_pending else primary_exact,
        primary_status=primary_status,
        secondary_value=sec_value,
        secondary_exact=sec_exact,
        secondary_status=sec_status,
        secondary_meets=meets,
        secondary_meets_exact=meets_exact,
        secondary_exact_equals_limit=exact_equals,
    )

def compare_entry(gold: GoldEntry, got: PooledMetrics, request: PoolRequest) -> list[FieldDiff]:
    """Field-by-field differences between the gold entry and simple pooling."""
    pairs: list[tuple[str, object, object, bool]] = [
        ("primary_name", gold.primary_name, request.objective, True),
        ("secondary_name", gold.secondary_name, request.secondary_metric, True),
        ("secondary_operator", gold.secondary_operator, request.secondary_operator, True),
        ("secondary_limit", gold.secondary_limit, request.secondary_limit, True),
        ("spend_usd", gold.spend, got.spend, gold.spend is not None),
        ("qualifying_outcomes", gold.outcomes, got.outcomes, gold.outcomes is not None),
        ("primary_value", gold.primary_value, got.primary_value, True),
        ("primary_status", gold.primary_status, got.primary_status, True),
        ("secondary_value", gold.secondary_value, got.secondary_value, True),
        ("secondary_status", gold.secondary_status, got.secondary_status, True),
        ("secondary_meets_limit", gold.secondary_meets, got.secondary_meets, True),
    ]
    return [
        FieldDiff(name, _fmt_value(expected), _fmt_value(actual))
        for name, expected, actual, used in pairs
        if used and expected != actual
    ]


def evaluate_variant(
    prepared: Sequence[PreparedEntry], variant: PoolVariant, case_ids: Sequence[str]
) -> VariantResult:
    """Run simple pooling for every gold entry and keep the differences."""
    result = VariantResult(variant, {case_id: [] for case_id in case_ids})
    for item in prepared:
        got = compute_pooled(item.evidence, item.request, variant)
        diffs = compare_entry(item.gold, got, item.request)
        result.entries_total += 1
        if diffs:
            result.case_diffs.setdefault(item.gold.case_id, []).append((item.gold, diffs))
            result.field_mismatches.update(diff.field for diff in diffs)
        else:
            result.entries_matching += 1
    result.cases_matching = sum(1 for diffs in result.case_diffs.values() if not diffs)
    return result


def all_variants() -> list[PoolVariant]:
    return [
        PoolVariant(inclusive, rule, delivery_filter, missing_pending, rounding)
        for inclusive in (True, False)
        for rule in SNAPSHOT_RULES
        for missing_pending in (False, True)
        for delivery_filter in (False, True)
        for rounding in ROUNDING_MODES
    ]


def best_variant(results: Sequence[VariantResult], inclusive: bool) -> VariantResult:
    """The variant with most matching cases (then entries) for one cutoff. Ties: first listed."""
    candidates = [item for item in results if item.variant.inclusive == inclusive]
    best = candidates[0]
    for item in candidates[1:]:
        if (item.cases_matching, item.entries_matching) > (
            best.cases_matching,
            best.entries_matching,
        ):
            best = item
    return best


@dataclass
class PoolingSources:
    """Read-only connections to the three tables pooling reads."""

    deliveries: sqlite3.Connection
    outcomes: sqlite3.Connection
    secondaries: sqlite3.Connection

    def close(self) -> None:
        for conn in (self.deliveries, self.outcomes, self.secondaries):
            conn.close()


def open_pooling_sources(dataset: Path) -> PoolingSources:
    return PoolingSources(
        open_readonly(dataset / "delivery_report.sqlite"),
        open_readonly(dataset / "outcome_reports.sqlite"),
        open_readonly(dataset / "secondary_reports.sqlite"),
    )


def load_pair_evidence(
    sources: PoolingSources, scope_id: str, ad_id: str, success_event: str, metric: str
) -> tuple[DeliveryEvidence, ...]:
    """Every delivery of an ad in a scope with all versions of the two reports."""
    deliveries = sources.deliveries.execute(
        "SELECT delivery_id, delivery_date, spend_usd FROM delivery_report"
        " WHERE scope_id = ? AND ad_id = ? ORDER BY delivery_date, delivery_id",
        (scope_id, ad_id),
    ).fetchall()
    evidence: list[DeliveryEvidence] = []
    for delivery_id, delivery_date, spend in deliveries:
        outcome_rows = sources.outcomes.execute(
            "SELECT count, reported_on, settles_on, stage FROM outcome_reports"
            " WHERE delivery_id = ? AND event = ? ORDER BY reported_on",
            (delivery_id, success_event),
        ).fetchall()
        secondary_rows = sources.secondaries.execute(
            "SELECT numerator, denominator, reported_on, settles_on, window_days"
            " FROM secondary_reports WHERE delivery_id = ? AND metric = ? ORDER BY reported_on",
            (delivery_id, metric),
        ).fetchall()
        evidence.append(
            DeliveryEvidence(
                delivery_id=delivery_id,
                delivery_date=delivery_date,
                spend=Decimal(repr(spend)),
                outcomes=tuple(
                    ReportVersion(reported_on, count, None, settles_on)
                    for count, reported_on, settles_on, stage in outcome_rows
                    if stage == "outcome"
                ),
                secondaries=tuple(
                    ReportVersion(reported_on, numerator, denominator, settles_on)
                    for numerator, denominator, reported_on, settles_on, _window in secondary_rows
                ),
                window_days=secondary_rows[0][4] if secondary_rows else None,
                other_stage_rows=sum(1 for row in outcome_rows if row[3] != "outcome"),
            )
        )
    return tuple(evidence)


def prepare_entries(
    gold: Sequence[GoldEntry], requests: dict[str, PoolRequest], sources: PoolingSources
) -> list[PreparedEntry]:
    prepared: list[PreparedEntry] = []
    for entry in gold:
        request = requests[entry.case_id]
        evidence = load_pair_evidence(
            sources,
            entry.scope_id,
            entry.ad_id,
            request.success_event,
            request.secondary_metric,
        )
        prepared.append(PreparedEntry(entry, request, evidence))
    return prepared


def describe_delivery(item: DeliveryEvidence) -> str:
    def versions(rows: Sequence[ReportVersion]) -> str:
        parts = []
        for row in rows:
            value = "NULL" if row.numerator is None else str(row.numerator)
            if row.denominator is not None:
                value += f"/{row.denominator}"
            settles = f" settles_on={row.settles_on}" if row.settles_on else ""
            parts.append(f"{row.reported_on}:{value}{settles}")
        return "[" + "; ".join(parts) + "]"

    return (
        f"{item.delivery_id} (date {item.delivery_date}, spend {item.spend},"
        f" window_days={item.window_days}, outcomes {versions(item.outcomes)},"
        f" secondary {versions(item.secondaries)})"
    )


def _window_matured(item: DeliveryEvidence, as_of: str) -> bool | None:
    if item.window_days is None:
        return None
    end = date.fromisoformat(item.delivery_date) + timedelta(days=item.window_days)
    return end <= date.fromisoformat(as_of)


def secondary_state_lines(prepared: Sequence[PreparedEntry], inclusive: bool) -> list[str]:
    """How the gold's pending/confirmed status relates to snapshot state, window and settles_on."""
    lines: list[str] = []
    delivery_kinds: Counter[str] = Counter()
    entry_flags: Counter[tuple[str, bool, bool, bool]] = Counter()
    restated = 0
    pending_with_later_settled = 0
    pending_then_settled_ids: set[str] = set()
    for item in prepared:
        as_of = item.request.as_of
        any_pending = any_missing = any_open = False
        for delivery in item.evidence:
            seen = sorted(
                (
                    v
                    for v in delivery.secondaries
                    if within_cutoff(v.reported_on, as_of, inclusive)
                ),
                key=lambda v: v.reported_on,
            )
            matured = _window_matured(delivery, as_of)
            window_text = {True: "window ended", False: "window open", None: "no window"}[matured]
            if not seen:
                any_missing = True
                later = [v for v in delivery.secondaries if v.reported_on > as_of]
                suffix = "reports exist only after as_of" if later else "no report at all"
                delivery_kinds[f"no snapshot inside cutoff ({suffix}); {window_text}"] += 1
                continue
            latest = seen[-1]
            if any(v.numerator is not None for v in seen[:-1]) and latest.numerator is None:
                restated += 1
            if latest.numerator is None:
                any_pending = True
                if latest.settles_on is None:
                    relation = "settles_on NULL"
                elif latest.settles_on > as_of:
                    relation = "settles_on > as_of"
                else:
                    relation = "settles_on <= as_of"
                later_settled = any(
                    v.reported_on > as_of and v.numerator is not None
                    for v in delivery.secondaries
                )
                if later_settled:
                    pending_with_later_settled += 1
                    pending_then_settled_ids.add(delivery.delivery_id)
                delivery_kinds[
                    f"latest snapshot pending, {relation}, {window_text}"
                    f"{', settled version published after as_of' if later_settled else ''}"
                ] += 1
            else:
                if matured is False:
                    any_open = True
                delivery_kinds[f"latest snapshot settled; {window_text}"] += 1
        entry_flags[(item.gold.secondary_status, any_pending, any_missing, any_open)] += 1
    lines.append("  delivery-level state of the latest snapshot inside the cutoff:")
    for key, count in sorted(delivery_kinds.items()):
        lines.append(f"    {count:5d}  {key}")
    lines.append("  entry-level: gold secondary status versus snapshot state of its deliveries")
    lines.append("    (any_pending = some delivery's latest snapshot is NULL; any_missing = some")
    lines.append("     delivery has no snapshot inside the cutoff; any_open_window = some delivery")
    lines.append("     with a settled snapshot whose delivery_date + window_days is after as_of)")
    for (status, pending, missing, open_window), count in sorted(entry_flags.items()):
        lines.append(
            f"    gold={status:9s} any_pending={_yes_no(pending):3s}"
            f" any_missing={_yes_no(missing):3s}"
            f" any_open_window={_yes_no(open_window):3s}: {count} entries"
        )
    lines.append(
        f"  deliveries whose latest snapshot in the cutoff is pending but a settled version was"
        f" published after as_of: {pending_with_later_settled} (entry x delivery)"
    )
    lines.append(
        f"  deliveries where a settled snapshot was later replaced by a pending one: {restated}"
    )
    return lines


def _is_tie(exact: Fraction | None) -> bool:
    """True when the exact value sits exactly halfway between two cents."""
    return exact is not None and (exact * 100) % 1 == Fraction(1, 2)


def rounding_lines(prepared: Sequence[PreparedEntry], variant: PoolVariant) -> list[str]:
    """Does the rounding mode matter, and is the limit compared on the rounded value?"""
    modes = {
        mode: PoolVariant(
            variant.inclusive,
            variant.rule,
            variant.delivery_filter,
            variant.missing_pending,
            mode,
        )
        for mode in ROUNDING_MODES
    }
    hits: Counter[str] = Counter()
    ties: list[str] = []
    boundary: list[str] = []
    rounded_vs_exact: list[str] = []
    for item in prepared:
        key = f"{item.gold.case_id} {item.gold.ad_id}@{item.gold.scope_id}"
        base = compute_pooled(item.evidence, item.request, variant)
        per_mode = {m: compute_pooled(item.evidence, item.request, v) for m, v in modes.items()}
        for label, gold_value, exact in (
            ("primary", item.gold.primary_value, base.primary_exact),
            ("secondary", item.gold.secondary_value, base.secondary_exact),
        ):
            if not _is_tie(exact):
                continue
            shown = {
                mode: _fmt_value(got.primary_value if label == "primary" else got.secondary_value)
                for mode, got in per_mode.items()
            }
            for mode, text in shown.items():
                hits[mode] += text == _fmt_value(gold_value)
            ties.append(
                f"    {key} {label}: exact {float(exact or 0):.6f}, "
                + ", ".join(f"{mode} {text}" for mode, text in shown.items())
                + f", gold {_fmt_value(gold_value)}"
            )
        if base.secondary_exact_equals_limit:
            boundary.append(
                f"    {key}: pooled value {_fmt_value(base.secondary_value)} equals limit"
                f" {_fmt_value(item.request.secondary_limit)}, operator"
                f" {item.request.secondary_operator}; gold meets_limit="
                f"{_fmt_value(item.gold.secondary_meets)}"
                f" (we compute {_fmt_value(base.secondary_meets)})"
            )
        if base.secondary_meets != base.secondary_meets_exact:
            rounded_vs_exact.append(
                f"    {key}: rounded {_fmt_value(base.secondary_value)} -> "
                f"{_fmt_value(base.secondary_meets)}, exact fraction -> "
                f"{_fmt_value(base.secondary_meets_exact)}, gold meets_limit="
                f"{_fmt_value(item.gold.secondary_meets)}"
            )
    lines = [
        f"  entries whose exact value is exactly halfway between two cents: {len(ties)}",
        "    entries where each rounding mode reproduces the gold value: "
        + ", ".join(f"{mode} {hits[mode]}" for mode in ROUNDING_MODES),
    ]
    lines.extend(ties[: GOLD_DETAIL_LIMIT * 4])
    lines.append(f"  entries whose exact pooled secondary equals the limit: {len(boundary)}")
    lines.extend(boundary[: GOLD_DETAIL_LIMIT * 4])
    lines.append(
        "  entries where comparing the rounded value and the exact fraction to the limit"
        f" disagree: {len(rounded_vs_exact)}"
    )
    lines.extend(rounded_vs_exact[: GOLD_DETAIL_LIMIT * 4])
    return lines


def snapshot_pattern(rows: Sequence[tuple[str, int | None, int | None]]) -> str:
    """Describe the version history of one report: `pending>settled`, `settled>settled`."""
    ordered = sorted(rows, key=lambda row: row[0])
    states = ["pending" if numerator is None else "settled" for _date, numerator, _den in ordered]
    text = ">".join(states)
    settled = {(num, den) for _date, num, den in ordered if num is not None}
    if len(settled) > 1:
        text += " (settled values differ)"
    return text


def snapshot_shape_lines(dataset: Path) -> list[str]:
    """How reports are versioned per delivery across the whole Dataset (not only the gold)."""
    lines: list[str] = []
    delivery_conn = open_readonly(dataset / "delivery_report.sqlite")
    try:
        per_pair = Counter(
            count
            for (count,) in delivery_conn.execute(
                "SELECT COUNT(*) FROM delivery_report GROUP BY scope_id, ad_id"
            )
        )
    finally:
        delivery_conn.close()
    lines.append(
        "  deliveries per (scope_id, ad_id) pair in delivery_report: "
        + ", ".join(f"{size} deliveries x{count} pairs" for size, count in sorted(per_pair.items()))
    )
    for table, key_column, numerator_column, denominator in (
        ("outcome_reports", "event", "count", None),
        ("secondary_reports", "metric", "numerator", "denominator"),
    ):
        conn = open_readonly(dataset / f"{table}.sqlite")
        try:
            den_sql = denominator if denominator else "NULL"
            groups: dict[tuple[str, str], list[tuple[str, int | None, int | None]]] = {}
            for delivery_id, key, reported_on, numerator, den in conn.execute(
                f"SELECT delivery_id, {key_column}, reported_on, {numerator_column}, {den_sql}"
                f" FROM {table}"
            ):
                groups.setdefault((delivery_id, key), []).append((reported_on, numerator, den))
        finally:
            conn.close()
        patterns = Counter(snapshot_pattern(rows) for rows in groups.values())
        lines.append(f"  {table}: {len(groups)} (delivery, {key_column}) reports")
        for pattern, count in sorted(patterns.items()):
            lines.append(f"    {count:5d}  {pattern}")
        # The double-counting trap: adding every settled snapshot instead of the latest one.
        sum_all = latest_sum = 0
        for rows in groups.values():
            settled = sorted((row for row in rows if row[1] is not None), key=lambda r: r[0])
            sum_all += sum(row[1] or 0 for row in settled)
            latest_sum += (settled[-1][1] or 0) if settled else 0
        lines.append(
            f"    sum of every settled {numerator_column} over all reports: {sum_all}; sum of the"
            f" latest settled {numerator_column} per report: {latest_sum}"
            f" (adding snapshots over-counts by {sum_all - latest_sum})"
        )
    return lines


def candidate_lines(
    dataset: Path, prepared: Sequence[PreparedEntry], requests: dict[str, PoolRequest]
) -> list[str]:
    """Which ad-and-scope pairs the gold lists versus every pair found through case_scopes."""
    scopes_conn = open_readonly(dataset / "case_scopes.sqlite")
    deliveries_conn = open_readonly(dataset / "delivery_report.sqlite")
    ads_conn = open_readonly(dataset / "ads.sqlite")
    try:
        gold_pairs: dict[str, set[tuple[str, str]]] = {}
        for item in prepared:
            pair = (item.gold.ad_id, item.gold.scope_id)
            gold_pairs.setdefault(item.gold.case_id, set()).add(pair)
        categories: Counter[str] = Counter()
        gold_without_delivery = 0
        gold_outside_scopes = 0
        gold_in_ineligible = 0
        for case_id, pairs in gold_pairs.items():
            request = requests[case_id]
            scope_rows = scopes_conn.execute(
                "SELECT scope_id, eligible FROM case_scopes WHERE case_id = ?", (case_id,)
            ).fetchall()
            eligible = {scope: flag for scope, flag in scope_rows}
            found: dict[tuple[str, str], str] = {}
            for scope in eligible:
                for ad_id, first_date in deliveries_conn.execute(
                    "SELECT ad_id, MIN(delivery_date) FROM delivery_report"
                    " WHERE scope_id = ? GROUP BY ad_id",
                    (scope,),
                ):
                    found[(ad_id, scope)] = first_date
            for pair in pairs:
                if pair[1] not in eligible:
                    gold_outside_scopes += 1
                elif eligible[pair[1]] != 1:
                    gold_in_ineligible += 1
                if pair not in found:
                    gold_without_delivery += 1
            for pair, first_date in found.items():
                ad_row = ads_conn.execute(
                    "SELECT campaign_id, ad_source FROM ads WHERE ad_id = ?", (pair[0],)
                ).fetchone()
                campaign, source = ad_row if ad_row else (None, "unknown")
                key = (
                    f"{'IN GOLD    ' if pair in pairs else 'NOT IN GOLD'}"
                    f" scope eligible={eligible[pair[1]]}"
                    f" ad_source={source}"
                    f" ad_campaign={'same' if campaign == request.campaign_id else 'different'}"
                    f" first delivery {'<=' if first_date <= request.as_of else '>'} as_of"
                )
                categories[key] += 1
    finally:
        scopes_conn.close()
        deliveries_conn.close()
        ads_conn.close()
    lines = [
        "  every ad-and-scope pair with at least one delivery in a scope whose case_scopes.case_id",
        "  is the case, grouped by whether the gold lists it (counts are pairs summed over cases):",
    ]
    for key, count in sorted(categories.items()):
        lines.append(f"    {count:4d}  {key}")
    lines.append(f"  gold pairs with no delivery in the case's scopes: {gold_without_delivery}")
    lines.append(f"  gold pairs whose scope is not a scope of the case: {gold_outside_scopes}")
    lines.append(f"  gold pairs whose scope has eligible != 1: {gold_in_ineligible}")
    return lines


def primary_formula_lines(prepared: Sequence[PreparedEntry], variant: PoolVariant) -> list[str]:
    """How many gold entries each objective formula reproduces, under one variant."""
    per_objective: dict[str, list[int]] = {}
    examples: dict[str, str] = {}
    for item in prepared:
        got = compute_pooled(item.evidence, item.request, variant)
        stats = per_objective.setdefault(item.request.objective, [0, 0])
        stats[0] += 1
        if got.primary_value == item.gold.primary_value and got.primary_status == (
            item.gold.primary_status
        ):
            stats[1] += 1
        elif item.request.objective not in examples:
            examples[item.request.objective] = (
                f"{item.gold.case_id} {item.gold.ad_id}@{item.gold.scope_id}: gold"
                f" {_fmt_value(item.gold.primary_value)} got {_fmt_value(got.primary_value)}"
            )
    formulas = {
        "cost_per_outcome": "pooled spend_usd / pooled outcome count, 2 decimals",
        "max_confirmed_outcomes": "pooled outcome count",
        "net_value": "pooled outcomes * (outcome_value_usd - incentive_cost_usd) - pooled spend",
    }
    lines = []
    for objective, (total, hits) in sorted(per_objective.items()):
        lines.append(
            f"  {objective}: formula `{formulas.get(objective, 'unknown')}` reproduces"
            f" {hits} of {total} gold entries"
        )
        if objective in examples:
            lines.append(f"    first miss: {examples[objective]}")
    return lines


def variant_line(result: VariantResult, case_total: int) -> str:
    mismatches = sorted(result.field_mismatches.items())
    fields = ", ".join(f"{name} x{count}" for name, count in mismatches)
    return (
        f"  {result.variant.label()}: cases {result.cases_matching}/{case_total},"
        f" entries {result.entries_matching}/{result.entries_total}"
        f"{'; mismatching fields: ' + fields if fields else ''}"
    )


def case_detail_lines(
    result: VariantResult, prepared: Sequence[PreparedEntry], case_ids: Sequence[str]
) -> list[str]:
    lines: list[str] = []
    by_key = {(p.gold.case_id, p.gold.ad_id, p.gold.scope_id): p for p in prepared}
    totals = Counter(p.gold.case_id for p in prepared)
    for case_id in case_ids:
        diffs = result.case_diffs.get(case_id, [])
        if not diffs:
            lines.append(f"  {case_id}: MATCH ({totals[case_id]} entries)")
            continue
        lines.append(f"  {case_id}: DIFF ({len(diffs)} of {totals[case_id]} entries differ)")
        for gold, entry_diffs in diffs[:GOLD_DETAIL_LIMIT]:
            what = "; ".join(f"{d.field} expected {d.expected} got {d.got}" for d in entry_diffs)
            lines.append(f"    {gold.ad_id} @ {gold.scope_id}: {what}")
            item = by_key[(gold.case_id, gold.ad_id, gold.scope_id)]
            for delivery in item.evidence:
                lines.append(f"      {describe_delivery(delivery)}")
        if len(diffs) > GOLD_DETAIL_LIMIT:
            lines.append(f"    ... and {len(diffs) - GOLD_DETAIL_LIMIT} more differing entries")
    return lines


def evidence_shape_lines(prepared: Sequence[PreparedEntry]) -> list[str]:
    """How many deliveries and snapshot versions the gold entries sit on."""
    deliveries = [d for item in prepared for d in item.evidence]
    per_entry = Counter(len(item.evidence) for item in prepared)
    multi_outcome = sum(1 for d in deliveries if len(d.outcomes) > 1)
    multi_secondary = sum(1 for d in deliveries if len(d.secondaries) > 1)
    no_secondary = sum(1 for d in deliveries if not d.secondaries)
    no_outcome = sum(1 for d in deliveries if not d.outcomes)
    other_stage = sum(d.other_stage_rows for d in deliveries)
    after = sum(
        1
        for item in prepared
        for d in item.evidence
        if d.delivery_date > item.request.as_of
    )
    return [
        f"  gold entries: {len(prepared)}; deliveries per entry: "
        + ", ".join(f"{n} deliveries x{c}" for n, c in sorted(per_entry.items())),
        f"  deliveries (entry x delivery): {len(deliveries)}; with delivery_date > as_of: {after}",
        f"  deliveries with more than one version of the outcome report: {multi_outcome}",
        f"  deliveries with more than one version of the secondary report: {multi_secondary}",
        f"  deliveries with no success-event outcome row at all: {no_outcome}",
        f"  deliveries with no secondary row at all: {no_secondary}",
        f"  success-event rows whose stage is not 'outcome' (excluded): {other_stage}",
    ]


def _switches(variant: PoolVariant) -> tuple[bool, str, bool, bool]:
    return (variant.inclusive, variant.rule, variant.delivery_filter, variant.missing_pending)


def tied_roundings(results: Sequence[VariantResult], best: VariantResult) -> list[str]:
    """Rounding modes whose other switches equal the best variant and whose case count ties."""
    return [
        r.variant.rounding
        for r in results
        if _switches(r.variant) == _switches(best.variant)
        and r.cases_matching == best.cases_matching
    ]


def format_gold_pooling_report(
    gold: Sequence[GoldEntry],
    requests: dict[str, PoolRequest],
    prepared: Sequence[PreparedEntry],
    dataset: Path | None,
) -> str:
    case_ids = list(dict.fromkeys(entry.case_id for entry in gold))
    total = len(case_ids)
    variants = all_variants()
    results = [evaluate_variant(prepared, variant, case_ids) for variant in variants]
    best_in = best_variant(results, True)
    best_ex = best_variant(results, False)
    reference_in = next(
        r for r in results if r.variant == PoolVariant(True, "latest", False, False)
    )
    reference_ex = next(
        r for r in results if r.variant == PoolVariant(False, "latest", False, False)
    )
    lines = [
        "Gold_Set versus simple pooling (THROWAWAY analysis for task 1.9; M2 builds the real one)",
        "A gold case matches when every one of its decision_metrics_json entries is reproduced:",
        "spend_usd, qualifying_outcomes (when the gold has them), primary value and status,",
        "secondary value, status and meets_limit, plus the operator, limit and metric names.",
        "",
        f"MATCH inclusive_as_of: {best_in.cases_matching}/{total}"
        f"   (best variant: {best_in.variant.label()})",
        f"MATCH exclusive_as_of: {best_ex.cases_matching}/{total}"
        f"   (best variant: {best_ex.variant.label()})",
        "Rounding modes that tie with the best variant: inclusive "
        + ", ".join(tied_roundings(results, best_in))
        + "; exclusive "
        + ", ".join(tied_roundings(results, best_ex)),
        f"MATCH inclusive_as_of reference (rule=latest, no other switches): "
        f"{reference_in.cases_matching}/{total}",
        f"MATCH exclusive_as_of reference (rule=latest, no other switches): "
        f"{reference_ex.cases_matching}/{total}",
        "inclusive_as_of means a report with reported_on <= as_of counts;"
        " exclusive_as_of means reported_on < as_of.",
        "",
        "1. EVIDENCE SHAPE",
        "=" * 72,
        *evidence_shape_lines(prepared),
        "",
        "2. SNAPSHOT RULES",
        "=" * 72,
        *(f"  {SNAPSHOT_RULE_TEXT[rule]}" for rule in SNAPSHOT_RULES),
        "",
        "3. RESULTS FOR EVERY VARIANT (cutoff x snapshot rule x delivery filter x missing)",
        "=" * 72,
        *(variant_line(result, total) for result in results),
    ]
    for title, best in (("INCLUSIVE", best_in), ("EXCLUSIVE", best_ex)):
        part = "a" if best is best_in else "b"
        lines.extend(["", f"4{part}. {title} CUTOFF: PRIMARY FORMULAS", "=" * 72])
        lines.append(f"  variant: {best.variant.label()}")
        lines.extend(primary_formula_lines(prepared, best.variant))
    lines.extend(["", "5. ROUNDING AND LIMIT COMPARISON (best inclusive variant)", "=" * 72])
    lines.extend(rounding_lines(prepared, best_in.variant))
    for letter, title, inclusive in (("a", "INCLUSIVE", True), ("b", "EXCLUSIVE", False)):
        lines.extend(
            ["", f"6{letter}. PENDING, settles_on AND window_days ({title} cutoff)", "=" * 72]
        )
        lines.extend(secondary_state_lines(prepared, inclusive))
    lines.extend(["", "6c. VERSION HISTORY OF EVERY REPORT IN THE WHOLE DATASET", "=" * 72])
    if dataset is not None:
        lines.extend(snapshot_shape_lines(dataset))
    lines.extend(["", "7. CANDIDATE PAIRS: GOLD VERSUS ALL PAIRS OF THE CASE", "=" * 72])
    if dataset is not None:
        lines.extend(candidate_lines(dataset, prepared, requests))
    else:
        lines.append("  (not computed: no dataset folder given)")
    lines.extend(["", "8. PER-CASE STATUS", "=" * 72])
    for case_id in case_ids:
        lines.append(
            f"  {case_id}: inclusive="
            f"{'MATCH' if not best_in.case_diffs.get(case_id) else 'DIFF'}"
            f" exclusive={'MATCH' if not best_ex.case_diffs.get(case_id) else 'DIFF'}"
            f" | reference rule=latest: inclusive="
            f"{'MATCH' if not reference_in.case_diffs.get(case_id) else 'DIFF'}"
            f" exclusive={'MATCH' if not reference_ex.case_diffs.get(case_id) else 'DIFF'}"
        )
    for title, best in (("INCLUSIVE", best_in), ("EXCLUSIVE", best_ex)):
        lines.extend(["", f"9. DETAILS, {title} CUTOFF ({best.variant.label()})", "=" * 72])
        lines.extend(case_detail_lines(best, prepared, case_ids))
    for title, reference in (("INCLUSIVE", reference_in), ("EXCLUSIVE", reference_ex)):
        lines.extend(
            [
                "",
                f"10. DETAILS, {title} CUTOFF, REFERENCE ({reference.variant.label()})",
                "=" * 72,
            ]
        )
        lines.extend(case_detail_lines(reference, prepared, case_ids))
    return "\n".join(lines) + "\n"


def run_gold_pooling(root: Path) -> str:
    """Write `docs/inspection/gold_pooling.txt` from the gold file and the Dataset."""
    dataset = dataset_dir(root)
    _header, gold_rows = read_csv_rows(dataset / GOLD_FILE_NAME)
    _header, request_rows = read_csv_rows(dataset / REQUEST_CSV_NAMES[1])
    requests = {
        request.case_id: request for request in (build_pool_request(row) for row in request_rows)
    }
    gold = parse_gold_entries(gold_rows)
    sources = open_pooling_sources(dataset)
    try:
        prepared = prepare_entries(gold, requests, sources)
    finally:
        sources.close()
    report = format_gold_pooling_report(gold, requests, prepared, dataset)
    write_text_lf(root / GOLD_POOLING_FILE, report)
    return report


# ---------------------------------------------------------------------------
# --q9: answers to Q8 (as_of boundary) and Q9 (sample versus scored case_id overlap)
# ---------------------------------------------------------------------------

Q9_FILE = Path("docs") / "inspection" / "q9.txt"
Q8_Q9_ANSWERS_FILE = Path("docs") / "inspection" / "q8_q9_answers.txt"
CASE_SCOPES_FILE_NAME = "case_scopes.sqlite"
BRIEFS_DIR_NAME = "campaign_briefs"
BRIEF_CAMPAIGN_ID = re.compile(r"\*\*Campaign ID\*\*\s*`([^`]+)`")
Q9_LIST_LIMIT = 20
_CASE_STATUS_LINE = re.compile(
    r"^\s+(\S+): inclusive=(MATCH|DIFF) exclusive=(MATCH|DIFF) \|", re.MULTILINE
)


class AnswerError(Exception):
    """An answer cannot be derived from the inspection files. The message says why."""


@dataclass(frozen=True)
class Q8Evidence:
    """What `docs/inspection/gold_pooling.txt` says about the two as_of cutoffs."""

    inclusive_matched: int
    exclusive_matched: int
    total: int
    exclusive_failures: tuple[str, ...]  # match with the inclusive cutoff only
    failure_report_dates: tuple[tuple[str, tuple[str, ...]], ...]  # case -> secondary dates
    status_flips: int  # gold entries that say confirmed where the exclusive cutoff says pending


@dataclass(frozen=True)
class IdRange:
    """The numeric parts (trailing digits) of a set of case_ids."""

    count: int
    numbered: int
    distinct_numbers: int
    minimum: int | None
    maximum: int | None
    unused: tuple[int, ...]  # numbers between minimum and maximum that no case_id uses

    @property
    def contiguous(self) -> bool:
        return self.minimum is not None and not self.unused and self.distinct_numbers == self.count

    def text(self) -> str:
        return "-" if self.minimum is None else f"{self.minimum}..{self.maximum}"


@dataclass(frozen=True)
class ScopeOverlap:
    """How the distinct `case_scopes.case_id` values relate to the two request files."""

    rows_with_case_id: int
    null_rows: int
    distinct: int
    in_scored: tuple[str, ...]
    in_sample: tuple[str, ...]
    in_both: tuple[str, ...]
    in_neither: tuple[str, ...]
    scored_without_scopes: int
    sample_without_scopes: int


@dataclass(frozen=True)
class Q9Analysis:
    scored_rows: int
    sample_rows: int
    scored_ids: tuple[str, ...]
    sample_ids: tuple[str, ...]
    overlap: tuple[str, ...]
    scored_range: IdRange
    sample_range: IdRange
    scopes: ScopeOverlap | None  # None when case_scopes.sqlite is missing


def case_number(case_id: str) -> int | None:
    """The trailing digits of a case_id as a number (`case_036` -> 36), else None."""
    match = re.search(r"(\d+)$", case_id)
    return int(match.group(1)) if match else None


def _id_sort_key(case_id: str) -> tuple[bool, int, str]:
    number = case_number(case_id)
    return (number is None, number or 0, case_id)


def _sorted_ids(ids: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(ids, key=_id_sort_key))


def _id_list(ids: Sequence[str], limit: int = Q9_LIST_LIMIT) -> str:
    if not ids:
        return "-"
    shown = ", ".join(ids[:limit])
    return shown + (f" ... and {len(ids) - limit} more" if len(ids) > limit else "")


def distinct_case_ids(rows: Iterable[Row]) -> set[str]:
    return {case_id for row in rows if (case_id := cell(row, "case_id")) is not None}


def id_range(ids: Sequence[str]) -> IdRange:
    numbers = {number for number in (case_number(item) for item in ids) if number is not None}
    numbered = sum(1 for item in ids if case_number(item) is not None)
    if not numbers:
        return IdRange(len(ids), 0, 0, None, None, ())
    low, high = min(numbers), max(numbers)
    unused = tuple(number for number in range(low, high + 1) if number not in numbers)
    return IdRange(len(ids), numbered, len(numbers), low, high, unused)


def analyze_q9(
    scored_rows: Sequence[Row],
    sample_rows: Sequence[Row],
    scope_case_ids: Sequence[str] | None = None,
    scope_null_rows: int = 0,
) -> Q9Analysis:
    """Compute the case_id overlap and the supporting numbers (pure, no file access)."""
    scored = distinct_case_ids(scored_rows)
    sample = distinct_case_ids(sample_rows)
    scored_ids, sample_ids = _sorted_ids(scored), _sorted_ids(sample)
    scopes: ScopeOverlap | None = None
    if scope_case_ids is not None:
        distinct = set(scope_case_ids)
        scopes = ScopeOverlap(
            rows_with_case_id=len(scope_case_ids),
            null_rows=scope_null_rows,
            distinct=len(distinct),
            in_scored=_sorted_ids(distinct & scored),
            in_sample=_sorted_ids(distinct & sample),
            in_both=_sorted_ids(distinct & scored & sample),
            in_neither=_sorted_ids(distinct - scored - sample),
            scored_without_scopes=len(scored - distinct),
            sample_without_scopes=len(sample - distinct),
        )
    return Q9Analysis(
        scored_rows=len(scored_rows),
        sample_rows=len(sample_rows),
        scored_ids=scored_ids,
        sample_ids=sample_ids,
        overlap=_sorted_ids(scored & sample),
        scored_range=id_range(scored_ids),
        sample_range=id_range(sample_ids),
        scopes=scopes,
    )


def read_case_scope_ids(path: Path) -> tuple[tuple[str, ...], int] | None:
    """The non-null `case_scopes.case_id` values (one per row) and the NULL row count."""
    if not path.is_file():
        return None
    conn = open_readonly(path)
    try:
        rows = conn.execute("SELECT case_id FROM case_scopes").fetchall()
    except sqlite3.Error as error:
        raise AnswerError(f"cannot read case_scopes.case_id in {path.name}: {error}") from error
    finally:
        conn.close()
    present = tuple(str(row[0]) for row in rows if row[0] is not None)
    return present, len(rows) - len(present)


def read_brief_campaigns(folder: Path) -> dict[str, tuple[str, ...]] | None:
    """Campaign IDs named by each `*.md` brief (the `**Campaign ID**` line). None if no folder."""
    if not folder.is_dir():
        return None
    briefs: dict[str, tuple[str, ...]] = {}
    for path in sorted(folder.glob("*.md"), key=lambda item: item.name):
        text = path.read_text(encoding="utf-8", errors="replace")
        briefs[path.name] = tuple(BRIEF_CAMPAIGN_ID.findall(text))
    return briefs


def _normalize_text(text: str) -> str:
    return " ".join(text.split())


def format_q9_overlap_section(analysis: Q9Analysis) -> list[str]:
    lines = ["1. OVERLAP OF case_id SETS (sample versus scored)", "=" * 72]
    lines.append(
        f"scored file: rows={analysis.scored_rows} distinct case_ids={len(analysis.scored_ids)}"
    )
    lines.append(
        f"sample file: rows={analysis.sample_rows} distinct case_ids={len(analysis.sample_ids)}"
    )
    lines.append(f"case_ids in both files (overlap): {len(analysis.overlap)}")
    lines.append(f"overlapping case_ids: {', '.join(analysis.overlap) or '-'}")
    lines.append(f"sample-only case_ids: {len(analysis.sample_ids) - len(analysis.overlap)}")
    lines.append(f"scored-only case_ids: {len(analysis.scored_ids) - len(analysis.overlap)}")
    return lines


def format_q9_range_section(analysis: Q9Analysis) -> list[str]:
    lines = ["2. NUMERIC RANGE AND CONTIGUITY (number = trailing digits of the case_id)", "=" * 72]
    for label, rng in (("scored", analysis.scored_range), ("sample", analysis.sample_range)):
        lines.append(
            f"{label}: {rng.count} case_ids, numeric range {rng.text()}, "
            f"case_ids without a numeric part: {rng.count - rng.numbered}"
        )
        lines.append(
            f"  numbers inside the range that no {label} case_id uses: {len(rng.unused)}; "
            f"contiguous: {_yes_no(rng.contiguous)}"
        )
    scored = analysis.scored_range
    if scored.minimum is None or scored.maximum is None:
        lines.append("no scored numeric range, so the sample-inside-range check is skipped")
        return lines
    low, high = scored.minimum, scored.maximum
    scored_set = set(analysis.scored_ids)
    numbered = [(item, case_number(item)) for item in analysis.sample_ids]
    inside = [item for item, number in numbered if number is not None and low <= number <= high]
    below = [item for item, number in numbered if number is not None and number < low]
    above = [item for item, number in numbered if number is not None and number > high]
    lines.append(f"sample case_ids inside the scored numeric range {low}..{high}: {len(inside)}")
    lines.append(f"  listed: {_id_list(inside)}")
    lines.append(f"  of those, also scored: {sum(1 for item in inside if item in scored_set)}")
    lines.append(
        f"  of those, in a gap of the scored range (not scored): "
        f"{sum(1 for item in inside if item not in scored_set)}"
    )
    lines.append(f"sample case_ids below the scored range: {len(below)} ({_id_list(below)})")
    lines.append(f"sample case_ids above the scored range: {len(above)} ({_id_list(above)})")
    sample_numbers = {number for _item, number in numbered if number is not None}
    same_number = [
        item for item in analysis.scored_ids if case_number(item) in sample_numbers
    ]
    lines.append(
        f"scored case_ids whose numeric part equals the numeric part of a sample case_id: "
        f"{len(same_number)} ({_id_list(same_number)})"
    )
    return lines


def format_q9_scope_section(analysis: Q9Analysis) -> list[str]:
    lines = ["3. case_scopes.case_id (read-only sqlite)", "=" * 72]
    scopes = analysis.scopes
    if scopes is None:
        lines.append(f"{CASE_SCOPES_FILE_NAME} not found: this check is skipped")
        return lines
    lines.append(
        f"case_scopes rows with a case_id: {scopes.rows_with_case_id}; "
        f"rows with NULL case_id: {scopes.null_rows}"
    )
    lines.append(f"distinct case_ids in case_scopes: {scopes.distinct}")
    lines.append(f"  in the scored set: {len(scopes.in_scored)}")
    lines.append(f"  in the sample set: {len(scopes.in_sample)}")
    lines.append(f"  in both sets: {len(scopes.in_both)}")
    neither_range = id_range(scopes.in_neither)
    lines.append(
        f"  in neither set: {len(scopes.in_neither)} (numeric range {neither_range.text()}; "
        f"first {Q9_LIST_LIMIT}: {_id_list(scopes.in_neither)})"
    )
    gaps = set(analysis.scored_range.unused)
    neither_in_gaps = sum(1 for item in scopes.in_neither if case_number(item) in gaps)
    lines.append(
        f"  of those in neither set, numbered inside a gap of the scored range: {neither_in_gaps}"
    )
    lines.append(f"scored case_ids with no case_scopes row: {scopes.scored_without_scopes}")
    lines.append(f"sample case_ids with no case_scopes row: {scopes.sample_without_scopes}")
    return lines


def format_q9_campaign_section(
    scored_rows: Sequence[Row],
    sample_rows: Sequence[Row],
    briefs: dict[str, tuple[str, ...]] | None,
) -> list[str]:
    lines = ["4. CAMPAIGNS AND BRIEF FILES", "=" * 72]

    def campaigns(rows: Sequence[Row]) -> set[str]:
        return {c for row in rows if (c := cell(row, "campaign_id")) is not None}

    scored, sample = campaigns(scored_rows), campaigns(sample_rows)
    lines.append(f"distinct campaign_ids: scored {len(scored)}, sample {len(sample)}")
    lines.append(f"  in both files: {len(scored & sample)}")
    scored_only, sample_only = sorted(scored - sample), sorted(sample - scored)
    lines.append(f"  only in the scored file: {len(scored_only)} ({_id_list(scored_only)})")
    lines.append(f"  only in the sample file: {len(sample_only)} ({_id_list(sample_only)})")
    if briefs is None:
        lines.append(f"{BRIEFS_DIR_NAME}/ not found: the brief check is skipped")
        return lines
    named = {item for ids in briefs.values() for item in ids}
    without_id = sorted(name for name, ids in briefs.items() if not ids)
    lines.append(
        f"brief files (*.md): {len(briefs)}; naming a campaign id: {len(briefs) - len(without_id)}"
    )
    lines.append(f"  brief files without a campaign id: {len(without_id)} ({_id_list(without_id)})")
    used_scored = sorted(name for name, ids in briefs.items() if scored & set(ids))
    used_sample = sorted(name for name, ids in briefs.items() if sample & set(ids))
    lines.append(f"  brief files used by scored requests: {len(used_scored)}")
    lines.append(f"  brief files used by sample requests: {len(used_sample)}")
    lines.append(f"  brief files used by both: {len(set(used_scored) & set(used_sample))}")
    lines.append(
        f"  brief files used by sample only: {len(set(used_sample) - set(used_scored))}; "
        f"by scored only: {len(set(used_scored) - set(used_sample))}"
    )
    lines.append(f"scored campaign_ids with no brief: {len(scored - named)}")
    lines.append(f"sample campaign_ids with no brief: {len(sample - named)}")
    return lines


def format_q9_text_section(
    scored_rows: Sequence[Row], sample_rows: Sequence[Row], gold_ids: Sequence[str] | None
) -> list[str]:
    lines = ["5. REQUEST TEXT DUPLICATES AND THE GOLD FILE", "=" * 72]
    by_question: dict[str, list[str]] = {}
    by_content: dict[tuple[tuple[str, str | None], ...], list[str]] = {}
    for row in scored_rows:
        case_id = cell(row, "case_id") or "(no id)"
        question = cell(row, "question")
        if question is not None:
            by_question.setdefault(_normalize_text(question), []).append(case_id)
        by_content.setdefault(_content_key(row), []).append(case_id)
    same_question: list[str] = []
    same_content: list[str] = []
    for row in sample_rows:
        case_id = cell(row, "case_id") or "(no id)"
        question = cell(row, "question")
        if question is not None and _normalize_text(question) in by_question:
            matches = by_question[_normalize_text(question)]
            same_question.append(f"{case_id}={'/'.join(matches)}")
        if _content_key(row) in by_content:
            same_content.append(f"{case_id}={'/'.join(by_content[_content_key(row)])}")
    lines.append(
        f"sample questions identical (whitespace normalised) to a scored question: "
        f"{len(same_question)} of {len(sample_rows)} ({_id_list(same_question)})"
    )
    lines.append(
        f"sample rows identical to a scored row in every column except case_id: "
        f"{len(same_content)} of {len(sample_rows)} ({_id_list(same_content)})"
    )
    if gold_ids is None:
        lines.append(f"gold file {GOLD_FILE_NAME} not found: the gold check is skipped")
        return lines
    gold = set(gold_ids)
    sample, scored = distinct_case_ids(sample_rows), distinct_case_ids(scored_rows)
    lines.append(
        f"gold file {GOLD_FILE_NAME}: {len(gold)} distinct case_ids; "
        f"in the sample set: {len(gold & sample)}; in the scored set: {len(gold & scored)}; "
        f"in neither: {len(gold - sample - scored)}"
    )
    return lines


def _content_key(row: Row) -> tuple[tuple[str, str | None], ...]:
    """Every column except case_id, with text whitespace normalised (a row fingerprint)."""
    return tuple(
        (column, _normalize_text(value) if value is not None else None)
        for column, value in sorted(row.items())
        if column != "case_id"
    )


def format_q9_report(
    analysis: Q9Analysis,
    scored_rows: Sequence[Row],
    sample_rows: Sequence[Row],
    briefs: dict[str, tuple[str, ...]] | None,
    gold_ids: Sequence[str] | None,
) -> str:
    lines = [
        "Q9: do sample case_id values overlap the scored case_id values? (read-only)",
        f"Answer: {q9_answer_line(analysis)[len('Q9: '):]}",
        "",
    ]
    for section in (
        format_q9_overlap_section(analysis),
        format_q9_range_section(analysis),
        format_q9_scope_section(analysis),
        format_q9_campaign_section(scored_rows, sample_rows, briefs),
        format_q9_text_section(scored_rows, sample_rows, gold_ids),
    ):
        lines.extend(section)
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def q9_answer_line(analysis: Q9Analysis) -> str:
    sample, scored = len(analysis.sample_ids), len(analysis.scored_ids)
    if not analysis.overlap:
        return (
            f"Q9: NO, none of the {sample} sample case_ids appears among the {scored} scored "
            f"case_ids (overlap 0)."
        )
    return (
        f"Q9: YES, {len(analysis.overlap)} of the {sample} sample case_ids also appear among "
        f"the {scored} scored case_ids: {_id_list(analysis.overlap)}."
    )


def _match_counts(text: str, name: str) -> tuple[int, int]:
    found = re.search(rf"^MATCH {name}_as_of: (\d+)/(\d+)", text, re.MULTILINE)
    if found is None:
        raise AnswerError(
            f"cannot answer Q8: no line 'MATCH {name}_as_of: <matched>/<total>' in "
            f"{GOLD_POOLING_FILE.as_posix()}. "
            "Run `python -m adpilot.inspection --gold-pooling` first."
        )
    return int(found.group(1)), int(found.group(2))


def _exclusive_detail_lines(text: str) -> list[str]:
    lines = text.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith("9. DETAILS, EXCLUSIVE CUTOFF (")),
        None,
    )
    if start is None:
        return []
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"\d+[a-c]?\. ", lines[i])),
        len(lines),
    )
    return lines[start + 1 : end]


def parse_q8_evidence(text: str) -> Q8Evidence:
    """Read the two MATCH lines (required) and the per-case detail (optional) of the report."""
    inclusive, inclusive_total = _match_counts(text, "inclusive")
    exclusive, exclusive_total = _match_counts(text, "exclusive")
    if inclusive_total != exclusive_total or inclusive_total == 0:
        raise AnswerError(
            f"cannot answer Q8: the MATCH lines disagree on the number of gold cases "
            f"({inclusive}/{inclusive_total} versus {exclusive}/{exclusive_total})."
        )
    failures = tuple(
        case_id
        for case_id, inclusive_status, exclusive_status in _CASE_STATUS_LINE.findall(text)
        if inclusive_status == "MATCH" and exclusive_status == "DIFF"
    )
    dates: dict[str, list[str]] = {}
    flips = 0
    current: str | None = None
    for line in _exclusive_detail_lines(text):
        head = re.match(r"^  (\S+): (MATCH|DIFF)", line)
        if head is not None:
            current = head.group(1) if head.group(2) == "DIFF" else None
            if current is not None:
                dates.setdefault(current, [])
            continue
        if current is not None:
            for group in re.findall(r"secondary \[([^\]]*)\]", line):
                dates[current].extend(re.findall(r"(\d{4}-\d{2}-\d{2}):", group))
        flips += "secondary_status expected confirmed got pending" in line
    return Q8Evidence(
        inclusive_matched=inclusive,
        exclusive_matched=exclusive,
        total=inclusive_total,
        exclusive_failures=failures,
        failure_report_dates=tuple((case, tuple(found)) for case, found in dates.items()),
        status_flips=flips,
    )


def q8_answer_line(evidence: Q8Evidence) -> str:
    """The Q8 answer, derived only from the two match counts."""
    counts = (
        f"the gold reproduces {evidence.inclusive_matched}/{evidence.total} cases with "
        f"reported_on <= as_of and {evidence.exclusive_matched}/{evidence.total} with "
        f"reported_on < as_of."
    )
    if evidence.inclusive_matched > evidence.exclusive_matched:
        return (
            "Q8: YES, a report published exactly on the as_of date counts "
            f"(inclusive cutoff, reported_on <= as_of); {counts}"
        )
    if evidence.exclusive_matched > evidence.inclusive_matched:
        return (
            "Q8: NO, a report published exactly on the as_of date does not count "
            f"(exclusive cutoff, reported_on < as_of); {counts}"
        )
    raise AnswerError(f"cannot answer Q8: both cutoffs fit the gold equally well; {counts}")


def format_q8_evidence(evidence: Q8Evidence, as_of_by_case: dict[str, str]) -> list[str]:
    source = GOLD_POOLING_FILE.as_posix()
    lines = [
        f"EVIDENCE FOR Q8 (source: {source}, written by --gold-pooling)",
        f"- 'MATCH inclusive_as_of: {evidence.inclusive_matched}/{evidence.total}': "
        "every gold metric is reproduced for these cases when reported_on <= as_of.",
        f"- 'MATCH exclusive_as_of: {evidence.exclusive_matched}/{evidence.total}': "
        "the same pooling with reported_on < as_of.",
    ]
    failures = evidence.exclusive_failures
    lines.append(
        f"- cases that match only under the inclusive cutoff ({len(failures)}): "
        f"{_id_list(failures)}"
    )
    report_dates = dict(evidence.failure_report_dates)
    on_as_of = [
        case
        for case in failures
        if case in as_of_by_case and as_of_by_case[case] in report_dates.get(case, ())
    ]
    other = [case for case in failures if case not in on_as_of]
    if on_as_of:
        details = "; ".join(
            f"{case} as_of {as_of_by_case[case]}" for case in on_as_of[:Q9_LIST_LIMIT]
        )
        lines.append(
            f"- reason: in {len(on_as_of)} of those {len(failures)} cases a secondary report is "
            f"published exactly on the request's as_of date ({details}). The exclusive cutoff "
            f"drops it, so the secondary value is null and its status is pending, while the "
            f"gold says confirmed ({evidence.status_flips} gold entries in the exclusive detail)."
        )
    if other:
        lines.append(
            f"- not explained by a report dated on as_of (as_of read from "
            f"{REQUEST_CSV_NAMES[1]}): {_id_list(other)}"
        )
    if not failures:
        lines.append("- no per-case failures were listed under the exclusive cutoff.")
    return lines


def format_q9_evidence(analysis: Q9Analysis) -> list[str]:
    lines = [
        f"EVIDENCE FOR Q9 (source: {Q9_FILE.as_posix()}, written by --q9)",
        f"- {REQUEST_CSV_NAMES[0]}: {analysis.scored_rows} rows, {len(analysis.scored_ids)} "
        f"distinct case_ids, numeric range {analysis.scored_range.text()}, "
        f"contiguous: {_yes_no(analysis.scored_range.contiguous)} "
        f"({len(analysis.scored_range.unused)} unused numbers in the range).",
        f"- {REQUEST_CSV_NAMES[1]}: {analysis.sample_rows} rows, {len(analysis.sample_ids)} "
        f"distinct case_ids, numeric range {analysis.sample_range.text()}.",
        f"- case_ids in both files: {len(analysis.overlap)} "
        f"({', '.join(analysis.overlap) or '-'}).",
    ]
    scopes = analysis.scopes
    if scopes is not None:
        lines.append(
            f"- {CASE_SCOPES_FILE_NAME}: {scopes.distinct} distinct case_ids; "
            f"{len(scopes.in_scored)} in the scored set, {len(scopes.in_sample)} in the sample "
            f"set, {len(scopes.in_both)} in both, {len(scopes.in_neither)} in neither."
        )
    return lines


def build_answers_text(
    q8: Q8Evidence, as_of_by_case: dict[str, str], analysis: Q9Analysis
) -> str:
    lines = [q8_answer_line(q8), q9_answer_line(analysis), ""]
    lines.extend(format_q8_evidence(q8, as_of_by_case))
    lines.append("")
    lines.extend(format_q9_evidence(analysis))
    return "\n".join(lines) + "\n"


def run_q9(root: Path) -> tuple[str, Q9Analysis]:
    """Write `docs/inspection/q9.txt` from the Dataset (read-only) and return the analysis."""
    dataset = dataset_dir(root)
    scored = load_request_table(dataset / REQUEST_CSV_NAMES[0], "scored")
    sample = load_request_table(dataset / REQUEST_CSV_NAMES[1], "sample")
    for table in (scored, sample):
        if not table.present:
            raise AnswerError(f"cannot answer Q9: {dataset / table.name} is missing")
    scope_data = read_case_scope_ids(dataset / CASE_SCOPES_FILE_NAME)
    scope_ids, null_rows = scope_data if scope_data is not None else (None, 0)
    analysis = analyze_q9(scored.rows, sample.rows, scope_ids, null_rows)
    gold_path = dataset / GOLD_FILE_NAME
    gold_ids = (
        sorted(distinct_case_ids(read_csv_rows(gold_path)[1])) if gold_path.is_file() else None
    )
    report = format_q9_report(
        analysis,
        scored.rows,
        sample.rows,
        read_brief_campaigns(dataset / BRIEFS_DIR_NAME),
        gold_ids,
    )
    write_text_lf(root / Q9_FILE, report)
    return report, analysis


def run_q8_q9_answers(root: Path, analysis: Q9Analysis) -> str:
    """Write `docs/inspection/q8_q9_answers.txt`. Fails clearly when Q8 cannot be derived."""
    gold_pooling = root / GOLD_POOLING_FILE
    if not gold_pooling.is_file():
        raise AnswerError(
            f"cannot answer Q8: {GOLD_POOLING_FILE.as_posix()} is missing. "
            "Run `python -m adpilot.inspection --gold-pooling` first."
        )
    evidence = parse_q8_evidence(gold_pooling.read_text(encoding="utf-8-sig"))
    sample_path = dataset_dir(root) / REQUEST_CSV_NAMES[1]
    as_of_by_case: dict[str, str] = {}
    if sample_path.is_file():
        for row in read_csv_rows(sample_path)[1]:
            case_id, as_of = cell(row, "case_id"), cell(row, "as_of")
            if case_id is not None and as_of is not None:
                as_of_by_case[case_id] = as_of
    text = build_answers_text(evidence, as_of_by_case, analysis)
    write_text_lf(root / Q8_Q9_ANSWERS_FILE, text)
    return text


Q10_CAPS_FILE = Path("docs") / "inspection" / "q10_caps.txt"
Q10_SECTION = "Q10"
CAPS_SECTION = "CAPS"
SECTION_ORDER = (Q10_SECTION, CAPS_SECTION)
_SECTION_HEADER = re.compile(r"^== ([A-Z0-9_]+) ==$")
COST_FEASIBILITY_FIELDS = (
    "estimated_cost_usd",
    "available_for_test_usd",
    "fits_budget",
    "fits_deadline",
)
Q10_SNIPPET_COUNT = 5
Json = dict[str, object]


def parse_sections(text: str) -> dict[str, list[str]]:
    """Split a file into `== NAME ==` sections. Lines before the first header are dropped."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        header = _SECTION_HEADER.match(line)
        if header is not None:
            current = sections.setdefault(header.group(1), [])
            current.clear()
        elif current is not None:
            current.append(line)
    for body in sections.values():
        while body and not body[-1].strip():
            body.pop()
    return sections


def render_sections(sections: dict[str, list[str]]) -> str:
    """Join sections in a fixed order (known names first, others alphabetical), LF-ended."""
    known = [name for name in SECTION_ORDER if name in sections]
    others = sorted(name for name in sections if name not in SECTION_ORDER)
    blocks = [[f"== {name} ==", *sections[name]] for name in (*known, *others)]
    return "\n\n".join("\n".join(block) for block in blocks) + "\n"


def write_section(path: Path, name: str, body: Sequence[str]) -> str:
    """Rewrite only section `name` of `path`; every other section is kept as it was."""
    existing = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    sections = parse_sections(existing)
    sections[name] = list(body)
    text = render_sections(sections)
    write_text_lf(path, text)
    return text


@dataclass(frozen=True)
class Affordability:
    """Budget arithmetic of one test: what is left after the rollout and what the test costs."""

    budget: Decimal
    rollout: Decimal
    available: Decimal
    arms: int
    per_arm: Decimal
    fee: Decimal
    cost: Decimal
    shortfall: Decimal
    room: Decimal

    @property
    def fits(self) -> bool:
        return self.cost <= self.available


def compute_affordability(
    budget: Decimal,
    allocations: Sequence[Decimal],
    per_arm: Decimal,
    arms: int = 2,
    fee: Decimal = Decimal(0),
) -> Affordability:
    """available = budget - sum(allocations); cost = arms * per_arm + fee."""
    rollout = sum(allocations, Decimal(0))
    available = budget - rollout
    cost = per_arm * arms + fee
    zero = Decimal(0)
    return Affordability(
        budget=budget,
        rollout=rollout,
        available=available,
        arms=arms,
        per_arm=per_arm,
        fee=fee,
        cost=cost,
        shortfall=max(cost - available, zero),
        room=max(available - cost, zero),
    )


_PER_ARM_PRICE = re.compile(
    r"\$(\d+(?:\.\d+)?)(?:\s+of media)?(?:\s+(?:for each|per|each)\s+arm|-per-arm)", re.I
)
_FEE_PRICE = re.compile(
    r"(?:one-time|setup)\s+\$(\d+(?:\.\d+)?)|\$(\d+(?:\.\d+)?)\s+(?:one-time\s+)?(?:setup\s+)?fee",
    re.I,
)
_MINIMUM = re.compile(r"\bat least \$\d|\bminimum\b", re.I)
_RESULT_DEADLINE = re.compile(
    rf"\b(?:by|before)\s+({_MONTHS})\s+(\d{{1,2}})\b|\b({_MONTHS})\s+(\d{{1,2}})\s+result deadline",
)
_DAY_OR_DATE = re.compile(rf"\bdays?\b|\b{_MONTHS}\s+\d|\d{{4}}-\d{{2}}-\d{{2}}")
_REVIEW_DATE = re.compile(r"\breview date\b", re.I)
_SIGNED_SOURCE = re.compile(r"\bsigned\b[^.]{0,40}\b(?:quote|note|inventory)\b", re.I)
_BALANCE = re.compile(r"\bbalance\b", re.I)
_TESTING_ALLOWANCE = re.compile(r"\*\*Testing allowance\*\*\s*(.+)")
_TOTAL_BUDGET = re.compile(r"\*\*Total budget\*\*\s*(.+)")
_DECISION_DEADLINE_LINE = re.compile(r"\*\*Decision deadline\*\*\s*(.+)")
_FACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("per-arm price in text", _PER_ARM_PRICE),
    ("one-time or setup fee in text", _FEE_PRICE),
    ("minimum per arm wording", _MINIMUM),
    ("result deadline as a month and day", _RESULT_DEADLINE),
    ("review date wording", _REVIEW_DATE),
    ("signed quote, note or inventory named (price not in the text)", _SIGNED_SOURCE),
    ("balance after the rollout wording", _BALANCE),
)


def extract_price_terms(question: str) -> tuple[Decimal | None, Decimal | None]:
    """Per-arm price and one-time fee quoted in a question (profiling only, not rule logic)."""
    flat = re.sub(r"\s+", " ", question)
    per_arm = _PER_ARM_PRICE.search(flat)
    fee = _FEE_PRICE.search(flat)
    fee_text = (fee.group(1) or fee.group(2)) if fee is not None else None
    return (
        Decimal(per_arm.group(1)) if per_arm is not None else None,
        Decimal(fee_text) if fee_text is not None else None,
    )


def _money(value: Decimal | None) -> str:
    if value is None:
        return "-"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _json_list(text: str | None) -> list[Json]:
    """A gold JSON cell as a list of objects. Empty or malformed cells give an empty list."""
    if text is None or not text.strip():
        return []
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def gold_rollout(gold: Row) -> list[Decimal]:
    """The allocation_usd amounts of a gold row."""
    items = _json_list(gold.get("allocations_json"))
    amounts = (_dec(item.get("allocation_usd")) for item in items)
    return [amount for amount in amounts if amount is not None]


def proposed_comparisons(gold: Row) -> list[Json]:
    items = _json_list(gold.get("comparisons_json"))
    return [item for item in items if item.get("status") == "proposed"]


def priced_requests(rows: Sequence[Row]) -> list[str]:
    """case_ids whose question names a per-arm price or fee that is not the request budget."""
    found: list[str] = []
    for hit in find_test_prices(rows):
        if ("per_arm_or_block" in hit.triggers or "one_time_or_fee" in hit.triggers) and (
            hit.case_id not in found
        ):
            found.append(hit.case_id)
    return found


def _arith_lines(case_id: str, request: Row, gold: Row) -> tuple[list[str], bool]:
    """Reconstruct one gold test's arithmetic. Returns the lines and whether all checks hold."""
    budget = _dec(cell(request, "budget_usd")) or Decimal(0)
    per_arm, fee = extract_price_terms(request.get("question") or "")
    comparisons = proposed_comparisons(gold)
    comparison = comparisons[0] if comparisons else {}
    arms_value = comparison.get("arms")
    arms = len(arms_value) if isinstance(arms_value, list) and arms_value else 2
    result = compute_affordability(
        budget, gold_rollout(gold), per_arm or Decimal(0), arms, fee or Decimal(0)
    )
    unallocated = _dec(gold.get("unallocated_budget_usd"))
    gold_cost = _dec(comparison.get("estimated_cost_usd"))
    gold_avail = _dec(comparison.get("available_for_test_usd"))
    gold_fits = comparison.get("fits_budget")
    checks = {
        "available_for_test_usd == budget - sum(allocations)": gold_avail == result.available,
        "available_for_test_usd == unallocated_budget_usd": gold_avail == unallocated,
        "estimated_cost_usd == arms * per-arm price + fee": gold_cost == result.cost,
        "fits_budget == (cost <= available)": gold_fits == result.fits,
    }
    lines = [
        f"{case_id}: request budget {_money(budget)}, per-arm price {_money(per_arm)}, "
        f"fee {_money(fee)}, arms in gold {arms}",
        f"  rollout allocations {[_money(a) for a in gold_rollout(gold)]} "
        f"sum {_money(result.rollout)}; gold unallocated_budget_usd {_money(unallocated)}",
        f"  budget - rollout = {_money(result.available)}; gold available_for_test_usd "
        f"{_money(gold_avail)}",
        f"  test cost = {arms} x {_money(per_arm)} + {_money(fee or Decimal(0))} = "
        f"{_money(result.cost)}; "
        f"gold estimated_cost_usd {_money(gold_cost)}",
        f"  shortfall {_money(result.shortfall)}, room {_money(result.room)}; "
        f"gold fits_budget {gold_fits}",
        f"  gold comparison keys: {sorted(comparison)}",
        f"  gold rationale: {(gold.get('rationale') or '').strip()}",
    ]
    lines.extend(f"  check {'yes' if ok else 'NO '}: {name}" for name, ok in checks.items())
    lines.append(
        f"  gold unallocated_budget_usd ignores the test cost: "
        f"{'yes' if unallocated == result.available else 'no'}"
    )
    return lines, all(checks.values())


def _unallocated_lines(requests: dict[str, Row], gold_rows: Sequence[Row]) -> list[str]:
    equal = 0
    total = 0
    off: list[str] = []
    for gold in gold_rows:
        request = requests.get(gold.get("case_id") or "")
        unallocated = _dec(gold.get("unallocated_budget_usd"))
        budget = _dec(cell(request, "budget_usd")) if request is not None else None
        if budget is None or unallocated is None:
            continue
        total += 1
        if unallocated == budget - sum(gold_rollout(gold), Decimal(0)):
            equal += 1
        else:
            off.append(str(gold.get("case_id")))
    return [
        f"gold rows where unallocated_budget_usd == budget - sum(allocations): {equal} of {total}"
        + (f" (differ: {', '.join(off)})" if off else "")
    ]


def _proposed_lines(
    requests: dict[str, Row], gold_rows: Sequence[Row], priced: set[str]
) -> list[str]:
    with_fields: list[str] = []
    without: list[str] = []
    key_union: set[str] = set()
    total = 0
    for gold in gold_rows:
        case_id = gold.get("case_id") or "(no case_id)"
        for comparison in proposed_comparisons(gold):
            total += 1
            key_union.update(comparison)
            present = [name for name in COST_FEASIBILITY_FIELDS if name in comparison]
            extra = [
                name for name in comparison if name not in {"status", "comparison_id", "arms",
                "varied", "held_fixed", "decision_rule", *COST_FEASIBILITY_FIELDS}
            ]
            request = requests.get(case_id)
            deadline_gap = (
                f"as_of {cell(request, 'as_of')} deadline {cell(request, 'decision_deadline')}"
                if request is not None
                else "no request row"
            )
            note = f"{case_id}: fields {present or '-'}; other keys {extra or '-'}; " \
                f"price in question: {'yes' if case_id in priced else 'no'}; {deadline_gap}"
            (with_fields if present else without).append(note)
    lines = [f"proposed comparisons in all gold rows: {total}"]
    lines.append(f"carrying cost or feasibility fields ({len(with_fields)}):")
    lines.extend(f"  {note}" for note in with_fields)
    lines.append(f"carrying none of them ({len(without)}):")
    lines.extend(f"  {note}" for note in without)
    lines.append(f"all keys seen on proposed entries: {sorted(key_union)}")
    fits_deadline = sum(
        "fits_deadline" in item
        for gold in gold_rows
        for item in _json_list(gold.get("comparisons_json"))
    )
    lines.append(f"comparison entries (any status) with a fits_deadline field: {fits_deadline}")
    return lines


def _brief_text_for(dataset: Path, campaign_id: str) -> tuple[str, str] | None:
    folder = dataset / BRIEFS_DIR_NAME
    for name, ids in (read_brief_campaigns(folder) or {}).items():
        if campaign_id in ids:
            return name, (folder / name).read_text(encoding="utf-8", errors="replace")
    return None


def _brief_lines(
    dataset: Path, requests: dict[str, Row], gold_rows: dict[str, Row], cases: Sequence[str]
) -> list[str]:
    lines: list[str] = []
    for case_id in cases:
        request = requests[case_id]
        campaign = cell(request, "campaign_id") or ""
        found = _brief_text_for(dataset, campaign)
        if found is None:
            lines.append(f"{case_id} ({campaign}): no brief names this campaign_id")
            continue
        name, text = found
        allowance = _TESTING_ALLOWANCE.search(text)
        total = _TOTAL_BUDGET.search(text)
        allowance_usd = _dec(re.sub(r"[^\d.]", "", allowance.group(1))) if allowance else None
        comparison = (proposed_comparisons(gold_rows[case_id]) or [{}])[0]
        gold_numbers = {
            "available_for_test_usd": _dec(comparison.get("available_for_test_usd")),
            "estimated_cost_usd": _dec(comparison.get("estimated_cost_usd")),
            "unallocated_budget_usd": _dec(gold_rows[case_id].get("unallocated_budget_usd")),
        }
        lines.append(
            f"{case_id} ({campaign}) brief {name}: Testing allowance "
            f"{allowance.group(1).strip() if allowance else '-'}; Total budget "
            f"{total.group(1).strip() if total else '-'}; request budget "
            f"{cell(request, 'budget_usd')}"
        )
        equal = [k for k, v in gold_numbers.items() if v is not None and v == allowance_usd]
        smaller = all(v is not None and allowance_usd is not None and v < allowance_usd
                      for v in gold_numbers.values() if v is not None)
        lines.append(
            f"  gold numbers {{{', '.join(f'{k}={_money(v)}' for k, v in gold_numbers.items())}}}; "
            f"equal to the allowance: {equal or 'none'}; every gold test number below the "
            f"allowance (so min(allowance, budget - rollout) gives the same answer): "
            f"{'yes' if smaller else 'no'}"
        )
    return lines


def _day_stats(values: Sequence[int]) -> str:
    if not values:
        return "no rows"
    return (
        f"rows {len(values)}, min {min(values)}, median {statistics.median(values):g}, "
        f"max {max(values)}, distribution {dict(sorted(Counter(values).items()))}"
    )


def _days_between(first: str | None, second: str | None) -> int | None:
    start, end = _parse_iso(first), _parse_iso(second)
    return None if start is None or end is None else (end - start).days


def _lag_lines(dataset: Path) -> list[str]:
    """Day counts stored in the sqlite files: delivery to report, report to settlement."""
    queries = (
        (
            "ab_tests: reported_on minus the arm's delivery_date (days)",
            "SELECT t.reported_on, d.delivery_date FROM ab_tests t "
            "JOIN other.delivery_report d ON d.delivery_id = t.delivery_id",
            "ab_tests.sqlite",
            "delivery_report.sqlite",
        ),
        (
            "outcome_reports: settles_on minus reported_on (days, where settles_on is set)",
            "SELECT settles_on, reported_on FROM outcome_reports WHERE settles_on IS NOT NULL",
            "outcome_reports.sqlite",
            None,
        ),
        (
            "secondary_reports: settles_on minus reported_on (days, where settles_on is set)",
            "SELECT settles_on, reported_on FROM secondary_reports WHERE settles_on IS NOT NULL",
            "secondary_reports.sqlite",
            None,
        ),
    )
    lines: list[str] = []
    for label, sql, first_file, second_file in queries:
        try:
            conn = open_readonly(dataset / first_file)
            try:
                if second_file is not None:
                    other = (dataset / second_file).resolve().as_uri()
                    conn.execute("ATTACH DATABASE ? AS other", (f"{other}?mode=ro",))
                rows = conn.execute(sql).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as error:
            lines.append(f"{label}: unavailable ({error})")
            continue
        days = [d for a, b in rows if (d := _days_between(b, a)) is not None]
        lines.append(f"{label}: {_day_stats(days)}")
    try:
        conn = open_readonly(dataset / "secondary_reports.sqlite")
        try:
            cursor = conn.execute("SELECT window_days FROM secondary_reports")
            windows = [int(row[0]) for row in cursor]
        finally:
            conn.close()
        lines.append(f"secondary_reports.window_days: {_day_stats(windows)}")
    except sqlite3.Error as error:
        lines.append(f"secondary_reports.window_days: unavailable ({error})")
    return lines


def _deadline_date(match: re.Match[str], as_of: date) -> date | None:
    month_text = match.group(1) or match.group(3)
    day_text = match.group(2) or match.group(4)
    months = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    index = months.index(month_text[:3].lower()) + 1 if month_text[:3].lower() in months else 0
    if not index:
        return None
    try:
        found = date(as_of.year, index, int(day_text))
    except ValueError:
        return None
    return found if found >= as_of else date(as_of.year + 1, index, int(day_text))


def _deadline_lines(rows: Sequence[Row]) -> list[str]:
    lines: list[str] = []
    for row in rows:
        question = re.sub(r"\s+", " ", row.get("question") or "")
        match = _RESULT_DEADLINE.search(question)
        as_of, decision = _parse_iso(cell(row, "as_of")), _parse_iso(cell(row, "decision_deadline"))
        if match is None or as_of is None or decision is None:
            continue
        target = _deadline_date(match, as_of)
        if target is None:
            continue
        lines.append(
            f"{row.get('case_id')}: as_of {as_of}, decision_deadline {decision}, wording "
            f"'{match.group(0)}' -> {target}; {(target - as_of).days} day(s) after as_of, "
            f"{(target - decision).days} day(s) after decision_deadline"
        )
    return lines


def survey_scored_wording(rows: Sequence[Row]) -> tuple[Counter[str], dict[str, list[str]], int]:
    """Count test-price wording facts among requests that use test wording (profiling only)."""
    counts: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    tested = 0
    for row in rows:
        question = re.sub(r"\s+", " ", row.get("question") or "")
        if not _TEST_WORD_REGEX.search(question):
            continue
        tested += 1
        for name, regex in _FACT_PATTERNS:
            match = regex.search(question)
            if match is None:
                continue
            counts[name] += 1
            snippet = window_snippet(question, match.start(), match.end(), 130)
            examples.setdefault(name, []).append(f"{row.get('case_id')}: \"{snippet}\"")
    return counts, examples, tested


def _survey_lines(rows: Sequence[Row]) -> list[str]:
    counts, examples, tested = survey_scored_wording(rows)
    lines = [f"scored requests with test wording: {tested} of {len(rows)}"]
    lines.extend(f"  {name}: {counts[name]}" for name, _regex in _FACT_PATTERNS)
    both = 0
    price_no_fee = 0
    for row in rows:
        per_arm, fee = extract_price_terms(row.get("question") or "")
        if per_arm is not None:
            both += fee is not None
            price_no_fee += fee is None
    lines.append(
        f"  requests with a per-arm price AND a one-time fee: {both}; price only: {price_no_fee}"
    )
    lines.append(f"example snippets ({Q10_SNIPPET_COUNT}, different cases, as data):")
    used: set[str] = set()
    for name, _regex in _FACT_PATTERNS:
        fresh = [e for e in examples.get(name, []) if e.split(":", 1)[0] not in used]
        if len(used) >= Q10_SNIPPET_COUNT or not fresh:
            continue
        used.add(fresh[0].split(":", 1)[0])
        lines.append(f"  [{name}] {fresh[0]}")
    lines.append(
        "facts to extract from the question text: per-arm media price, one-time/setup fee, "
        "minimum per arm, result deadline as month and day (and the ISO date and the arm count "
        "come from elsewhere). Where only a signed quote, note or inventory is named, the price "
        "is not in the question text; ad_limits.reason (section 4) holds per-arm floors, "
        "setup, volumes and day rules."
    )
    return lines


_LIMIT_FACTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("per-arm media floor or price", _PER_ARM_PRICE),
    ("one-time setup", _FEE_PRICE),
    ("test slot date", re.compile(rf"\btest slot (?:is|opens)\b|\b{_MONTHS}\s+\d")),
    ("per-arm or per-day volume", re.compile(r"\bper arm\b|\bper day\b", re.I)),
    ("delivery or review days", re.compile(r"\b(?:delivery|review) days?\b|\bdays after\b", re.I)),
)
_LIMIT_NUMBER = re.compile(r"\$?\d+(?:\.\d+)?")
_LIMIT_DATE = re.compile(rf"\b{_MONTHS}\s+\d{{1,2}}\b")
LIMIT_SKELETON_COUNT = 4
LIMIT_SKELETON_WIDTH = 260


def _limit_reason_lines(dataset: Path) -> list[str]:
    """ad_limits.reason text that carries test terms: counts, then skeletons as data."""
    try:
        conn = open_readonly(dataset / "ad_limits.sqlite")
        try:
            reasons = [str(row[0]) for row in conn.execute("SELECT reason FROM ad_limits")]
        finally:
            conn.close()
    except sqlite3.Error as error:
        return [f"ad_limits.reason: unavailable ({error})"]
    lines = [f"ad_limits.reason rows: {len(reasons)}"]
    for name, regex in _LIMIT_FACTS:
        lines.append(f"  mentions {name}: {sum(bool(regex.search(r)) for r in reasons)}")
    skeletons: Counter[str] = Counter(
        _LIMIT_NUMBER.sub("N", _LIMIT_DATE.sub("DATE", reason))
        for reason in reasons
        if _PER_ARM_PRICE.search(reason)
    )
    lines.append(
        f"  reasons with a per-arm price: {sum(skeletons.values())}, "
        f"distinct wordings with numbers and dates masked: {len(skeletons)}; top "
        f"{LIMIT_SKELETON_COUNT}:"
    )
    for text, count in skeletons.most_common(LIMIT_SKELETON_COUNT):
        lines.append(f"    x{count}: {text[:LIMIT_SKELETON_WIDTH]}")
    return lines


def _brief_deadline_lines(dataset: Path) -> list[str]:
    folder = dataset / BRIEFS_DIR_NAME
    counter: Counter[str] = Counter()
    if folder.is_dir():
        for path in sorted(folder.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            match = _DECISION_DEADLINE_LINE.search(text)
            counter[match.group(1).strip() if match else "(no Decision deadline line)"] += 1
    return [f"  {count} briefs: {text}" for text, count in counter.most_common()]


def q10_conclusion(gold: dict[str, Row], priced: Sequence[str], all_hold: bool) -> str:
    """One sentence that answers Q10 from the reconstructed numbers."""
    if not all_hold:
        return "NO or only partly: the reconstruction above does not match the gold in every case."
    parts: list[str] = []
    for case_id in priced:
        comparison = (proposed_comparisons(gold[case_id]) or [{}])[0]
        parts.append(
            f"{case_id}: {_money(_dec(comparison.get('available_for_test_usd')))} available "
            f"against a test cost of {_money(_dec(comparison.get('estimated_cost_usd')))}"
        )
    return (
        "YES: in every gold case that gives test prices, available_for_test_usd equals request "
        "budget minus the sum of the rollout allocations (and unallocated_budget_usd, which "
        f"ignores the test cost) and fits_budget follows cost <= available ({'; '.join(parts)})."
    )


def format_q10_section(
    dataset: Path, sample_rows: Sequence[Row], scored_rows: Sequence[Row], gold_rows: Sequence[Row]
) -> tuple[list[str], str]:
    """The Q10 section body and its one-sentence conclusion."""
    requests = {cell(row, "case_id") or "": row for row in sample_rows}
    gold = {cell(row, "case_id") or "": row for row in gold_rows}
    priced = [case for case in priced_requests(sample_rows) if case in gold]
    lines = ["Q10: does request budget minus rollout decide whether a test is affordable?", ""]
    lines.append(f"1. Sample requests that give test prices (found by scanning the questions): "
                 f"{', '.join(priced) or 'none'}")
    all_hold = bool(priced)
    for case_id in priced:
        case_lines, holds = _arith_lines(case_id, requests[case_id], gold[case_id])
        lines.extend(case_lines)
        all_hold = all_hold and holds
    lines.extend(_unallocated_lines(requests, gold_rows))
    lines += ["", "2. Proposed tests in all gold comparisons_json cells:"]
    lines.extend(_proposed_lines(requests, gold_rows, set(priced_requests(sample_rows))))
    lines += ["", "3. Brief Testing allowance versus the gold test numbers:"]
    lines.extend(_brief_lines(dataset, requests, gold, priced))
    lines += ["", "4. Timing:"]
    lines.append("question deadlines of the sample requests with prices:")
    for case_id in priced:
        question = requests[case_id].get("question") or ""
        dated = _DAY_OR_DATE.search(question) is not None
        lines.append(
            f"  {case_id}: as_of {cell(requests[case_id], 'as_of')}, decision_deadline "
            f"{cell(requests[case_id], 'decision_deadline')}; question names a day count or "
            f"date: {'yes' if dated else 'no'}"
        )
    lines.append("scored requests with a month-and-day result deadline in the question:")
    lines.extend(f"  {line}" for line in _deadline_lines(scored_rows) or ["none"])
    lines.append("day counts stored in the data:")
    lines.extend(f"  {line}" for line in _lag_lines(dataset))
    lines.append("ad_limits.reason (signed placement clearance text) as a source of test terms:")
    lines.extend(f"  {line}" for line in _limit_reason_lines(dataset))
    lines.append("brief 'Decision deadline' wording (distinct lines):")
    lines.extend(_brief_deadline_lines(dataset))
    lines += ["", "5. Scored requests, test-price wording (re profiling only):"]
    lines.extend(_survey_lines(scored_rows))
    conclusion = q10_conclusion(gold, priced, all_hold)
    lines += ["", f"6. Conclusion: {conclusion}"]
    return lines, conclusion


def run_q10(root: Path) -> tuple[str, str]:
    """Write the Q10 section of `docs/inspection/q10_caps.txt` (read-only on the Dataset)."""
    dataset = dataset_dir(root)
    sample = load_request_table(dataset / REQUEST_CSV_NAMES[1], "sample")
    scored = load_request_table(dataset / REQUEST_CSV_NAMES[0], "scored")
    gold_path = dataset / GOLD_FILE_NAME
    for name, present in ((sample.name, sample.present), (scored.name, scored.present),
                          (GOLD_FILE_NAME, gold_path.is_file())):
        if not present:
            raise AnswerError(f"cannot answer Q10: {dataset / name} is missing")
    lines, conclusion = format_q10_section(
        dataset, sample.rows, scored.rows, read_csv_rows(gold_path)[1]
    )
    text = write_section(root / Q10_CAPS_FILE, Q10_SECTION, lines)
    return text, conclusion


def _main_q10(base: Path) -> int:
    try:
        text, conclusion = run_q10(base)
    except AnswerError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    sys.stdout.write(f"Q10 conclusion: {conclusion}\n")
    sys.stdout.write(f"Q10 file: {len(text.splitlines())} lines\n")
    sys.stdout.write(f"Wrote {base / Q10_CAPS_FILE}\n")
    return 0


@dataclass(frozen=True)
class CapScope:
    """One `case_scopes` row: the owning case, eligibility and the scope spend cap."""

    scope_id: str
    case_id: str | None
    eligible: int | None
    cap: Decimal | None


@dataclass(frozen=True)
class LimitRow:
    """One `ad_limits` row."""

    limit_id: str
    scope_id: str
    ad_id: str
    max_spend: Decimal | None
    remaining: int | None
    effective_on: str
    reported_on: str
    reason: str


@dataclass(frozen=True)
class CapAlloc:
    """One gold allocation, in the order the gold lists it."""

    case_id: str
    position: int
    ad_id: str
    scope_id: str
    amount: Decimal


@dataclass(frozen=True)
class AllocCheck:
    """One gold allocation next to every cap that applies to it."""

    alloc: CapAlloc
    scope_cap: Decimal | None
    scope_left: Decimal | None
    limit: LimitRow | None
    budget_left: Decimal
    labels: tuple[str, ...]
    predicted: Decimal


@dataclass
class CapsData:
    scopes: dict[str, CapScope]
    limits: list[LimitRow]
    sample: dict[str, Row]
    scored: dict[str, Row]
    gold_allocs: dict[str, list[CapAlloc]]
    gold_unallocated: dict[str, Decimal]
    gold_metrics: dict[tuple[str, str, str], GoldEntry]


# (name, date fields that must be on/before as_of, fields that order rows, latest wins).
CAPS_DATE_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("reported_on only, latest reported", ("reported_on",), ("reported_on", "effective_on")),
    ("effective_on only, latest effective", ("effective_on",), ("effective_on", "reported_on")),
    (
        "both on/before as_of, latest effective",
        ("reported_on", "effective_on"),
        ("effective_on", "reported_on"),
    ),
    (
        "both on/before as_of, latest reported",
        ("reported_on", "effective_on"),
        ("reported_on", "effective_on"),
    ),
    ("no date filter, latest reported", (), ("reported_on", "effective_on")),
)
CAPS_DEFAULT_RULE = 2
CAPS_REASON_CATEGORIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("closed route", re.compile(r"names the other market|no remaining eligible|excluded", re.I)),
    ("indivisible block booking / finance terms", re.compile(r"indivisible|finance", re.I)),
    (
        "test price or timing rule",
        re.compile(r"media floor|media is \$|result date|test slot|talent clearance", re.I),
    ),
    (
        "creative rule",
        re.compile(r"cleared render|only cleared|artwork|caption", re.I),
    ),
    (
        "superseded or provisional",
        re.compile(r"^(earlier|provisional)|before the placement review|before review", re.I),
    ),
    (
        "future window (not yet current)",
        re.compile(r"^next|^revised|after the next", re.I),
    ),
    (
        "stock or fulfillment capacity",
        re.compile(
            r"stock|units|worker slots|response capacity|multipacks|case models|"
            r"backup capacity|inventory|capacity",
            re.I,
        ),
    ),
    (
        "spend cap",
        re.compile(
            r"cleared up to|can support \$|supports only \$|clearance|approval|ceiling|"
            r"signed",
            re.I,
        ),
    ),
)
CAPS_OTHER_CATEGORY = "other (creative or version-history wording)"
CAPS_REASON_EXAMPLES = 8
CAPS_PATTERN_LIMIT = 15
CAPS_REASON_EXAMPLE_WIDTH = 110


def _caps_decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def load_cap_scopes(path: Path) -> dict[str, CapScope]:
    """Every `case_scopes` row keyed by `scope_id` (read-only)."""
    conn = open_readonly(path)
    try:
        cursor = conn.execute("SELECT scope_id, case_id, eligible, max_spend_usd FROM case_scopes")
        return {
            str(row[0]): CapScope(
                str(row[0]),
                None if row[1] is None else str(row[1]),
                None if row[2] is None else int(row[2]),
                _caps_decimal(row[3]),
            )
            for row in cursor
        }
    finally:
        conn.close()


def load_ad_limits(path: Path) -> list[LimitRow]:
    """Every `ad_limits` row in `limit_id` order (read-only)."""
    conn = open_readonly(path)
    try:
        cursor = conn.execute(
            "SELECT limit_id, scope_id, ad_id, max_spend_usd, remaining_capacity, "
            "effective_on, reported_on, reason FROM ad_limits ORDER BY limit_id"
        )
        return [
            LimitRow(
                str(row[0]),
                str(row[1]),
                str(row[2]),
                _caps_decimal(row[3]),
                None if row[4] is None else int(row[4]),
                str(row[5]),
                str(row[6]),
                str(row[7]),
            )
            for row in cursor
        ]
    finally:
        conn.close()


def parse_gold_allocations(
    rows: Sequence[Row],
) -> tuple[dict[str, list[CapAlloc]], dict[str, Decimal]]:
    """Gold allocations per case in listed order, and each case's `unallocated_budget_usd`."""
    allocs: dict[str, list[CapAlloc]] = {}
    unallocated: dict[str, Decimal] = {}
    for row in rows:
        case_id = cell(row, "case_id") or ""
        parsed = json.loads(cell(row, "allocations_json") or "[]", parse_float=Decimal)
        items: list[CapAlloc] = []
        for position, item in enumerate(parsed):
            scope = item.get("scope") or {}
            amount = _dec(item.get("allocation_usd")) or Decimal(0)
            items.append(
                CapAlloc(
                    case_id, position, str(item.get("ad_variant_id")),
                    str(scope.get("scope_id")), amount,
                )
            )
        allocs[case_id] = items
        unallocated[case_id] = _dec(cell(row, "unallocated_budget_usd")) or Decimal(0)
    return allocs, unallocated


def load_caps_data(dataset: Path) -> CapsData:
    sample = load_request_table(dataset / REQUEST_CSV_NAMES[1], "sample")
    scored = load_request_table(dataset / REQUEST_CSV_NAMES[0], "scored")
    gold_path = dataset / GOLD_FILE_NAME
    for name, present in (
        (sample.name, sample.present),
        (scored.name, scored.present),
        (GOLD_FILE_NAME, gold_path.is_file()),
    ):
        if not present:
            raise AnswerError(f"cannot answer --caps: {dataset / name} is missing")
    gold_rows = read_csv_rows(gold_path)[1]
    allocs, unallocated = parse_gold_allocations(gold_rows)
    metrics = {(e.case_id, e.ad_id, e.scope_id): e for e in parse_gold_entries(gold_rows)}
    return CapsData(
        load_cap_scopes(dataset / "case_scopes.sqlite"),
        load_ad_limits(dataset / "ad_limits.sqlite"),
        {cell(r, "case_id") or "": r for r in sample.rows},
        {cell(r, "case_id") or "": r for r in scored.rows},
        allocs,
        unallocated,
        metrics,
    )


def select_limit(
    rows: Sequence[LimitRow], as_of: str, rule: int = CAPS_DEFAULT_RULE
) -> LimitRow | None:
    """The limit row that wins for one (scope, ad) pair under date rule number `rule`."""
    _name, filters, order = CAPS_DATE_RULES[rule]
    visible = [r for r in rows if all(str(getattr(r, f)) <= as_of for f in filters)]
    if not visible:
        return None
    return max(visible, key=lambda r: (*(str(getattr(r, f)) for f in order), r.limit_id))


def binding_labels(
    amount: Decimal,
    scope_cap: Decimal | None,
    scope_left: Decimal | None,
    limit_max: Decimal | None,
    budget_left: Decimal,
) -> tuple[str, ...]:
    """Which caps an allocation equals exactly. `below every cap` means a judgment amount."""
    labels: list[str] = []
    if scope_cap is not None and amount == scope_cap:
        labels.append("scope cap")
    elif scope_left is not None and amount == scope_left:
        labels.append("scope cap left after earlier ads")
    if limit_max is not None and amount == limit_max:
        labels.append("ad limit")
    if amount == budget_left:
        labels.append("budget remainder")
    return tuple(labels) or ("below every cap",)


def predict_allocation(
    scope_left: Decimal | None, limit_max: Decimal | None, budget_left: Decimal
) -> Decimal:
    """Greedy rule: the smallest of the scope room, the ad limit and the budget left (never < 0)."""
    values = [v for v in (scope_left, limit_max, budget_left) if v is not None]
    return max(min(values), Decimal(0))


def check_case(
    allocs: Sequence[CapAlloc],
    scopes: dict[str, CapScope],
    limits: dict[tuple[str, str], list[LimitRow]],
    as_of: str,
    budget: Decimal,
    rule: int = CAPS_DEFAULT_RULE,
) -> list[AllocCheck]:
    """Compare every allocation, in listed order, with the caps that apply to it."""
    used: dict[str, Decimal] = {}
    spent = Decimal(0)
    checks: list[AllocCheck] = []
    for alloc in allocs:
        scope = scopes.get(alloc.scope_id)
        cap = scope.cap if scope is not None else None
        left = None if cap is None else cap - used.get(alloc.scope_id, Decimal(0))
        limit = select_limit(limits.get((alloc.scope_id, alloc.ad_id), []), as_of, rule)
        limit_max = limit.max_spend if limit is not None else None
        budget_left = budget - spent
        checks.append(
            AllocCheck(
                alloc, cap, left, limit, budget_left,
                binding_labels(alloc.amount, cap, left, limit_max, budget_left),
                predict_allocation(left, limit_max, budget_left),
            )
        )
        used[alloc.scope_id] = used.get(alloc.scope_id, Decimal(0)) + alloc.amount
        spent += alloc.amount
    return checks


def reason_pattern(text: str) -> str:
    """A reason with dollar amounts and numbers replaced by `$N` and `N`."""
    return re.sub(r"\d+", "N", re.sub(r"\$\d+(?:\.\d+)?", "$N", text))


def classify_reason(text: str) -> str:
    for name, pattern in CAPS_REASON_CATEGORIES:
        if pattern.search(text):
            return name
    return CAPS_OTHER_CATEGORY


def _group_limits(limits: Iterable[LimitRow]) -> dict[tuple[str, str], list[LimitRow]]:
    grouped: dict[tuple[str, str], list[LimitRow]] = {}
    for row in limits:
        grouped.setdefault((row.scope_id, row.ad_id), []).append(row)
    return grouped


def _usd(value: Decimal | None) -> str:
    return "-" if value is None else format(value.normalize(), "f")


def _caps_inputs(data: CapsData) -> list[tuple[str, str, Decimal]]:
    """(case_id, as_of, budget) of every gold case, in gold order."""
    result: list[tuple[str, str, Decimal]] = []
    for case_id in data.gold_allocs:
        request = data.sample.get(case_id, {})
        result.append(
            (case_id, cell(request, "as_of") or "", _dec(cell(request, "budget_usd")) or Decimal(0))
        )
    return result


def _caps_allocation_lines(
    data: CapsData, grouped: dict[tuple[str, str], list[LimitRow]]
) -> tuple[list[str], list[AllocCheck]]:
    lines = [
        "case | as_of | pos | ad | scope | gold | scope_cap | scope_left | ad_limit | "
        "limit_rc | budget_left | greedy | binding",
    ]
    all_checks: list[AllocCheck] = []
    for case_id, as_of, budget in _caps_inputs(data):
        for check in check_case(data.gold_allocs[case_id], data.scopes, grouped, as_of, budget):
            a = check.alloc
            lim = check.limit
            lines.append(
                f"{case_id} | {as_of} | {a.position} | {a.ad_id} | {a.scope_id} | "
                f"{_usd(a.amount)} | {_usd(check.scope_cap)} | {_usd(check.scope_left)} | "
                f"{_usd(lim.max_spend) if lim else '-'} | "
                f"{lim.remaining if lim and lim.remaining is not None else '-'} | "
                f"{_usd(check.budget_left)} | {_usd(check.predicted)} | "
                f"{', '.join(check.labels)}"
            )
            all_checks.append(check)
    return lines, all_checks


def _caps_binding_lines(data: CapsData, checks: Sequence[AllocCheck]) -> list[str]:
    labels: Counter[str] = Counter()
    for check in checks:
        labels.update(check.labels)
    total = len(checks)
    matches = [c for c in checks if c.predicted == c.alloc.amount]
    lines = [f"gold allocations: {total} in {len(data.gold_allocs)} cases"]
    for name in ("scope cap", "scope cap left after earlier ads", "ad limit",
                 "budget remainder", "below every cap"):
        lines.append(f"  equal to {name}: {labels.get(name, 0)}")
    lines.append(
        f"greedy rule min(scope cap left, ad limit, budget left) in listed order reproduces "
        f"{len(matches)} of {total} allocations"
    )
    for check in checks:
        if check.predicted != check.alloc.amount:
            lines.append(
                f"  NOT reproduced: {check.alloc.case_id} {check.alloc.ad_id} "
                f"{check.alloc.scope_id} gold={_usd(check.alloc.amount)} "
                f"greedy={_usd(check.predicted)}"
            )
    unalloc_ok = sum(
        1 for case_id, _a, budget in _caps_inputs(data)
        if budget - sum((x.amount for x in data.gold_allocs[case_id]), Decimal(0))
        == data.gold_unallocated[case_id]
    )
    lines.append(f"cases where unallocated_budget_usd = budget - sum(allocations): "
                 f"{unalloc_ok} of {len(data.gold_allocs)}")
    return lines


def _caps_combination_lines(
    data: CapsData, checks: Sequence[AllocCheck], grouped: dict[tuple[str, str], list[LimitRow]]
) -> list[str]:
    totals: dict[tuple[str, str], Decimal] = {}
    ads_in: dict[tuple[str, str], list[CapAlloc]] = {}
    for check in checks:
        key = (check.alloc.case_id, check.alloc.scope_id)
        totals[key] = totals.get(key, Decimal(0)) + check.alloc.amount
        ads_in.setdefault(key, []).append(check.alloc)
    over_scope = [
        (k, t) for k, t in totals.items()
        if (s := data.scopes.get(k[1])) is not None and s.cap is not None and t > s.cap
    ]
    at_scope_cap = [
        (k, t) for k, t in totals.items()
        if (s := data.scopes.get(k[1])) is not None and s.cap is not None and t == s.cap
    ]
    shared = [k for k, v in ads_in.items() if len(v) > 1]
    over_limit = [
        c for c in checks
        if c.limit is not None and c.limit.max_spend is not None
        and c.alloc.amount > c.limit.max_spend
    ]
    lines = [
        f"gold (case, scope) totals above the scope cap: {len(over_scope)} of {len(totals)}",
        f"gold (case, scope) totals exactly at the scope cap: {len(at_scope_cap)}",
        f"scopes funded with 2 or more ads (per-scope total in play): {len(shared)}",
    ]
    for key in shared:
        scope = data.scopes.get(key[1])
        cap = scope.cap if scope else None
        parts = ", ".join(f"{a.ad_id}={_usd(a.amount)}" for a in ads_in[key])
        lines.append(
            f"  {key[0]} {key[1]}: {parts}; total {_usd(totals[key])}; cap {_usd(cap)}"
        )
    lines.append(f"gold allocations above an applicable ad_limits max_spend_usd: {len(over_limit)}")
    # Per ad across scopes: the same ad funded in more than one scope of a case.
    by_ad: dict[tuple[str, str], list[CapAlloc]] = {}
    for check in checks:
        by_ad.setdefault((check.alloc.case_id, check.alloc.ad_id), []).append(check.alloc)
    multi = {k: v for k, v in by_ad.items() if len(v) > 1}
    exceeds = 0
    for items in multi.values():
        biggest = max(
            (s.cap for a in items if (s := data.scopes.get(a.scope_id)) and s.cap is not None),
            default=Decimal(0),
        )
        if sum((a.amount for a in items), Decimal(0)) > biggest:
            exceeds += 1
    lines.append(
        f"ads funded in 2 or more scopes of one case: {len(multi)}; their total exceeds "
        f"the largest of their scope caps in {exceeds} (so no per-ad cap across scopes)"
    )
    leaked = 0
    limited_ads = 0
    for check in checks:
        lim = check.limit
        if lim is None or lim.max_spend is None:
            continue
        others = [
            a for a in by_ad[(check.alloc.case_id, check.alloc.ad_id)]
            if a.scope_id != check.alloc.scope_id
        ]
        if others:
            limited_ads += 1
            total = check.alloc.amount + sum((a.amount for a in others), Decimal(0))
            if total > lim.max_spend:
                leaked += 1
    lines.append(
        f"gold allocations with an ad limit whose ad is also funded in another scope: "
        f"{limited_ads}; the ad total there exceeds the limit in {leaked} "
        f"(limit applies to its own (scope, ad) pair only when this equals the first count)"
    )
    del grouped
    return lines


def _caps_scope_lines(data: CapsData, checks: Sequence[AllocCheck]) -> list[str]:
    funded = {(c.alloc.case_id, c.alloc.scope_id) for c in checks if c.alloc.amount > 0}
    gold_scopes = {c.alloc.scope_id for c in checks}
    own: dict[str, list[CapScope]] = {}
    for scope in data.scopes.values():
        if scope.case_id in data.gold_allocs:
            own.setdefault(scope.case_id or "", []).append(scope)
    all_own = [s for items in own.values() for s in items]
    elig0 = [s for s in all_own if s.eligible == 0]
    elig1 = [s for s in all_own if s.eligible == 1]
    zero = [s for s in elig1 if s.cap == 0]
    null = [s for s in elig1 if s.cap is None]
    def count(items: Sequence[CapScope]) -> int:
        return sum(1 for s in items if (s.case_id, s.scope_id) in funded)

    missing = sorted(sid for sid in gold_scopes if sid not in data.scopes)
    wrong_case = sorted(
        sid for sid in gold_scopes
        if sid in data.scopes and data.scopes[sid].case_id
        not in {c.alloc.case_id for c in checks if c.alloc.scope_id == sid}
    )
    no_cap = sorted(
        sid for sid in gold_scopes
        if sid in data.scopes and data.scopes[sid].cap is None
    )
    lines = [
        f"scopes owned by the {len(data.gold_allocs)} gold cases: {len(all_own)} "
        f"(eligible=1: {len(elig1)}, eligible=0: {len(elig0)})",
        f"eligible=0 scopes funded by the gold: {count(elig0)}",
        f"eligible=1 scopes with scope cap 0: {len(zero)}; funded: {count(zero)}",
        f"eligible=1 scopes with NULL scope cap: {len(null)}; funded: {count(null)}",
        f"eligible=0 scopes with a non-NULL cap: {sum(1 for s in elig0 if s.cap is not None)}",
        f"gold scopes with no case_scopes row: {len(missing)}",
        f"gold scopes whose case_scopes.case_id is a different case: {len(wrong_case)}",
        f"gold scopes with a NULL scope cap: {len(no_cap)}",
    ]
    zero_pairs = funded_zero = 0
    for (scope_id, ad_id), rows in _group_limits(data.limits).items():
        owner = data.scopes.get(scope_id)
        if owner is None or owner.case_id not in data.gold_allocs:
            continue
        as_of = cell(data.sample.get(owner.case_id, {}), "as_of") or ""
        chosen = select_limit(rows, as_of)
        if chosen is not None and chosen.max_spend == 0:
            zero_pairs += 1
            funded_zero += any(
                a.scope_id == scope_id and a.ad_id == ad_id and a.amount > 0
                for a in data.gold_allocs[owner.case_id]
            )
    lines.append(
        f"(scope, ad) pairs of gold cases whose applicable ad limit is 0: {zero_pairs}; "
        f"funded by the gold: {funded_zero}"
    )
    empty = [c for c, a in data.gold_allocs.items() if not a]
    for case_id in empty:
        elig = [s for s in own.get(case_id, []) if s.eligible == 1]
        lines.append(
            f"case with no allocation: {case_id}: budget "
            f"{_usd(_dec(cell(data.sample[case_id], 'budget_usd')))}; eligible scopes "
            f"{len(elig)} with caps {sorted(_usd(s.cap) for s in elig)}"
        )
    return lines


def _caps_hypothesis_verdict(result: Decimal | None, gold: Decimal) -> str:
    if result is None:
        return "cannot test"
    if result == gold:
        return "equals gold"
    return "above gold: would not bind" if result > gold else "below gold: contradicts gold"


def _caps_remaining_lines(data: CapsData, checks: Sequence[AllocCheck]) -> list[str]:
    limits = data.limits
    both = [r for r in limits if r.max_spend is not None and r.remaining is not None]
    only_rc = [r for r in limits if r.max_spend is None]
    only_max = [r for r in limits if r.remaining is None]
    lines = [
        f"ad_limits rows: {len(limits)}; with max_spend_usd only: {len(only_max)}; "
        f"with remaining_capacity only: {len(only_rc)}; with both: {len(both)}",
        f"rows with both where max_spend_usd = 0 and remaining_capacity = 0: "
        f"{sum(1 for r in both if r.max_spend == 0 and r.remaining == 0)}",
        f"rows with both where remaining_capacity > 0: "
        f"{sum(1 for r in both if (r.remaining or 0) > 0)}",
    ]
    hypotheses = 0
    for check in checks:
        lim = check.limit
        if lim is None or lim.remaining is None:
            continue
        request = data.sample.get(check.alloc.case_id, {})
        alloc = check.alloc
        metric = data.gold_metrics.get((alloc.case_id, alloc.ad_id, alloc.scope_id))
        is_cost = metric is not None and metric.primary_name == "cost_per_outcome"
        cost = metric.primary_value if metric is not None and is_cost else None
        value = _dec(cell(request, "outcome_value_usd"))
        incentive = _dec(cell(request, "incentive_cost_usd"))
        tries: list[tuple[str, Decimal | None]] = [
            ("remaining x gold cost_per_outcome of the ad and scope",
             None if cost is None else lim.remaining * cost),
            ("remaining x request outcome_value_usd",
             None if value is None else lim.remaining * value),
            ("remaining x (outcome_value - incentive_cost)",
             None if value is None or incentive is None else lim.remaining * (value - incentive)),
            ("remaining as dollars", Decimal(lim.remaining)),
        ]
        hypotheses += 1
        lines.append(
            f"{check.alloc.case_id} {check.alloc.ad_id} {check.alloc.scope_id}: "
            f"remaining_capacity={lim.remaining}, max_spend_usd={_usd(lim.max_spend)}, "
            f"gold allocation={_usd(check.alloc.amount)}, "
            f"gold cost_per_outcome={_usd(cost)}"
        )
        for name, result in tries:
            same = _caps_hypothesis_verdict(result, check.alloc.amount)
            shown = "n/a" if result is None else format(result.quantize(Decimal("0.01")), "f")
            lines.append(f"    {name} = {shown} ({same})")
    if not hypotheses:
        lines.append("no gold allocation has a limit row with remaining_capacity")
    return lines


def _caps_date_lines(data: CapsData, grouped: dict[tuple[str, str], list[LimitRow]]) -> list[str]:
    lines = []
    related = [
        (cid, as_of, budget) for cid, as_of, budget in _caps_inputs(data)
    ]
    lines.append("A. Limit rows for the gold's own (scope, ad) pairs and cases (gold evidence)")
    own_rows = [
        (r, data.scopes[r.scope_id].case_id) for r in data.limits
        if r.scope_id in data.scopes and data.scopes[r.scope_id].case_id in data.gold_allocs
    ]
    as_of_by_case = {cid: as_of for cid, as_of, _b in related}
    same = 0
    for row, case_id in own_rows:
        as_of = as_of_by_case[str(case_id)]
        both_eq = row.effective_on == row.reported_on == as_of
        same += both_eq
        lines.append(
            f"  {row.limit_id} {case_id} {row.scope_id} {row.ad_id} as_of={as_of} "
            f"reported_on={row.reported_on} effective_on={row.effective_on}"
        )
    lines.append(
        f"  rows for gold cases: {len(own_rows)}; effective_on = reported_on = as_of in {same}"
    )
    lines.append("  (a row dated exactly as_of is used by the gold, so `<= as_of` is inclusive)")
    for index, (name, _f, _o) in enumerate(CAPS_DATE_RULES):
        matched = total = 0
        for case_id, as_of, budget in related:
            for check in check_case(
                data.gold_allocs[case_id], data.scopes, grouped, as_of, budget, index
            ):
                total += 1
                matched += check.predicted == check.alloc.amount
        lines.append(f"  rule '{name}': greedy reproduces {matched} of {total} gold allocations")
    lines.append("  the gold cannot tell the rules apart when every row has all three dates equal")
    lines.append("")
    lines.append("B. Inferred from rows of the other cases (NO gold evidence, design input only)")
    case_as_of = {cid: cell(r, "as_of") or "" for cid, r in data.scored.items()}
    case_as_of.update({cid: cell(r, "as_of") or "" for cid, r in data.sample.items()})
    groups: dict[tuple[str, str], list[LimitRow]] = {}
    unknown = 0
    for row in data.limits:
        scope = data.scopes.get(row.scope_id)
        if scope is None or scope.case_id is None or scope.case_id in data.gold_allocs:
            continue
        if scope.case_id not in case_as_of:
            unknown += 1
            continue
        groups.setdefault((scope.case_id, row.scope_id + "|" + row.ad_id), []).append(row)
    multi = [(k, v) for k, v in groups.items() if len(v) > 1]
    pick = [0] * len(CAPS_DATE_RULES)
    differ_r_e = differ_both = differ_orders = none_visible = future = unreported = 0
    for (case_id, _pair), rows in groups.items():
        as_of = case_as_of[case_id]
        picks = [select_limit(rows, as_of, i) for i in range(len(CAPS_DATE_RULES))]
        for i, p in enumerate(picks):
            pick[i] += p is not None
        differ_r_e += picks[0] != picks[1]
        differ_both += picks[0] != picks[2]
        differ_orders += picks[2] != picks[3]
        none_visible += picks[2] is None
        for row in rows:
            future += row.effective_on > as_of >= row.reported_on
            unreported += row.reported_on > as_of
    lines += [
        f"  rows in scopes of other cases with a known as_of: "
        f"{sum(len(v) for v in groups.values())} (no as_of known: {unknown})",
        f"  (scope, ad) groups: {len(groups)}; groups with 2 or more rows: {len(multi)}",
        f"  rows with reported_on <= as_of < effective_on (published, not yet in force): {future}",
        f"  rows with reported_on > as_of (not yet published): {unreported}",
        f"  groups where 'reported only' and 'effective only' pick different rows: {differ_r_e}",
        f"  groups where 'reported only' and 'both, latest effective' differ: {differ_both}",
        f"  groups where 'both, latest effective' and 'both, latest reported' differ: "
        f"{differ_orders}",
        f"  groups with no visible row under 'both on/before as_of': {none_visible}",
    ]
    return lines


def _caps_reason_lines(data: CapsData) -> list[str]:
    reasons = [r.reason for r in data.limits]
    by_pattern = Counter(reason_pattern(text) for text in reasons)
    by_category: Counter[str] = Counter(classify_reason(text) for text in reasons)
    lines = [
        f"ad_limits rows: {len(reasons)}; distinct reason texts: {len(set(reasons))}; "
        f"distinct patterns (numbers replaced): {len(by_pattern)}",
        "categories (judged from wording, not from the data):",
    ]
    for name, n in by_category.most_common():
        in_cat = [r for r in data.limits if classify_reason(r.reason) == name]
        zero = sum(1 for r in in_cat if r.max_spend == 0)
        lines.append(f"  {n:4d}  {name}  (max_spend_usd = 0 in {zero}, > 0 in {n - zero})")
    lines.append(f"examples ({CAPS_REASON_EXAMPLES} shortened, as data):")
    seen: set[str] = set()
    for name, _n in by_category.most_common():
        for text in reasons:
            if classify_reason(text) == name and name not in seen:
                seen.add(name)
                short = text if len(text) <= CAPS_REASON_EXAMPLE_WIDTH else (
                    text[: CAPS_REASON_EXAMPLE_WIDTH - 3] + "...")
                lines.append(f"  [{name}] {short}")
        if len(seen) >= CAPS_REASON_EXAMPLES:
            break
    lines.append(f"patterns (count, text with numbers replaced; top {CAPS_PATTERN_LIMIT}):")
    for pattern, n in by_pattern.most_common(CAPS_PATTERN_LIMIT):
        short = pattern if len(pattern) <= CAPS_REASON_EXAMPLE_WIDTH else (
            pattern[: CAPS_REASON_EXAMPLE_WIDTH - 3] + "...")
        lines.append(f"  {n:4d}  {short}")
    return lines


def caps_conclusion(
    data: CapsData, checks: Sequence[AllocCheck], scope_totals_over: int, limits_over: int
) -> str:
    """One sentence on how caps combine, built from the numbers above."""
    matched = sum(1 for c in checks if c.predicted == c.alloc.amount)
    cases = len(data.gold_allocs)
    if matched == len(checks) and scope_totals_over == 0 and limits_over == 0:
        return (
            f"All {len(checks)} gold allocations in {cases} cases are explained by one rule: "
            "each allocation is the smallest of (a) the scope cap minus what earlier ads in the "
            "same scope already took (a per-scope total), (b) the ad_limits max_spend_usd of "
            "that (scope, ad) pair, and (c) the budget left; there is no per-ad cap across scopes."
        )
    return (
        f"NOT fully explained: the greedy rule matches {matched} of {len(checks)} allocations; "
        f"scope totals above the cap: {scope_totals_over}; allocations above an ad limit: "
        f"{limits_over}."
    )


def format_caps_section(data: CapsData) -> tuple[list[str], str]:
    grouped = _group_limits(data.limits)
    table, checks = _caps_allocation_lines(data, grouped)
    totals: dict[tuple[str, str], Decimal] = {}
    for c in checks:
        key = (c.alloc.case_id, c.alloc.scope_id)
        totals[key] = totals.get(key, Decimal(0)) + c.alloc.amount
    over_scope = sum(
        1 for (_c, sid), t in totals.items()
        if (s := data.scopes.get(sid)) is not None and s.cap is not None and t > s.cap
    )
    over_limit = sum(
        1 for c in checks
        if c.limit is not None and c.limit.max_spend is not None
        and c.alloc.amount > c.limit.max_spend
    )
    lines = ["CAPS: how scope caps and ad caps combine (checked against the gold allocations)", ""]
    lines += ["1. Allocation table (date rule: both dates on/before as_of, latest effective):"]
    lines += [f"   {line}" for line in table]
    lines += ["", "2. Binding constraint"]
    lines += [f"   {line}" for line in _caps_binding_lines(data, checks)]
    lines += ["", "3. How the caps combine"]
    lines += [f"   {line}" for line in _caps_combination_lines(data, checks, grouped)]
    lines += ["", "4. Zero caps, NULL caps, eligibility"]
    lines += [f"   {line}" for line in _caps_scope_lines(data, checks)]
    lines += ["", "5. remaining_capacity"]
    lines += [f"   {line}" for line in _caps_remaining_lines(data, checks)]
    lines += ["", "6. ad_limits dates and snapshots"]
    lines += [f"   {line}" if line else "" for line in _caps_date_lines(data, grouped)]
    lines += ["", "7. ad_limits.reason texts"]
    lines += [f"   {line}" for line in _caps_reason_lines(data)]
    conclusion = caps_conclusion(data, checks, over_scope, over_limit)
    lines += ["", f"8. Conclusion: {conclusion}"]
    return lines, conclusion


def run_caps(root: Path) -> tuple[str, str]:
    """Write the CAPS section of `docs/inspection/q10_caps.txt` (read-only on the Dataset)."""
    data = load_caps_data(dataset_dir(root))
    lines, conclusion = format_caps_section(data)
    text = write_section(root / Q10_CAPS_FILE, CAPS_SECTION, lines)
    return text, conclusion


def _main_caps(base: Path) -> int:
    try:
        text, conclusion = run_caps(base)
    except AnswerError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    sys.stdout.write(f"CAPS conclusion: {conclusion}\n")
    sys.stdout.write(f"Q10/CAPS file: {len(text.splitlines())} lines\n")
    sys.stdout.write(f"Wrote {base / Q10_CAPS_FILE}\n")
    return 0


# ---------------------------------------------------------------------------
# --misc-facts: language fields, snapshot versioning, peer and archive markers
# ---------------------------------------------------------------------------

MISC_FACTS_FILE = Path("docs") / "inspection" / "misc_facts.txt"
MISC_EXAMPLE_LIMIT = 5
LANGUAGE_COLUMN_PATTERN = re.compile(r"lang|locale|transl|i18n|dialect", re.IGNORECASE)
LANGUAGE_WORD_PATTERN = re.compile(
    r"\b(?:languages?|translat\w*|bilingual|multilingual|locali[sz]\w*|locale|english|spanish|"
    r"hindi|marathi|telugu|tamil|japanese|korean|vietnamese|welsh|german|french|portuguese|"
    r"dutch|swedish|arabic|chinese)\b",
    re.IGNORECASE,
)
# PROFILING ONLY (not rule logic): tiny stop-word lists to guess the language of ad copy.
COPY_STOP_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset("the and for with your you our are this that from get new now".split()),
    "es": frozenset("el los las del para con tu tus su una por que más y".split()),
    "fr": frozenset("le les des pour avec votre vous une et du au aux est dans".split()),
    "de": frozenset("der die das und mit für ihr ihre ein eine nicht den dem zu im".split()),
    "pt": frozenset("os as para com seu sua uma e não do da em você".split()),
    "nl": frozenset("het een voor met uw je van is op te".split()),
    "sv": frozenset("och för med din dina ett är på av att det".split()),
    "vi": frozenset("và của cho các với bạn một những trong".split()),
}
# Which audience language codes a non-Latin script can stand for (profiling only).
SCRIPT_LANGUAGES: dict[str, frozenset[str]] = {
    "DEVANAGARI": frozenset({"hi", "mr"}),
    "TAMIL": frozenset({"ta"}),
    "TELUGU": frozenset({"te"}),
    "HIRAGANA": frozenset({"ja"}),
    "KATAKANA": frozenset({"ja"}),
    "CJK": frozenset({"ja", "zh"}),
    "HANGUL": frozenset({"ko"}),
    "ARABIC": frozenset({"ar", "ur"}),
    "CYRILLIC": frozenset({"ru", "uk"}),
    "THAI": frozenset({"th"}),
}


class Version(NamedTuple):
    """One published version (row) of a snapshot, in `reported_on` order."""

    reported_on: str
    values: tuple[int | float | None, ...]
    settles_on: str | None


VersionGroups = dict[tuple[str, ...], list[Version]]


def open_dataset_views(dataset: Path) -> sqlite3.Connection:
    """One in-memory connection with every dataset table visible by its plain name.

    Each sqlite file is attached read-only; a temp view per table gives the plain name, so SQL
    can join across files. The connection is also set to `query_only`.
    """
    conn = sqlite3.connect("file::memory:", uri=True)
    for number, path in enumerate(find_sqlite_files(dataset)):
        schema = f"dataset_{number}"
        conn.execute(f"ATTACH DATABASE ? AS {schema}", (f"{path.resolve().as_uri()}?mode=ro",))
        tables = conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table'")
        for (table,) in tables.fetchall():
            name = quote_identifier(str(table))
            conn.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM {schema}.{name}")
    conn.execute("PRAGMA query_only = ON")
    return conn


def load_version_groups(
    conn: sqlite3.Connection,
    table: str,
    key_columns: Sequence[str],
    value_columns: Sequence[str],
    settles_column: str | None = None,
) -> VersionGroups:
    """Group the rows of `table` by key; each group lists its versions by `reported_on`."""
    columns = [*key_columns, "reported_on", *value_columns]
    if settles_column:
        columns.append(settles_column)
    keys = ", ".join(quote_identifier(name) for name in key_columns)
    sql = (
        f"SELECT {', '.join(quote_identifier(name) for name in columns)} "
        f"FROM {quote_identifier(table)} ORDER BY {keys}, reported_on"
    )
    key_count = len(key_columns)
    value_end = key_count + 1 + len(value_columns)
    groups: VersionGroups = {}
    for row in conn.execute(sql):
        key = tuple(str(item) for item in row[:key_count])
        settles = row[value_end] if settles_column else None
        version = Version(
            str(row[key_count]),
            tuple(row[key_count + 1 : value_end]),
            None if settles is None else str(settles),
        )
        groups.setdefault(key, []).append(version)
    return groups


def is_pending(version: Version) -> bool:
    """A version is pending when its first value (the count or numerator) is NULL."""
    return bool(version.values) and version.values[0] is None


def version_pattern(versions: Sequence[Version]) -> str:
    """`P` for a pending version and `S` for a settled one, in `reported_on` order."""
    return "".join("P" if is_pending(version) else "S" for version in versions)


def settled_changes(versions: Sequence[Version]) -> list[float]:
    """For each consecutive pair of settled versions whose values differ: the largest change."""
    settled = [version for version in versions if not is_pending(version)]
    changes: list[float] = []
    for old, new in zip(settled, settled[1:], strict=False):
        if old.values == new.values:
            continue
        diffs = [
            abs(float(after) - float(before))
            for before, after in zip(old.values, new.values, strict=True)
            if before is not None and after is not None and before != after
        ]
        changes.append(max(diffs) if diffs else 0.0)
    return changes


def select_as_of(versions: Sequence[Version], as_of: str) -> Version | None:
    """The latest version with `reported_on <= as_of`, or None if none is published yet."""
    chosen: Version | None = None
    for version in versions:
        if version.reported_on <= as_of:
            chosen = version
    return chosen


@dataclass
class AsOfStats:
    """What the as_of selection rule finds over a set of requests."""

    requests: int = 0
    requests_with_pending: int = 0
    groups_seen: int = 0  # (delivery, event or metric) groups of the request's deliveries
    settled: int = 0
    pending: int = 0
    not_yet_reported: int = 0  # every version of the group is after as_of
    pending_then_settled_later: int = 0  # pending at as_of, a later version exists
    settled_then_restated_later: int = 0  # settled at as_of, a later settled version differs


def as_of_stats(
    groups: VersionGroups,
    requests: Sequence[tuple[str, str]],
    deliveries_by_case: dict[str, list[str]],
) -> AsOfStats:
    """Apply the rule 'latest reported_on <= as_of, NULL count = pending' to each request."""
    keys_by_delivery: dict[str, list[tuple[str, ...]]] = {}
    for key in groups:
        keys_by_delivery.setdefault(key[0], []).append(key)
    stats = AsOfStats()
    for case_id, as_of in requests:
        stats.requests += 1
        had_pending = False
        for delivery_id in deliveries_by_case.get(case_id, []):
            for key in keys_by_delivery.get(delivery_id, []):
                versions = groups[key]
                stats.groups_seen += 1
                chosen = select_as_of(versions, as_of)
                if chosen is None:
                    stats.not_yet_reported += 1
                    continue
                later = [item for item in versions if item.reported_on > as_of]
                if is_pending(chosen):
                    stats.pending += 1
                    had_pending = True
                    if later:
                        stats.pending_then_settled_later += 1
                else:
                    stats.settled += 1
                    if any(not is_pending(item) and item.values != chosen.values for item in later):
                        stats.settled_then_restated_later += 1
        if had_pending:
            stats.requests_with_pending += 1
    return stats


def peer_marker_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Counts that show how peer scopes, peer ads and their deliveries are marked."""

    def one(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])

    delivery = "delivery_report d JOIN ads a ON a.ad_id = d.ad_id"
    scope_join = f"{delivery} JOIN case_scopes s ON s.scope_id = d.scope_id"
    return {
        "ads_peer": one("SELECT COUNT(*) FROM ads WHERE ad_source = 'peer'"),
        "ads_campaign": one("SELECT COUNT(*) FROM ads WHERE ad_source = 'campaign'"),
        "scopes_null_case": one("SELECT COUNT(*) FROM case_scopes WHERE case_id IS NULL"),
        "scopes_null_case_eligible_not_null": one(
            "SELECT COUNT(*) FROM case_scopes WHERE case_id IS NULL AND eligible IS NOT NULL"
        ),
        "scopes_null_case_max_spend_not_null": one(
            "SELECT COUNT(*) FROM case_scopes WHERE case_id IS NULL AND max_spend_usd IS NOT NULL"
        ),
        "scopes_eligible_without_case": one(
            "SELECT COUNT(*) FROM case_scopes WHERE case_id IS NULL AND eligible = 1"
        ),
        "deliveries_peer_in_null_case_scope": one(
            f"SELECT COUNT(*) FROM {scope_join} WHERE a.ad_source = 'peer' AND s.case_id IS NULL"
        ),
        "deliveries_peer_in_case_scope": one(
            f"SELECT COUNT(*) FROM {scope_join} "
            "WHERE a.ad_source = 'peer' AND s.case_id IS NOT NULL"
        ),
        "deliveries_campaign_in_null_case_scope": one(
            f"SELECT COUNT(*) FROM {scope_join} "
            "WHERE a.ad_source = 'campaign' AND s.case_id IS NULL"
        ),
        "deliveries_campaign_in_case_scope": one(
            f"SELECT COUNT(*) FROM {scope_join} "
            "WHERE a.ad_source = 'campaign' AND s.case_id IS NOT NULL"
        ),
    }


def letter_scripts(text: str) -> Counter[str]:
    """Count letters by Unicode script name (first word of the character name)."""
    scripts: Counter[str] = Counter()
    for char in text:
        if char.isalpha():
            try:
                scripts[unicodedata.name(char).split()[0]] += 1
            except ValueError:
                continue
    return scripts


def guess_copy_language(text: str) -> str:
    """PROFILING ONLY: a rough language label for ad copy, never used as rule logic.

    Returns `script:<NAME>` when more than a fifth of the letters are not Latin, else the
    language whose stop words occur most (strictly more than any other), else `unknown`.
    """
    scripts = letter_scripts(text)
    total = sum(scripts.values())
    foreign = {name: n for name, n in scripts.items() if name != "LATIN"}
    if total and sum(foreign.values()) * 5 > total:
        return "script:" + max(foreign, key=lambda name: foreign[name])
    words = re.findall(r"[^\W\d_]+", text.lower())
    scores = sorted(
        ((sum(word in stops for word in words), lang) for lang, stops in COPY_STOP_WORDS.items()),
        reverse=True,
    )
    if scores[0][0] >= 1 and scores[0][0] > scores[1][0]:
        return scores[0][1]
    return "unknown"


def primary_language(tag: str | None) -> str | None:
    """The part of a language tag before the first hyphen (`en-US` -> `en`)."""
    return tag.split("-")[0].lower() if tag else None


def copy_matches_audience(guess: str, audience: str | None) -> bool | None:
    """Whether a guessed copy language fits an audience language. None means not comparable."""
    if guess == "unknown" or audience is None:
        return None
    if guess.startswith("script:"):
        return audience in SCRIPT_LANGUAGES.get(guess[7:], frozenset())
    return guess == audience


def _pct(part: int, whole: int) -> str:
    return f"{part} ({100 * part / whole:.1f}%)" if whole else f"{part}"


def _snippet(text: str, match: re.Match[str], width: int = 40) -> str:
    start, end = max(0, match.start() - width), min(len(text), match.end() + width)
    return text[start:end].replace("\n", " ")


def language_column_lines(conn: sqlite3.Connection) -> list[str]:
    lines = ["-- (a) every column of every table whose name looks language-related"]
    found: list[str] = []
    for (table,) in conn.execute("SELECT name FROM temp.sqlite_master WHERE type = 'view'"):
        for column in conn.execute("SELECT name FROM pragma_table_info(?)", (table,)):
            if LANGUAGE_COLUMN_PATTERN.search(str(column[0])):
                found.append(f"{table}.{column[0]}")
    lines.append(f"language-like columns: {', '.join(found) if found else '(none)'}")
    ads_columns = [str(r[0]) for r in conn.execute("SELECT name FROM pragma_table_info('ads')")]
    lines.append(f"ads columns: {', '.join(ads_columns)}")
    has_copy_language = any(item.startswith("ads.") for item in found)
    lines.append(
        "copy-language field in ads: "
        + ("yes" if has_copy_language else "NO (ads has no language, locale or translation column)")
    )
    return lines


def audience_language_lines(conn: sqlite3.Connection) -> list[str]:
    lines = ["", "-- (b) audience language: case_scopes.language (distinct values; eligible; case)"]
    rows = conn.execute(
        "SELECT COALESCE(language, 'NULL'), COUNT(*), "
        "SUM(eligible = 1), SUM(eligible = 0), SUM(case_id IS NULL) "
        "FROM case_scopes GROUP BY 1 ORDER BY 2 DESC, 1"
    ).fetchall()
    total = sum(int(r[1]) for r in rows)
    lines.append(f"scopes={total} distinct language values={len(rows)} (NULL counted as a value)")
    lines.append("value | scopes | eligible=1 | eligible=0 | NULL-case (peer) scopes")
    for value, count, yes, no, null_case in rows:
        lines.append(f"  {value} | {count} | {yes or 0} | {no or 0} | {null_case or 0}")
    null_by = conn.execute(
        "SELECT COUNT(*), SUM(case_id IS NULL), SUM(eligible = 1) FROM case_scopes "
        "WHERE language IS NULL"
    ).fetchone()
    lines.append(
        f"NULL language: {null_by[0]} scopes "
        f"(NULL-case {null_by[1] or 0}, eligible=1 {null_by[2] or 0})"
    )
    values = [str(r[0]) for r in rows if r[0] != "NULL"]
    with_region = sum(1 for v in values if "-" in v)
    lines.append(
        f"format: {with_region} of {len(values)} distinct values are tags like `en-US` "
        f"(language-REGION); {len(values) - with_region} are bare codes "
        f"({', '.join(v for v in values if '-' not in v) or '-'}); none is a language name"
    )
    return lines


def country_language_lines(conn: sqlite3.Connection) -> list[str]:
    lines = ["", "-- (c) country versus language (does the country imply a different language?)"]
    rows = conn.execute(
        "SELECT country, language FROM case_scopes WHERE language IS NOT NULL"
    ).fetchall()
    differing = [(c, lang) for c, lang in rows if "-" in lang and lang.split("-")[1] != c]
    counts = Counter(differing)
    lines.append(
        f"scopes whose language region differs from country: {len(differing)} of {len(rows)}"
        f" ({len(counts)} distinct country/language pairs)"
    )
    for (country, lang), count in counts.most_common(12):
        lines.append(f"  country={country} language={lang}: {count} scopes")
    non_english = Counter((c, lang) for c, lang in rows if primary_language(lang) != "en")
    lines.append(f"scopes with a non-English language: {sum(non_english.values())}")
    for (country, lang), count in sorted(non_english.items()):
        lines.append(f"  country={country} language={lang}: {count}")
    return lines


def copy_language_survey_lines(conn: sqlite3.Connection) -> list[str]:
    lines = [
        "",
        "-- (d) PROFILING SURVEY of ads.ad_copy (rough heuristic: script ranges and a few stop",
        "--     words; NOT rule logic and not exact)",
    ]
    ads = conn.execute("SELECT ad_id, ad_copy FROM ads").fetchall()
    with_copy = [(str(a), str(c)) for a, c in ads if c is not None and str(c).strip()]
    lines.append(
        f"ads={len(ads)} with copy text={len(with_copy)} NULL or empty={len(ads) - len(with_copy)}"
    )
    guesses = {ad_id: guess_copy_language(copy) for ad_id, copy in with_copy}
    lines.append(f"guessed copy language over ads with copy: {dict(Counter(guesses.values()))}")
    script_ads: Counter[str] = Counter()
    ascii_only = 0
    for _ad_id, copy in with_copy:
        for name in letter_scripts(copy):
            if name != "LATIN":
                script_ads[name] += 1
        if copy.isascii():
            ascii_only += 1
    lines.append(f"ads with copy that is pure ASCII: {_pct(ascii_only, len(with_copy))}")
    lines.append(
        f"ads containing letters of a non-Latin script (ads per script): {dict(script_ads)}"
    )
    accented = sum(
        1 for _a, copy in with_copy if any(ch.isalpha() and not ch.isascii() for ch in copy)
    )
    lines.append(f"ads containing any non-ASCII letter (accents or other scripts): {accented}")
    audience: dict[str, set[str]] = {}
    scope_rows = conn.execute(
        "SELECT d.ad_id, s.language FROM delivery_report d "
        "JOIN case_scopes s ON s.scope_id = d.scope_id WHERE s.language IS NOT NULL"
    ).fetchall()
    for ad_id, tag in scope_rows:
        audience.setdefault(str(ad_id), set()).add(str(primary_language(str(tag))))
    categories: Counter[str] = Counter()
    examples: list[str] = []
    for ad_id, guess in guesses.items():
        langs = audience.get(ad_id, set())
        verdicts = {lang: copy_matches_audience(guess, lang) for lang in langs}
        if any(v is False for v in verdicts.values()):
            kind = (
                "copy English, some audience non-English"
                if guess == "en"
                else ("copy non-English, some audience differs")
            )
            categories[kind] += 1
            if len(examples) < MISC_EXAMPLE_LIMIT:
                examples.append(f"  {ad_id}: copy guess={guess} audience languages={sorted(langs)}")
        elif any(v is True for v in verdicts.values()):
            categories["copy fits every comparable audience language"] += 1
        else:
            categories["not comparable (copy unknown or no audience language)"] += 1
    lines.append(f"ads by copy-versus-audience language (ads with copy): {dict(categories)}")
    lines.extend(
        ["examples of copy/audience mismatch (data values):", *examples] if examples else []
    )
    non_en_audience = Counter(
        guesses.get(str(a), "no copy") for a, t in scope_rows if primary_language(str(t)) != "en"
    )
    lines.append(
        f"deliveries in non-English audiences, by guessed copy language: {dict(non_en_audience)}"
    )
    return lines


def language_wording_lines(conn: sqlite3.Connection, dataset: Path) -> list[str]:
    lines = ["", "-- (e) language wording in questions, ab_tests and ad_limits.reason"]
    for name in REQUEST_CSV_NAMES:
        path = dataset / name
        if not path.is_file():
            continue
        _header, rows = read_csv_rows(path)
        words: Counter[str] = Counter()
        hits = 0
        shown: list[str] = []
        for row in rows:
            text = row.get("question") or ""
            matches = list(LANGUAGE_WORD_PATTERN.finditer(text))
            if matches:
                hits += 1
                words.update(m.group(0).lower() for m in matches)
                if len(shown) < 3:
                    shown.append(f"    {row.get('case_id')}: ...{_snippet(text, matches[0])}...")
        lines.append(
            f"{name}: questions mentioning a language word: {hits} of {len(rows)} {dict(words)}"
        )
        lines.extend(shown)
    for table, column in (
        ("ab_tests", "changed_element"),
        ("ab_tests", "held_fixed"),
        ("ab_tests", "assignment_method"),
        ("ad_limits", "reason"),
    ):
        values = [str(r[0]) for r in conn.execute(f"SELECT {column} FROM {table}")]
        words = Counter()
        hits = 0
        shown = []
        for text in values:
            matches = list(LANGUAGE_WORD_PATTERN.finditer(text))
            if matches:
                hits += 1
                words.update(m.group(0).lower() for m in matches)
                if len(shown) < 2:
                    shown.append(f"    ...{_snippet(text, matches[0])}...")
        lines.append(
            f"{table}.{column}: rows={len(values)} distinct={len(set(values))} "
            f"rows with a language word={hits} {dict(words)}"
        )
        lines.extend(shown)
    cues = ("caption", "copy", "CTA", "button", "media", "video", "offer", "audience", "thumbnail")
    changed = [str(r[0]) for r in conn.execute("SELECT changed_element FROM ab_tests")]
    counts = {cue: sum(cue.lower() in text.lower() for text in changed) for cue in cues}
    lines.append(f"ab_tests.changed_element rows mentioning an element word: {counts}")
    return lines


def language_conclusion_lines(conn: sqlite3.Connection) -> list[str]:
    has_copy = any(
        LANGUAGE_COLUMN_PATTERN.search(str(r[0]))
        for r in conn.execute("SELECT name FROM pragma_table_info('ads')")
    )
    null_lang = int(
        conn.execute("SELECT COUNT(*) FROM case_scopes WHERE language IS NULL").fetchone()[0]
    )
    return [
        "",
        "-- conclusion (language)",
        f"audience language field: case_scopes.language (tag text; {null_lang} NULL scopes)",
        f"copy language field: {'present in ads' if has_copy else 'none in any table'}",
        "deterministic check on both fields possible: "
        + (
            "yes"
            if has_copy
            else "NO. The audience side is a field; the copy side must be derived "
            "(from the text by an LLM or a script/stop-word heuristic like the survey above)"
        ),
    ]


def language_section(conn: sqlite3.Connection, dataset: Path) -> list[str]:
    lines = ["1. LANGUAGE", "=" * 72]
    lines += language_column_lines(conn)
    lines += audience_language_lines(conn)
    lines += country_language_lines(conn)
    lines += copy_language_survey_lines(conn)
    lines += language_wording_lines(conn, dataset)
    lines += language_conclusion_lines(conn)
    return lines


def _pattern_table(groups: VersionGroups) -> list[str]:
    sizes = Counter(len(v) for v in groups.values())
    patterns = Counter(version_pattern(v) for v in groups.values())
    changes = [c for v in groups.values() for c in settled_changes(v)]
    changed_groups = sum(1 for v in groups.values() if settled_changes(v))
    ties = sum(1 for v in groups.values() if len({x.reported_on for x in v}) != len(v))
    lines = [
        f"groups={len(groups)} rows={sum(len(v) for v in groups.values())}",
        f"versions per group (version count: groups): {dict(sorted(sizes.items()))}",
        f"patterns (P=pending/NULL count, S=settled, in reported_on order): {dict(patterns)}",
        f"groups whose settled value changes between settled versions: {changed_groups}; "
        f"largest change: {max(changes) if changes else 0:g}",
        f"groups with two versions on the same reported_on (ties): {ties}",
    ]
    return lines


def settles_relation_lines(
    conn: sqlite3.Connection, groups: VersionGroups, table: str
) -> list[str]:
    gaps = [
        int(r[0])
        for r in conn.execute(
            f"SELECT CAST(julianday(settles_on) - julianday(reported_on) AS INTEGER) "
            f"FROM {table} WHERE settles_on IS NOT NULL"
        )
    ]
    pending_rows = int(
        conn.execute(f"SELECT COUNT(*) FROM {table} WHERE settles_on IS NOT NULL").fetchone()[0]
    )
    pending_no_date = sum(
        1 for v in groups.values() for x in v if is_pending(x) and x.settles_on is None
    )
    relation: Counter[str] = Counter()
    for versions in groups.values():
        for old, new in zip(versions, versions[1:], strict=False):
            if is_pending(old) and old.settles_on and not is_pending(new):
                if new.reported_on == old.settles_on:
                    relation["next settled version reported exactly on settles_on"] += 1
                elif new.reported_on < old.settles_on:
                    relation["next settled version reported before settles_on"] += 1
                else:
                    relation["next settled version reported after settles_on"] += 1
    span = f"{min(gaps)}..{max(gaps)} days, median {statistics.median(gaps):g}" if gaps else "-"
    return [
        f"rows with settles_on={pending_rows}; settles_on minus reported_on: {span}",
        f"pending rows without settles_on: {pending_no_date}",
        f"pending row followed by a settled row: {dict(relation)}",
    ]


def before_delivery_lines(conn: sqlite3.Connection) -> list[str]:
    lines = ["report rows whose reported_on is before the delivery's delivery_date:"]
    for table in ("outcome_reports", "secondary_reports", "video_segment_metrics", "ab_tests"):
        row = conn.execute(
            f"SELECT COUNT(*), SUM(t.reported_on < d.delivery_date) FROM {table} t "
            "JOIN delivery_report d ON d.delivery_id = t.delivery_id"
        ).fetchone()
        lines.append(f"  {table}: {row[1] or 0} of {row[0]}")
    return lines


def load_requests(dataset: Path) -> list[tuple[str, dict[str, str | None]]]:
    """Every request row of the scored and sample CSVs with its file name."""
    out: list[tuple[str, dict[str, str | None]]] = []
    for name in REQUEST_CSV_NAMES:
        path = dataset / name
        if path.is_file():
            out.extend((name, row) for row in read_csv_rows(path)[1])
    return out


def as_of_lines(
    conn: sqlite3.Connection,
    dataset: Path,
    outcome: VersionGroups,
    secondary: VersionGroups,
) -> list[str]:
    deliveries_by_case: dict[str, list[str]] = {}
    for case_id, delivery_id in conn.execute(
        "SELECT s.case_id, d.delivery_id FROM delivery_report d "
        "JOIN case_scopes s ON s.scope_id = d.scope_id WHERE s.case_id IS NOT NULL"
    ):
        deliveries_by_case.setdefault(str(case_id), []).append(str(delivery_id))
    requests = load_requests(dataset)
    dates = {
        str(d): str(t)
        for d, t in conn.execute("SELECT delivery_id, delivery_date FROM delivery_report")
    }
    first_outcome = {key[0]: versions[0].reported_on for key, versions in outcome.items()}
    for key, versions in outcome.items():
        first_outcome[key[0]] = min(first_outcome[key[0]], versions[0].reported_on)
    lines = [
        "rule: for a given as_of take, per (delivery, event or metric), the version with the",
        "latest reported_on <= as_of; a NULL count (numerator) means pending; no such version",
        "means not yet reported. Applied per request to the deliveries of the request's case",
        "(delivery -> scope -> case).",
    ]
    for name in REQUEST_CSV_NAMES:
        pairs = [
            (str(row["case_id"]), str(row["as_of"]))
            for file, row in requests
            if file == name and row.get("case_id") and row.get("as_of")
        ]
        after = unreported = total = 0
        for case_id, as_of in pairs:
            for delivery_id in deliveries_by_case.get(case_id, []):
                total += 1
                if dates[delivery_id] > as_of:
                    after += 1
                elif first_outcome.get(delivery_id, "9999-12-31") > as_of:
                    unreported += 1
        lines.append(
            f"{name}: case deliveries={total}; delivery_date after as_of={after}; delivered on or "
            f"before as_of but no outcome report published by as_of={unreported}"
        )
        for label, groups in (("outcome_reports", outcome), ("secondary_reports", secondary)):
            s = as_of_stats(groups, pairs, deliveries_by_case)
            lines.append(
                f"{name} x {label}: requests={s.requests} groups seen={s.groups_seen} "
                f"settled={s.settled} pending={s.pending} not yet reported={s.not_yet_reported} "
                f"requests with a pending group={s.requests_with_pending} "
                f"pending now but a later version exists={s.pending_then_settled_later} "
                f"settled now but restated later={s.settled_then_restated_later}"
            )
    return lines


def versioning_section(conn: sqlite3.Connection, dataset: Path) -> list[str]:
    lines = ["", "2. SNAPSHOT VERSIONING", "=" * 72]
    outcome = load_version_groups(
        conn, "outcome_reports", ["delivery_id", "event"], ["count"], "settles_on"
    )
    secondary = load_version_groups(
        conn,
        "secondary_reports",
        ["delivery_id", "metric"],
        ["numerator", "denominator"],
        "settles_on",
    )
    limits = load_version_groups(
        conn, "ad_limits", ["scope_id", "ad_id"], ["max_spend_usd", "remaining_capacity"]
    )
    lines += ["-- outcome_reports (key: delivery_id, event)", *_pattern_table(outcome)]
    lines += settles_relation_lines(conn, outcome, "outcome_reports")
    lines += ["", "-- secondary_reports (key: delivery_id, metric; values numerator, denominator)"]
    lines += [
        *_pattern_table(secondary),
        *settles_relation_lines(conn, secondary, "secondary_reports"),
    ]
    lines += ["", "-- ad_limits (key: scope_id, ad_id; values max_spend_usd, remaining_capacity)"]
    lines += _pattern_table(limits)
    ab_tests = load_version_groups(conn, "ab_tests", ["comparison_id", "arm_id", "delivery_id"], [])
    video = load_version_groups(
        conn, "video_segment_metrics", ["delivery_id", "segment_start_ms", "segment_end_ms"], []
    )
    lines += [
        "",
        "-- ab_tests (key: comparison_id, arm_id, delivery_id)",
        *_pattern_table(ab_tests),
    ]
    lines += ["", "-- video_segment_metrics (key: delivery_id, segment)", *_pattern_table(video)]
    per_delivery = conn.execute(
        "SELECT n, COUNT(*) FROM (SELECT COUNT(DISTINCT reported_on) AS n "
        "FROM video_segment_metrics GROUP BY delivery_id) GROUP BY n"
    ).fetchall()
    lines.append(
        f"video_segment_metrics distinct reported_on per delivery (n: deliveries): {per_delivery}"
    )
    lines += [
        "",
        *before_delivery_lines(conn),
        "",
        "-- as_of selection over the request CSVs",
        *as_of_lines(conn, dataset, outcome, secondary),
    ]
    return lines


def peer_section(conn: sqlite3.Connection, dataset: Path) -> list[str]:
    lines = ["", "3. PEER AND ARCHIVE MARKERS", "=" * 72]
    counts = peer_marker_counts(conn)
    lines += [f"{name}: {value}" for name, value in counts.items()]
    lines.append(
        "marker summary: peer ads have ads.ad_source='peer'; the scope of a peer delivery has "
        "case_id NULL, eligible NULL, max_spend_usd NULL (enforced by a CHECK constraint)"
    )
    lines += peer_detail_lines(conn, dataset)
    return lines


def peer_detail_lines(conn: sqlite3.Connection, dataset: Path) -> list[str]:
    requests = load_requests(dataset)
    campaign_of_case = {str(r["case_id"]): str(r["campaign_id"]) for _f, r in requests}
    lines = [
        "",
        "-- how peer ads link to client campaigns (ads.campaign_id)",
        f"peer ads={counts_of(conn, 'ad_source', 'peer')} "
        "brands differing from the campaign's own ads: "
        f"{peer_brand_differs(conn)}",
    ]
    mismatch = 0
    shared_ads = 0
    ad_cases: dict[str, set[str]] = {}
    for ad_id, campaign_id, case_id in conn.execute(
        "SELECT a.ad_id, a.campaign_id, s.case_id FROM delivery_report d "
        "JOIN ads a ON a.ad_id = d.ad_id JOIN case_scopes s ON s.scope_id = d.scope_id "
        "WHERE a.ad_source = 'campaign' AND s.case_id IS NOT NULL"
    ):
        ad_cases.setdefault(str(ad_id), set()).add(str(case_id))
        if campaign_of_case.get(str(case_id)) != str(campaign_id):
            mismatch += 1
    shared_ads = sum(1 for cases in ad_cases.values() if len(cases) > 1)
    lines.append(
        f"client-ad deliveries in a case scope whose case belongs to another campaign: {mismatch}"
    )
    lines.append(
        f"client ads delivered in scopes of more than one case: {shared_ads} of {len(ad_cases)}"
    )
    per_scope = Counter(
        int(r[0])
        for r in conn.execute(
            "SELECT COUNT(*) FROM delivery_report d JOIN case_scopes s ON s.scope_id = d.scope_id "
            "WHERE s.case_id IS NULL GROUP BY s.scope_id"
        )
    )
    lines.append(f"deliveries per NULL-case scope (deliveries: scopes): {dict(per_scope)}")
    lines += peer_columns_lines(conn)
    lines += peer_comparability_lines(conn, requests)
    return lines


def counts_of(conn: sqlite3.Connection, column: str, value: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM ads WHERE {column} = ?", (value,)).fetchone()[0])


def peer_brand_differs(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM ads p WHERE p.ad_source = 'peer' AND NOT EXISTS "
            "(SELECT 1 FROM ads c WHERE c.ad_source = 'campaign' AND c.campaign_id = p.campaign_id "
            "AND c.brand = p.brand)"
        ).fetchone()[0]
    )


def peer_columns_lines(conn: sqlite3.Connection) -> list[str]:
    lines = ["", "-- case_scopes columns for NULL-case scopes versus case scopes"]
    for column in (
        "country",
        "region",
        "audience",
        "platform",
        "channel",
        "device",
        "os",
        "language",
        "age_band",
    ):
        row = conn.execute(
            f"SELECT SUM(case_id IS NULL AND {column} IS NULL), SUM(case_id IS NULL), "
            f"SUM(case_id IS NOT NULL AND {column} IS NULL), SUM(case_id IS NOT NULL), "
            f"COUNT(DISTINCT CASE WHEN case_id IS NULL THEN {column} END) FROM case_scopes"
        ).fetchone()
        lines.append(
            f"  {column}: NULL in NULL-case scopes {row[0] or 0} of {row[1]}; "
            f"NULL in case scopes {row[2] or 0} of {row[3]}; distinct in NULL-case scopes {row[4]}"
        )
    for column in ("platform", "channel", "country"):
        peer = dict(
            conn.execute(
                f"SELECT {column}, COUNT(*) FROM case_scopes WHERE case_id IS NULL GROUP BY 1"
            ).fetchall()
        )
        lines.append(f"  NULL-case scopes by {column}: {peer}")
    return lines


def peer_comparability_lines(
    conn: sqlite3.Connection, requests: Sequence[tuple[str, dict[str, str | None]]]
) -> list[str]:
    events_of_campaign: dict[str, set[str]] = {}
    metrics_of_campaign: dict[str, set[str]] = {}
    audiences_of_campaign: dict[str, set[str]] = {}
    campaign_of_case: dict[str, str] = {}
    for _file, row in requests:
        campaign, case = str(row["campaign_id"]), str(row["case_id"])
        campaign_of_case[case] = campaign
        events_of_campaign.setdefault(campaign, set()).add(str(row["success_event"]))
        metrics_of_campaign.setdefault(campaign, set()).add(str(row["secondary_metric"]))
    for case_id, audience in conn.execute(
        "SELECT case_id, audience FROM case_scopes WHERE case_id IS NOT NULL"
    ):
        owner = campaign_of_case.get(str(case_id))
        if owner:
            audiences_of_campaign.setdefault(owner, set()).add(str(audience).strip().lower())
    peers = conn.execute(
        "SELECT d.delivery_id, a.ad_id, a.campaign_id, s.scope_id, s.country, s.region, "
        "s.audience, "
        "s.platform, d.delivery_date FROM delivery_report d JOIN ads a ON a.ad_id = d.ad_id "
        "JOIN case_scopes s ON s.scope_id = d.scope_id WHERE a.ad_source = 'peer' "
        "ORDER BY d.delivery_id"
    ).fetchall()
    event_match = audience_match = window_known = metric_match = definitions = 0
    examples: list[str] = []
    for delivery_id, ad_id, campaign, scope_id, country, region, audience, site, date_ in peers:
        outcome = conn.execute(
            "SELECT event, stage, measurement_definition IS NOT NULL "
            "FROM outcome_reports WHERE delivery_id = ?",
            (delivery_id,),
        ).fetchall()
        secondary = conn.execute(
            "SELECT metric, window_days FROM secondary_reports WHERE delivery_id = ?",
            (delivery_id,),
        ).fetchall()
        events = {str(r[0]) for r in outcome}
        hit_event = bool(events & events_of_campaign.get(str(campaign), set()))
        hit_audience = str(audience).strip().lower() in audiences_of_campaign.get(
            str(campaign), set()
        )
        hit_metric = bool(
            {str(r[0]) for r in secondary} & metrics_of_campaign.get(str(campaign), set())
        )
        event_match += hit_event
        audience_match += hit_audience
        metric_match += hit_metric
        window_known += bool(secondary)
        definitions += sum(int(r[2]) for r in outcome)
        if len(examples) < MISC_EXAMPLE_LIMIT:
            examples.append(
                f"  {delivery_id} ad={ad_id} campaign={campaign} scope={scope_id} "
                f"{country}/{region} {site} date={date_} audience={str(audience)[:50]!r} "
                f"events={sorted(events)[:2]} "
                f"windows={sorted({(str(r[0])[:24], r[1]) for r in secondary})[:2]} "
                f"event matches a request goal={hit_event} "
                f"audience equals a case audience={hit_audience}"
            )
    client = conn.execute(
        "SELECT COUNT(*), SUM(o.measurement_definition IS NOT NULL) FROM outcome_reports o "
        "JOIN delivery_report d ON d.delivery_id = o.delivery_id JOIN ads a ON a.ad_id = d.ad_id "
        "WHERE a.ad_source = 'campaign'"
    ).fetchone()
    peer_rows = conn.execute(
        "SELECT COUNT(*), SUM(o.measurement_definition IS NOT NULL) FROM outcome_reports o "
        "JOIN delivery_report d ON d.delivery_id = o.delivery_id JOIN ads a ON a.ad_id = d.ad_id "
        "WHERE a.ad_source = 'peer'"
    ).fetchone()
    windows = conn.execute(
        "SELECT a.ad_source, s.window_days, COUNT(*) FROM secondary_reports s "
        "JOIN delivery_report d ON d.delivery_id = s.delivery_id JOIN ads a ON a.ad_id = d.ad_id "
        "GROUP BY 1, 2 ORDER BY 1, 2"
    ).fetchall()
    return [
        "",
        "-- peer comparability: which fields exist",
        f"peer deliveries={len(peers)}; with a peer outcome event equal to a request success_event "
        f"of the same campaign: {event_match}; peer scope audience equal to a case audience of the "
        f"same campaign: {audience_match}; with a secondary report on a request secondary_metric: "
        f"{metric_match}; with any secondary report (window_days known): {window_known}",
        f"outcome_reports rows with measurement_definition: client-ad deliveries "
        f"{client[1] or 0} of {client[0]}; "
        f"peer-ad deliveries {peer_rows[1] or 0} of {peer_rows[0]}",
        f"secondary_reports window_days by ad_source (source, window_days, rows): {windows}",
        "goal/event: outcome_reports.event and stage (no goal column; the request's success_event "
        "names the goal). audience: case_scopes.audience (free text), country, region, platform. "
        "window: secondary_reports.window_days only; outcome windows appear only inside "
        "measurement_definition free text (or not at all).",
        "5 peer delivery examples (data values):",
        *examples,
    ]


def format_misc_facts_report(conn: sqlite3.Connection, dataset: Path) -> str:
    lines = ["Miscellaneous Dataset facts (read-only): language, versioning, peer markers", ""]
    lines += language_section(conn, dataset)
    lines += versioning_section(conn, dataset)
    lines += peer_section(conn, dataset)
    return "\n".join(lines) + "\n"


def run_misc_facts(root: Path) -> str:
    """Write `docs/inspection/misc_facts.txt` from the Dataset (read-only)."""
    dataset = dataset_dir(root)
    conn = open_dataset_views(dataset)
    try:
        report = format_misc_facts_report(conn, dataset)
    finally:
        conn.close()
    write_text_lf(root / MISC_FACTS_FILE, report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m adpilot.inspection",
        description="Read-only inspection of the AdPilot environment and Dataset.",
    )
    parser.add_argument(
        "--check-tools",
        action="store_true",
        help="record Python, Node (LTS) with npm, and ffmpeg/imageio-ffmpeg versions",
    )
    parser.add_argument(
        "--structure",
        action="store_true",
        help="dump tables, columns, types, row counts and sample rows of every dataset sqlite file",
    )
    parser.add_argument(
        "--ids-and-dates",
        action="store_true",
        help="print date ranges, ID formats, primary-key facts and gold ID existence",
    )
    parser.add_argument(
        "--media",
        action="store_true",
        help="list media file types and counts, map ads.media_path to files, and trace "
        "what video_segment_metrics rows reference",
    )
    parser.add_argument(
        "--profile-requests",
        action="store_true",
        help="profile the scored and sample Requests: objectives, operators, budgets, dates "
        "and question-text patterns with test prices or dated terms",
    )
    parser.add_argument(
        "--gold-pooling",
        action="store_true",
        help="THROWAWAY analysis: compare the Gold_Set decision_metrics_json values with simple "
        "pooling, with a report on the as_of date counted and left out",
    )
    parser.add_argument(
        "--q9",
        action="store_true",
        help="answer Q9 (sample versus scored case_id overlap) into docs/inspection/q9.txt and "
        "write the one-line Q8 and Q9 answers into docs/inspection/q8_q9_answers.txt",
    )
    parser.add_argument(
        "--q10",
        action="store_true",
        help="answer Q10 (does request budget minus rollout decide test affordability) into "
        "the Q10 section of docs/inspection/q10_caps.txt, keeping any other section",
    )
    parser.add_argument(
        "--caps",
        action="store_true",
        help="check how scope caps and ad caps combine against the gold allocations into "
        "the CAPS section of docs/inspection/q10_caps.txt, keeping any other section",
    )
    parser.add_argument(
        "--misc-facts",
        action="store_true",
        help="state language fields, how snapshots are versioned per delivery, and how peer "
        "and archive scopes are marked, into docs/inspection/misc_facts.txt",
    )
    return parser


def main(argv: Sequence[str] | None = None, root: Path | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    base = root or project_root()
    if not (
        args.check_tools
        or args.structure
        or args.ids_and_dates
        or args.media
        or args.profile_requests
        or args.gold_pooling
        or args.q9
        or args.q10
        or args.caps
        or args.misc_facts
    ):
        parser.print_help()
        return 0
    if args.check_tools:
        sys.stdout.write(run_check_tools(base))
        sys.stdout.write(f"Wrote {base / TOOL_VERSIONS_FILE}\n")
    if args.structure:
        report = run_structure(base)
        sys.stdout.write(f"Structure report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / STRUCTURE_FILE}\n")
    if args.ids_and_dates:
        report = run_ids_and_dates(base)
        sys.stdout.write(f"IDs and dates report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / IDS_AND_DATES_FILE}\n")
    if args.media:
        report = run_media(base)
        sys.stdout.write(f"Media report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / MEDIA_FILE}\n")
    if args.profile_requests:
        report = run_profile_requests(base)
        sys.stdout.write(f"Request profile report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / REQUEST_PROFILE_FILE}\n")
    if args.gold_pooling:
        report = run_gold_pooling(base)
        for line in report.splitlines():
            if line.startswith("MATCH "):
                sys.stdout.write(line + "\n")
        sys.stdout.write(f"Gold pooling report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / GOLD_POOLING_FILE}\n")
    if args.q9 and _main_q9(base) != 0:
        return 1
    if args.q10 and _main_q10(base) != 0:
        return 1
    if args.caps and _main_caps(base) != 0:
        return 1
    if args.misc_facts:
        report = run_misc_facts(base)
        sys.stdout.write(f"Misc facts report: {len(report.splitlines())} lines\n")
        sys.stdout.write(f"Wrote {base / MISC_FACTS_FILE}\n")
    return 0


def _main_q9(base: Path) -> int:
    """Run `--q9`: write q9.txt, then the answers file. Returns 1 with a message on failure."""
    try:
        report, analysis = run_q9(base)
    except AnswerError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    sys.stdout.write(f"Q9 overlap count: {len(analysis.overlap)}\n")
    sys.stdout.write(f"Q9 overlapping case_ids: {', '.join(analysis.overlap) or '-'}\n")
    sys.stdout.write(f"Q9 report: {len(report.splitlines())} lines\n")
    sys.stdout.write(f"Wrote {base / Q9_FILE}\n")
    try:
        answers = run_q8_q9_answers(base, analysis)
    except AnswerError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    for line in answers.splitlines()[:2]:
        sys.stdout.write(line + "\n")
    sys.stdout.write(f"Wrote {base / Q8_Q9_ANSWERS_FILE}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
