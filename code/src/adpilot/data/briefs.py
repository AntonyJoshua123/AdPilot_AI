"""Reader for the markdown files in ``campaign_briefs/``.

The files are named by brand, not by campaign, so a brief is found by the line that names
the campaign ID, for example ``- **Campaign ID** `campaign_30``` (backticks optional).
"""

from __future__ import annotations

import re
from pathlib import Path

from adpilot.domain.inputs import Brief, DataValidationError, parse_row

TABLE = "campaign_briefs"

_BULLET = re.compile(r"\s*[-*]\s+\*\*(?P<label>[^*]+?)\*\*\s*:?\s*(?P<value>.*?)\s*")
_HEADING = re.compile(r"(?P<marks>#{1,6})\s+(?P<text>.*?)\s*")

_CAMPAIGN_ID = "Campaign ID"
_ABOUT_HEADING = "What the campaign is about"
_LABELS = {
    "primary_metric": "Primary metric",
    "qualifying_outcome": "Qualifying outcome",
    "total_budget_text": "Total budget",
    "testing_allowance_text": "Testing allowance",
    "decision_deadline_text": "Decision deadline",
}


def _bullets(text: str) -> list[tuple[str, str]]:
    """Every ``- **Label** value`` line as ``(label, value)``."""
    found: list[tuple[str, str]] = []
    for line in text.splitlines():
        match = _BULLET.fullmatch(line)
        if match:
            found.append((match["label"].strip(), match["value"]))
    return found


def _campaign_ids(text: str) -> list[str]:
    """The campaign IDs named on ``Campaign ID`` lines, with backticks removed."""
    return [value.strip("`").strip() for label, value in _bullets(text) if label == _CAMPAIGN_ID]


def parse_brief(text: str, file_name: str) -> Brief:
    """Parse one brief file into a ``Brief``; a missing part raises ``DataValidationError``."""
    ids = _campaign_ids(text)
    if len(ids) != 1:
        raise DataValidationError(
            TABLE, file_name, "campaign_id", f"expected 1 Campaign ID line, found {len(ids)}"
        )

    row: dict[str, object] = {"campaign_id": ids[0], "file_name": file_name, "raw_markdown": text}
    bullets = _bullets(text)
    for field, label in _LABELS.items():
        values = [value for found, value in bullets if found == label]
        if len(values) != 1:
            raise DataValidationError(
                TABLE, file_name, field, f"expected 1 '{label}' line, found {len(values)}"
            )
        row[field] = values[0]

    title: str | None = None
    about_lines: list[str] = []
    in_about = False
    for line in text.splitlines():
        heading = _HEADING.fullmatch(line)
        if heading:
            if title is None and len(heading["marks"]) == 1:
                title = heading["text"]
            in_about = heading["text"] == _ABOUT_HEADING
        elif in_about and line.strip():
            about_lines.append(line.strip())
    if title is None:
        raise DataValidationError(TABLE, file_name, "title", "no '# ' title line")
    if not about_lines:
        raise DataValidationError(TABLE, file_name, "about", f"no '{_ABOUT_HEADING}' text")
    row["title"] = title
    row["about"] = "\n".join(about_lines)
    return parse_row(Brief, row, table=TABLE, row_id=file_name)


class BriefReader:
    """Reads the ``.md`` files of one ``campaign_briefs/`` directory, read-only."""

    def __init__(self, briefs_dir: Path) -> None:
        if not briefs_dir.is_dir():
            raise FileNotFoundError(f"{TABLE}: directory not found: {briefs_dir}")
        self.briefs_dir = briefs_dir

    def _files(self) -> list[tuple[Path, str]]:
        paths = sorted(self.briefs_dir.glob("*.md"), key=lambda path: path.name)
        return [(path, path.read_text(encoding="utf-8-sig")) for path in paths]

    def all(self) -> list[Brief]:
        """Every brief, in file-name order."""
        return [parse_brief(text, path.name) for path, text in self._files()]

    def for_campaign(self, campaign_id: str) -> Brief:
        """The one brief whose Campaign ID line names ``campaign_id`` (exact match)."""
        matches = [
            (path, text) for path, text in self._files() if campaign_id in _campaign_ids(text)
        ]
        if not matches:
            raise DataValidationError(
                TABLE, campaign_id, "campaign_id", "no brief file names this campaign ID"
            )
        if len(matches) > 1:
            names = ", ".join(path.name for path, _ in matches)
            raise DataValidationError(
                TABLE, campaign_id, "campaign_id", f"several brief files name it: {names}"
            )
        path, text = matches[0]
        return parse_brief(text, path.name)
