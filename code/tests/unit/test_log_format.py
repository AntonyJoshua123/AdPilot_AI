"""Checks the format of the append-only development transcript `log.txt`.

The format rules come from the "Development transcript" section of the top-level
`AGENTS.md` (Requirements 1.18 and 25.8): UTF-8 with LF line endings, a SESSION START
entry, and for every turn entry the four labels in order with real content and no
leftover template placeholders.

The checker is split into plain functions that return a list of problems, so the same
rules are run on the real `log.txt` and on small bad samples that must be rejected.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

LOG_PATH = Path(__file__).resolve().parents[3] / "log.txt"

LABELS = ("User Prompt:", "Agent Response Summary:", "Actions:", "Context:")

# Session fields that AGENTS.md lists besides tool= and model=. An unavailable model= is
# allowed (AGENTS.md says to note it and leave the placeholder out), so it is not required.
SESSION_FIELDS = ("tool=", "Repo Root:", "Branch:", "Worktree:")

HEADER_RE = re.compile(r"^## (?P<stamp>\S+) (?P<title>\S.*)$")

# Template placeholders from AGENTS.md that must never survive in the log.
PLACEHOLDER_RE = re.compile(
    r"<ISO-8601 timestamp>|\[ISO-8601 timestamp\]|<coding harness>|<runtime model identifier>"
    r"|<short title>|<submission checkout>|<working branch>|<worktree path or main>"
    r"|<parent agent, if any>|<actual request|<what you did|<relevant "
)


def check_bytes(raw: bytes) -> list[str]:
    """Encoding rules: UTF-8, no BOM, no CR, a single trailing LF."""
    problems: list[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        problems.append("file starts with a UTF-8 BOM")
    if b"\r" in raw:
        problems.append("file contains CR characters")
    if not raw.strip():
        problems.append("file is empty")
    elif not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
        problems.append("file must end with exactly one LF")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        problems.append(f"file is not valid UTF-8: {exc}")
    return problems


def split_entries(text: str) -> list[tuple[str, str, list[str]]]:
    """Split the log into (timestamp, title, body lines) entries at `## ` headers."""
    entries: list[tuple[str, str, list[str]]] = []
    for line in text.split("\n"):
        if line.startswith("## "):
            match = HEADER_RE.match(line)
            if match is None:
                entries.append(("", line, []))
            else:
                entries.append((match["stamp"], match["title"], []))
        elif entries:
            entries[-1][2].append(line)
    return entries


def valid_timestamp(stamp: str) -> bool:
    inner = stamp[1:-1] if stamp.startswith("[") and stamp.endswith("]") else stamp
    if "T" not in inner:
        return False
    try:
        datetime.fromisoformat(inner)
    except ValueError:
        return False
    return True


def check_turn_entry(title: str, body: list[str]) -> list[str]:
    """The four labels, each alone on a line, in order, each followed by real content."""
    problems: list[str] = []
    positions: list[int] = []
    for label in LABELS:
        found = [i for i, line in enumerate(body) if line.strip() == label]
        if len(found) != 1:
            problems.append(f"entry '{title}': label '{label}' appears {len(found)} times")
            return problems
        positions.append(found[0])
    if positions != sorted(positions):
        problems.append(f"entry '{title}': labels are not in the order {LABELS}")
        return problems
    ends = [*positions[1:], len(body)]
    for label, start, end in zip(LABELS, positions, ends, strict=True):
        if not any(line.strip() for line in body[start + 1 : end]):
            problems.append(f"entry '{title}': no content after '{label}'")
    return problems


def check_log_text(text: str) -> list[str]:
    problems: list[str] = []
    match = PLACEHOLDER_RE.search(text)
    if match:
        problems.append(f"template placeholder left in the log: {match.group(0)!r}")
    entries = split_entries(text)
    if not entries:
        return [*problems, "no entries found"]
    sessions = [e for e in entries if e[1].strip() == "SESSION START"]
    turns = [e for e in entries if e[1].strip() != "SESSION START"]
    if not sessions:
        problems.append("no SESSION START entry")
    if not turns:
        problems.append("no turn entry")
    for stamp, title, _body in entries:
        if not stamp:
            problems.append(f"entry header '{title}' does not match '## <timestamp> <title>'")
        elif not valid_timestamp(stamp):
            problems.append(f"entry '{title}': timestamp '{stamp}' is not ISO-8601 date and time")
    for _stamp, _title, body in sessions:
        for field in SESSION_FIELDS:
            if not any(line.startswith(field) for line in body):
                problems.append(f"SESSION START entry lacks a '{field}' line")
    for _stamp, title, body in turns:
        problems.extend(check_turn_entry(title, body))
    return problems


GOOD_TURN = (
    "## 2026-12-17T12:00:00+05:30 A turn\n\nUser Prompt:\ndo it\n\n"
    "Agent Response Summary:\ndone\n\nActions:\n- did it\n\nContext:\ntool=x\n"
)
GOOD_SESSION = (
    "## 2026-12-17T11:00:00Z SESSION START\n\ntool=x\nRepo Root: r\nBranch: main\n"
    "Worktree: main\n\n"
)


def test_real_log_bytes_are_utf8_lf_without_bom() -> None:
    assert LOG_PATH.is_file(), f"{LOG_PATH} does not exist"
    assert check_bytes(LOG_PATH.read_bytes()) == []


def test_real_log_has_session_start_and_well_formed_turns() -> None:
    text = LOG_PATH.read_text(encoding="utf-8")
    assert check_log_text(text) == []


def test_real_log_has_one_session_start_and_at_least_one_turn() -> None:
    entries = split_entries(LOG_PATH.read_text(encoding="utf-8"))
    titles = [title.strip() for _stamp, title, _body in entries]
    assert titles.count("SESSION START") >= 1
    assert len(titles) > titles.count("SESSION START")


def test_good_sample_is_accepted() -> None:
    assert check_bytes((GOOD_SESSION + GOOD_TURN).encode("utf-8")) == []
    assert check_log_text(GOOD_SESSION + GOOD_TURN) == []


def test_cr_bom_and_missing_trailing_lf_are_rejected() -> None:
    good = (GOOD_SESSION + GOOD_TURN).encode("utf-8")
    assert check_bytes(good.replace(b"\n", b"\r\n"))
    assert check_bytes(b"\xef\xbb\xbf" + good)
    assert check_bytes(good.rstrip(b"\n"))
    assert check_bytes(b"\xff\xfe" + good)


def test_missing_session_start_is_rejected() -> None:
    assert any("SESSION START" in p for p in check_log_text(GOOD_TURN))


def test_missing_or_misordered_label_is_rejected() -> None:
    no_context = GOOD_TURN.replace("Context:\ntool=x\n", "")
    assert check_log_text(GOOD_SESSION + no_context)
    swapped = GOOD_TURN.replace("Actions:", "TMP").replace("Context:", "Actions:")
    swapped = swapped.replace("TMP", "Context:")
    assert check_log_text(GOOD_SESSION + swapped)


def test_empty_section_is_rejected() -> None:
    empty = GOOD_TURN.replace("Actions:\n- did it\n", "Actions:\n")
    assert any("no content" in p for p in check_log_text(GOOD_SESSION + empty))


def test_leftover_placeholders_are_rejected() -> None:
    for placeholder in ("<ISO-8601 timestamp>", "<coding harness>", "<short title>"):
        assert check_log_text(GOOD_SESSION + GOOD_TURN + placeholder + "\n")
    bad_header = GOOD_TURN.replace("2026-12-17T12:00:00+05:30", "[ISO-8601 timestamp]")
    assert check_log_text(GOOD_SESSION + bad_header)


def test_date_only_timestamp_is_rejected() -> None:
    assert check_log_text(GOOD_SESSION + GOOD_TURN.replace("T12:00:00+05:30", ""))
