"""No `case_id` or client name from the Dataset may appear in `src/` (Requirements 2.8, 24.5).

The forbidden values are read from the Dataset at test time (read-only), so this file holds none
of them:

- Case IDs: every `case_id` in `marketing_requests.csv` and `sample_marketing_requests.csv`.
- Client names: every campaign brief file stem (for example a stem like `some-brand`) and the
  display name before the ` · ` separator on the brief's `# ` title line.

If a Dataset file is missing or the title format changes, the test fails; it never skips.

Matching rules:

- Case IDs are matched in the whole source text (code, strings, comments, docstrings), case
  insensitive, as whole tokens: the ID must not touch a letter or digit on either side. So
  `case_36` is not found inside `case_360` or `showcase_36`, and `case_01` and `case_1` stay
  distinct values. An underscore may touch the ID (`x_case_36` is a hit), because an ID glued
  into a longer name is still a hard-coded ID. Case IDs have no ordinary-word meaning, so
  scanning comments adds no noise and catches example IDs copied into prose.
- Client names are matched only inside string literals, found with `ast`: plain strings,
  bytes, docstrings, and the literal parts of f-strings. Several brief stems are ordinary
  English or programming words (an sqlite cursor, a ruff target version), so identifiers and
  comments are not scanned for them: an identifier or a comment is not data the program can
  act on, while a string literal is. The match is case insensitive and whole-word (no letter
  or digit on either side; `_`, `-`, space and punctuation are boundaries). Multi-word names
  match with any mix of space, `-`, `_` or nothing between the words, and `&` and `and` are
  interchangeable, so `red-bull`, `red bull`, `barnes & noble` and `barnes and noble` style
  variants are all found. Curly apostrophes are folded to `'` before matching.

There is no allowlist of files or lines. A real hit is fixed in the source. The single
exception (agreed with the user in task 2.12) is in the M0 profiling module
`src/adpilot/inspection.py`. There, the string literals inside the value assigned to
`COPY_STOP_WORDS` are not checked for client names. That table lists ordinary stop words used
only to guess the language of ad copy in profiling output. Its Swedish entry holds the word
`att` ("to"), which equals one brief file stem. The exception covers only that one assignment in
that one file and only client names. Case IDs are still scanned there, and a stop-word table
with the same name in any other file gets no exception.
"""

from __future__ import annotations

import ast
import csv
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

# tests/unit/<this file> -> code/ -> src/ and repository root -> dataset/
CODE_ROOT = Path(__file__).resolve().parents[2]
SRC = CODE_ROOT / "src"
DATASET = CODE_ROOT.parent / "dataset"
REQUEST_CSVS = ("marketing_requests.csv", "sample_marketing_requests.csv")
BRIEFS_DIR = "campaign_briefs"
TITLE_SEPARATOR = " · "

_EDGE_BEFORE = r"(?<![a-z0-9])"
_EDGE_AFTER = r"(?![a-z0-9])"
_WORD_JOIN = r"[\s_-]*"
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'"})

# The one documented exception (see the module docstring): file -> assigned names whose
# string literals are not checked for client names. Case IDs are always checked.
CLIENT_NAME_EXCEPTIONS: dict[str, frozenset[str]] = {
    "src/adpilot/inspection.py": frozenset({"COPY_STOP_WORDS"}),
}


@dataclass(frozen=True, order=True)
class Hit:
    path: str
    line: int
    kind: str
    value: str


# ----------------------------------------------------------------------------- forbidden values


def load_case_ids(dataset: Path) -> frozenset[str]:
    """Every `case_id` in the Request CSV files; fails if a file or the column is missing."""
    ids: set[str] = set()
    for name in REQUEST_CSVS:
        path = dataset / name
        if not path.is_file():
            pytest.fail(f"Dataset file missing: {path}")
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None or "case_id" not in reader.fieldnames:
                pytest.fail(f"{path} has no case_id column")
            ids.update(row["case_id"].strip() for row in reader if row["case_id"].strip())
    if not ids:
        pytest.fail("no case_id values found in the Request CSV files")
    return frozenset(ids)


