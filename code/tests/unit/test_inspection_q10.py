"""Tests for the throwaway --q10 analysis: budget arithmetic and the section-keeping writer."""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path

from adpilot import inspection

D = Decimal


def test_affordability_room_when_test_fits() -> None:
    result = inspection.compute_affordability(D(150), [D(90)], D(25))
    assert result.available == D(60)
    assert result.cost == D(50)
    assert result.fits is True
    assert (result.shortfall, result.room) == (D(0), D(10))


def test_affordability_shortfall_with_fee() -> None:
    result = inspection.compute_affordability(D(150), [D(60), D(60)], D(10), arms=3, fee=D(6))
    assert result.available == D(30)
    assert result.cost == D(36)
    assert result.fits is False
    assert (result.shortfall, result.room) == (D(6), D(0))


def test_affordability_without_rollout_uses_whole_budget() -> None:
    result = inspection.compute_affordability(D(40), [], D(20))
    assert (result.available, result.cost, result.fits) == (D(40), D(40), True)


def test_extract_price_terms_reads_per_arm_price_and_fee() -> None:
    text = "It requires at least $27 of media per arm plus a one-time $6 setup fee."
    assert inspection.extract_price_terms(text) == (D(27), D(6))
    assert inspection.extract_price_terms("an experiment at $25 of media for each arm.") == (
        D(25),
        None,
    )
    assert inspection.extract_price_terms("against the $25-per-arm minimum") == (D(25), None)
    assert inspection.extract_price_terms("Split the $180 across cities.") == (None, None)


def test_sections_are_kept_when_the_other_section_is_rewritten(tmp_path: Path) -> None:
    path = tmp_path / "docs" / "q10_caps.txt"
    inspection.write_section(path, inspection.CAPS_SECTION, ["caps line 1", "caps line 2"])
    inspection.write_section(path, inspection.Q10_SECTION, ["q10 first"])
    text = inspection.write_section(path, inspection.Q10_SECTION, ["q10 second"])
    assert text == path.read_text(encoding="utf-8")
    assert text == "== Q10 ==\nq10 second\n\n== CAPS ==\ncaps line 1\ncaps line 2\n"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw


def test_rewriting_caps_keeps_q10(tmp_path: Path) -> None:
    path = tmp_path / "q10_caps.txt"
    inspection.write_section(path, inspection.Q10_SECTION, ["q10 body"])
    inspection.write_section(path, inspection.CAPS_SECTION, ["caps v1"])
    inspection.write_section(path, inspection.CAPS_SECTION, ["caps v2"])
    sections = inspection.parse_sections(path.read_text(encoding="utf-8"))
    assert sections == {"Q10": ["q10 body"], "CAPS": ["caps v2"]}


def _write_csv(path: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def test_run_q10_on_small_dataset(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    question = "Run a test at $25 of media per arm after booking the rollout. Say what is left."
    request = {
        "case_id": "case_900",
        "campaign_id": "campaign_x",
        "question": question,
        "as_of": "2026-01-01",
        "decision_deadline": "2026-01-04",
        "budget_usd": "150",
    }
    _write_csv(dataset / "sample_marketing_requests.csv", list(request), [request])
    scored = {**request, "case_id": "case_1"}
    _write_csv(dataset / "marketing_requests.csv", list(request), [scored])
    comparison = {
        "status": "proposed",
        "arms": ["A", "B"],
        "estimated_cost_usd": 50,
        "available_for_test_usd": 30,
        "fits_budget": False,
    }
    gold = {
        "case_id": "case_900",
        "allocations_json": json.dumps([{"allocation_usd": 120}]),
        "unallocated_budget_usd": "30",
        "comparisons_json": json.dumps([comparison]),
        "rationale": "Defer the test.",
    }
    _write_csv(dataset / "sample_output.csv", list(gold), [gold])
    root = tmp_path / "code"
    (root / "docs" / "inspection").mkdir(parents=True)
    # `dataset_dir` looks for the dataset folder next to the project root.
    assert inspection.dataset_dir(root) == root.parent / "dataset"

    text, conclusion = inspection.run_q10(root)

    assert conclusion.startswith("YES")
    assert "case_900: 30 available against a test cost of 50" in conclusion
    assert text.startswith("== Q10 ==\n")
    assert "shortfall 20, room 0" in text
    assert (root / inspection.Q10_CAPS_FILE).is_file()