def brief_display_name(path: Path) -> str:
    """The client display name: the text before ` · ` on the first `# ` title line."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            title = line[2:]
            if TITLE_SEPARATOR not in title:
                pytest.fail(f"{path.name}: title line has no {TITLE_SEPARATOR!r} separator")
            name = title.split(TITLE_SEPARATOR, 1)[0].strip()
            if not name:
                pytest.fail(f"{path.name}: empty client name in title line")
            return name
    pytest.fail(f"{path.name}: no '# ' title line")


def load_client_names(dataset: Path) -> frozenset[str]:
    """Every brief file stem and every brief display name; fails if no brief exists."""
    briefs_dir = dataset / BRIEFS_DIR
    briefs = sorted(briefs_dir.glob("*.md")) if briefs_dir.is_dir() else []
    if not briefs:
        pytest.fail(f"no campaign brief files found in {briefs_dir}")
    names: set[str] = set()
    for brief in briefs:
        names.add(brief.stem)
        names.add(brief_display_name(brief))
    return frozenset(names)


# ----------------------------------------------------------------------------- patterns


def case_id_pattern(case_ids: frozenset[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(i.lower()) for i in sorted(case_ids, key=len, reverse=True))
    return re.compile(f"{_EDGE_BEFORE}(?:{alternatives}){_EDGE_AFTER}")


def name_regex(name: str) -> str:
    """Regex for one client name: words joined by any of space, `-`, `_`, or nothing."""
    folded = name.lower().translate(_APOSTROPHES).replace("&", " & ")
    words = [w for w in re.split(r"[\s_-]+", folded) if w]
    parts = ["(?:and|&)" if w in ("and", "&") else re.escape(w) for w in words]
    return _WORD_JOIN.join(parts)


def client_name_pattern(names: frozenset[str]) -> re.Pattern[str]:
    regexes = sorted({name_regex(n) for n in names}, key=len, reverse=True)
    return re.compile(f"{_EDGE_BEFORE}(?:{'|'.join(regexes)}){_EDGE_AFTER}")


# ----------------------------------------------------------------------------- scanner


def excepted_nodes(tree: ast.AST, names: frozenset[str]) -> set[int]:
    """ids of all nodes inside the value of a module-level assignment to one of `names`."""
    skipped: set[int] = set()
    if not names or not isinstance(tree, ast.Module):
        return skipped
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets, value = [statement.target], statement.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id in names for t in targets):
            skipped.update(id(node) for node in ast.walk(value))
    return skipped


def string_literals(tree: ast.AST, skipped: set[int] | None = None) -> list[tuple[int, str]]:
    """(line, text) of every str or bytes constant, including docstrings and f-string parts."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if skipped and id(node) in skipped:
            continue
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                found.append((node.lineno, node.value))
            elif isinstance(node.value, bytes):
                found.append((node.lineno, node.value.decode("latin-1")))
    return found


def scan_source(
    source: str,
    path: str,
    case_re: re.Pattern[str],
    client_re: re.Pattern[str],
) -> list[Hit]:
    hits: list[Hit] = []
    for number, line in enumerate(source.lower().splitlines(), start=1):
        for match in case_re.finditer(line):
            hits.append(Hit(path, number, "case_id", match.group(0)))
    tree = ast.parse(source, filename=path)
    skipped = excepted_nodes(tree, CLIENT_NAME_EXCEPTIONS.get(path, frozenset()))
    for number, text in string_literals(tree, skipped):
        folded = text.lower().translate(_APOSTROPHES)
        for match in client_re.finditer(folded):
            hits.append(Hit(path, number, "client name in string literal", match.group(0)))
    return sorted(set(hits))


@pytest.fixture(scope="module")
def case_ids() -> frozenset[str]:
    return load_case_ids(DATASET)


@pytest.fixture(scope="module")
def client_names() -> frozenset[str]:
    return load_client_names(DATASET)


@pytest.fixture(scope="module")
def case_re(case_ids: frozenset[str]) -> re.Pattern[str]:
    return case_id_pattern(case_ids)


@pytest.fixture(scope="module")
def client_re(client_names: frozenset[str]) -> re.Pattern[str]:
    return client_name_pattern(client_names)


# ----------------------------------------------------------------------------- the real scan


def test_src_has_no_case_id_or_client_name(
    case_re: re.Pattern[str], client_re: re.Pattern[str]
) -> None:
    files = sorted(SRC.rglob("*.py"))
    assert files, f"no .py files found under {SRC}"
    hits: list[Hit] = []
    for path in files:
        source = path.read_text(encoding="utf-8")
        hits.extend(scan_source(source, path.relative_to(CODE_ROOT).as_posix(), case_re, client_re))
    report = "\n".join(f"{h.path}:{h.line}: {h.kind} {h.value!r}" for h in hits)
    assert not hits, f"hard-coded Dataset values found in src/:\n{report}"


# ----------------------------------------------------------------------------- self-tests


def test_scanner_reports_real_case_id_and_client_name(
    case_ids: frozenset[str],
    client_names: frozenset[str],
    case_re: re.Pattern[str],
    client_re: re.Pattern[str],
) -> None:
    case_id = sorted(case_ids)[0]
    name = sorted(client_names)[0]
    source = (
        f"# example {case_id} in a comment\n"
        f"WHO = {name.upper()!r}\n"
        f"LABEL = f{'for {x} ' + name + '.md'!r}\n"
        f"KEY = 'my_{case_id}'\n"
    )
    hits = scan_source(source, "synthetic.py", case_re, client_re)
    assert Hit("synthetic.py", 1, "case_id", case_id.lower()) in hits
    assert Hit("synthetic.py", 4, "case_id", case_id.lower()) in hits
    client_lines = {h.line for h in hits if h.kind != "case_id"}
    assert client_lines == {2, 3}


def test_scanner_reports_multi_word_variants_of_real_names(
    client_names: frozenset[str], client_re: re.Pattern[str]
) -> None:
    multi = sorted(n for n in client_names if re.search(r"[\s_-]", n))
    assert multi, "expected at least one multi-word client name in the briefs"
    for name in multi:
        words = [w for w in re.split(r"[\s_-]+", name) if w]
        for joiner in (" ", "-", "_", ""):
            variant = joiner.join(words).title()
            hits = scan_source(f"X = {variant!r}\n", "v.py", re.compile("(?!)"), client_re)
            assert hits, f"variant {variant!r} of {name!r} not reported"


def test_name_regex_treats_and_and_ampersand_alike() -> None:
    pattern = client_name_pattern(frozenset({"Acme & Widget Co", "zeta-and-eta"}))
    positives = ("acme and widget co", "ACME&WIDGET-CO", "Zeta & Eta", "zeta_and_eta", "zetaandeta")
    for text in positives:
        assert pattern.search(text.lower()), text
    for text in ("acme widget co", "zetaeta", "zeta and etax"):
        assert not pattern.search(text.lower()), text


def test_scanner_ignores_identifiers_comments_and_longer_ids(
    case_ids: frozenset[str],
    client_names: frozenset[str],
    case_re: re.Pattern[str],
    client_re: re.Pattern[str],
) -> None:
    stem = next(n for n in sorted(client_names) if n.isidentifier())
    longer = next(
        f"{i}{d}" for i in sorted(case_ids) for d in "0123456789" if f"{i}{d}" not in case_ids
    )
    source = (
        f"{stem} = conn.{stem}()\n"
        f"# the {stem} is closed below\n"
        f"def {stem}_helper({stem}: int) -> int:\n"
        f"    return {stem}\n"
        f"ID = {longer!r}\n"
        f"OTHER = 'show{sorted(case_ids)[0]}'\n"
        f"TEXT = '{stem}s{stem}'\n"
    )
    assert scan_source(source, "negative.py", case_re, client_re) == []


def test_stop_word_exception_is_narrow(
    case_ids: frozenset[str],
    client_names: frozenset[str],
    case_re: re.Pattern[str],
    client_re: re.Pattern[str],
) -> None:
    ((excepted_path, excepted_names),) = CLIENT_NAME_EXCEPTIONS.items()
    (table,) = excepted_names
    name = sorted(client_names)[0]
    case_id = sorted(case_ids)[0]
    source = (
        f"{table}: dict[str, str] = {{'xx': {name + ' ' + case_id!r}}}\n"
        f"OTHER = {name!r}\n"
    )
    hits = scan_source(source, excepted_path, case_re, client_re)
    assert {(h.line, h.kind) for h in hits} == {
        (1, "case_id"),
        (2, "client name in string literal"),
    }
    elsewhere = scan_source(source, "src/adpilot/other.py", case_re, client_re)
    assert (1, "client name in string literal") in {(h.line, h.kind) for h in elsewhere}


def test_missing_dataset_fails_not_skips(tmp_path: Path) -> None:
    with pytest.raises(pytest.fail.Exception):
        load_case_ids(tmp_path)
    with pytest.raises(pytest.fail.Exception):
        load_client_names(tmp_path)
