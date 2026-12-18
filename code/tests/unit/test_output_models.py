"""Unit tests for the output models (task 2.6; Requirements 3.6, 3.7, 3.8).

Every model is checked with small hand-built examples. One test reads the first data row of
``dataset/sample_output.csv`` read-only and parses it into a PlanRow; the full 37-row round
trip is task 2.11.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from adpilot.domain.outputs import (
    OUTPUT_COLUMNS,
    Allocation,
    AnalyzedComparison,
    Comparison,
    CreativeRecommendation,
    DecisionMetric,
    EvidenceRef,
    PlanRow,
    PrimaryMetric,
    ProposedComparison,
    SecondaryMetric,
)

# tests/unit/<this file> -> code/ -> repository root -> dataset/
GOLD_CSV = Path(__file__).resolve().parents[3] / "dataset" / "sample_output.csv"

COMPARISON: TypeAdapter[AnalyzedComparison | ProposedComparison] = TypeAdapter(Comparison)


def primary(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "cost_per_outcome",
        "value": Decimal("9.0"),
        "unit": "USD",
        "status": "confirmed",
    }
    data.update(overrides)
    return data


def secondary(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "synthetic_rate",
        "value": Decimal("4.0"),
        "unit": "percent",
        "status": "confirmed",
        "operator": "<=",
        "limit": 10,
        "meets_limit": True,
    }
    data.update(overrides)
    return data


def decision_metric(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "ad_variant_id": "ad_901",
        "scope": {"scope_id": "scope_901"},
        "primary": primary(),
        "secondary": secondary(),
    }
    data.update(overrides)
    return data


def analyzed(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "status": "analyzed",
        "comparison_id": "ab-test_901",
        "arms": ["arm_901", "arm_902"],
        "varied": ["video versus text"],
        "held_fixed": ["copy", "audience"],
        "finding": "Video was cheaper but missed the limit.",
    }
    data.update(overrides)
    return data


def proposed(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "status": "proposed",
        "comparison_id": None,
        "arms": ["current opening", "new opening"],
        "varied": ["opening scene"],
        "held_fixed": ["audience", "copy"],
        "decision_rule": "Switch if cost per outcome falls and the limit holds.",
    }
    data.update(overrides)
    return data


def csv_row(**overrides: str) -> dict[str, str]:
    row = {
        "case_id": "case_9001",
        "allocations_json": json.dumps(
            [{"ad_variant_id": "ad_901", "scope": {"scope_id": "scope_901"}, "allocation_usd": 55}]
        ),
        "unallocated_budget_usd": "15",
        "decision_metrics_json": json.dumps(
            [
                {
                    "ad_variant_id": "ad_901",
                    "scope": {"scope_id": "scope_901"},
                    "spend_usd": 72.0,
                    "qualifying_outcomes": 8,
                    "primary": {
                        "name": "cost_per_outcome",
                        "value": 5.125,
                        "unit": "USD",
                        "status": "confirmed",
                    },
                    "secondary": {
                        "name": "synthetic_rate",
                        "value": None,
                        "unit": "percent",
                        "status": "pending",
                        "operator": "<=",
                        "limit": 10.0,
                        "meets_limit": None,
                    },
                }
            ]
        ),
        "creative_recommendations_json": "[]",
        "comparisons_json": json.dumps([proposed()]),
        "evidence_refs_json": json.dumps([{"source_id": "delivery_901", "detail": "Spend."}]),
        "rationale": "Fund the passing ad.",
    }
    row.update(overrides)
    return row


# --------------------------------------------------------------------------- allocation


def test_allocation_keeps_decimal_exact() -> None:
    allocation = Allocation.model_validate(
        {
            "ad_variant_id": "ad_901",
            "scope": {"scope_id": "scope_901"},
            "allocation_usd": Decimal("55.125"),
        }
    )
    assert allocation.allocation_usd == Decimal("55.125")
    assert allocation.scope.scope_id == "scope_901"


@pytest.mark.parametrize(
    "change",
    [
        {"allocation_usd": -1},
        {"allocation_usd": True},
        {"scope": {"scope_id": "scope_901", "kind": "client"}},
        {"extra": 1},
    ],
)
def test_allocation_rejects_bad_values_and_unknown_keys(change: dict[str, Any]) -> None:
    data: dict[str, Any] = {
        "ad_variant_id": "ad_901",
        "scope": {"scope_id": "scope_901"},
        "allocation_usd": 55,
    }
    data.update(change)
    with pytest.raises(ValidationError):
        Allocation.model_validate(data)


def test_models_are_frozen() -> None:
    allocation = Allocation.model_validate(
        {"ad_variant_id": "ad_901", "scope": {"scope_id": "scope_901"}, "allocation_usd": 1}
    )
    with pytest.raises(ValidationError):
        allocation.allocation_usd = Decimal(2)  # type: ignore[misc]


# --------------------------------------------------------------------------- primary metric


@pytest.mark.parametrize("status", ["confirmed", "partial_window", "projected"])
def test_primary_with_value_is_valid(status: str) -> None:
    metric = PrimaryMetric.model_validate(primary(status=status))
    assert metric.value == Decimal("9.0")


@pytest.mark.parametrize("status", ["pending", "unavailable"])
def test_primary_without_value_status_needs_null_value(status: str) -> None:
    assert PrimaryMetric.model_validate(primary(status=status, value=None)).value is None
    with pytest.raises(ValidationError, match="value null"):
        PrimaryMetric.model_validate(primary(status=status))


def test_confirmed_primary_needs_a_value() -> None:
    with pytest.raises(ValidationError, match="must have a value"):
        PrimaryMetric.model_validate(primary(value=None))


def test_measured_zero_is_kept() -> None:
    assert PrimaryMetric.model_validate(primary(value=0)).value == Decimal(0)


def test_unknown_status_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PrimaryMetric.model_validate(primary(status="settled"))


# --------------------------------------------------------------------------- secondary metric


@pytest.mark.parametrize("status", ["pending", "unavailable"])
def test_secondary_without_value_status_needs_null_value_and_meets_limit(status: str) -> None:
    metric = SecondaryMetric.model_validate(secondary(status=status, value=None, meets_limit=None))
    assert metric.value is None and metric.meets_limit is None
    with pytest.raises(ValidationError, match="value null"):
        SecondaryMetric.model_validate(secondary(status=status, meets_limit=None))
    with pytest.raises(ValidationError, match="meets_limit null"):
        SecondaryMetric.model_validate(secondary(status=status, value=None, meets_limit=False))


def test_confirmed_secondary_needs_a_value() -> None:
    with pytest.raises(ValidationError, match="must have a value"):
        SecondaryMetric.model_validate(secondary(value=None))


def test_secondary_operator_must_be_known() -> None:
    with pytest.raises(ValidationError):
        SecondaryMetric.model_validate(secondary(operator="=="))


def test_secondary_counts_are_typed_and_checked() -> None:
    metric = SecondaryMetric.model_validate(secondary(numerator=1, denominator=20))
    assert (metric.numerator, metric.denominator) == (1, 20)
    with pytest.raises(ValidationError, match="denominator"):
        SecondaryMetric.model_validate(secondary(numerator=1))
    with pytest.raises(ValidationError, match="exceed"):
        SecondaryMetric.model_validate(secondary(numerator=21, denominator=20))


def test_secondary_dump_omits_absent_counts_but_keeps_nulls() -> None:
    metric = SecondaryMetric.model_validate(
        secondary(status="pending", value=None, meets_limit=None)
    )
    dumped = metric.model_dump()
    assert dumped["value"] is None and dumped["meets_limit"] is None
    assert "numerator" not in dumped and "denominator" not in dumped


# --------------------------------------------------------------------------- decision metric


def test_decision_metric_accepts_gold_extras() -> None:
    metric = DecisionMetric.model_validate(
        decision_metric(spend_usd=Decimal("72.0"), qualifying_outcomes=8)
    )
    assert metric.spend_usd == Decimal("72.0")
    assert metric.qualifying_outcomes == 8
    assert metric.model_dump()["spend_usd"] == Decimal("72.0")


def test_decision_metric_without_extras_dumps_without_them() -> None:
    dumped = DecisionMetric.model_validate(decision_metric()).model_dump()
    assert "spend_usd" not in dumped and "qualifying_outcomes" not in dumped


def test_decision_metric_rejects_unknown_key() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        DecisionMetric.model_validate(decision_metric(forecast=1))


# --------------------------------------------------------------------------- creative


def test_creative_accepts_null_ad_and_gold_extras() -> None:
    creative = CreativeRecommendation.model_validate(
        {
            "ad_variant_id": None,
            "element": "video opening",
            "reference": "00:03-00:04",
            "proposed_change": "Open with the product shot.",
            "reason": "The drop-off happens in the first seconds.",
            "source_id": "video-segment_901",
        }
    )
    dumped = creative.model_dump()
    assert dumped["ad_variant_id"] is None
    assert dumped["reason"] == "The drop-off happens in the first seconds."
    assert dumped["source_id"] == "video-segment_901"


def test_creative_optional_keys_stay_absent() -> None:
    data = {"ad_variant_id": "ad_901", "element": "primary copy", "proposed_change": "Keep it."}
    dumped = CreativeRecommendation.model_validate(data).model_dump()
    assert dumped == data


def test_creative_requires_the_ad_key_and_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        CreativeRecommendation.model_validate({"element": "copy", "proposed_change": "Keep."})
    with pytest.raises(ValidationError, match="Extra inputs"):
        CreativeRecommendation.model_validate(
            {"ad_variant_id": None, "element": "c", "proposed_change": "p", "score": 1}
        )


# --------------------------------------------------------------------------- comparisons


def test_comparison_union_selects_each_branch() -> None:
    assert isinstance(COMPARISON.validate_python(analyzed()), AnalyzedComparison)
    proposal = COMPARISON.validate_python(
        proposed(
            estimated_cost_usd=120,
            available_for_test_usd=Decimal("80.50"),
            fits_budget=False,
            fits_deadline=True,
        )
    )
    assert isinstance(proposal, ProposedComparison)
    assert proposal.available_for_test_usd == Decimal("80.50")
    assert proposal.fits_budget is False and proposal.fits_deadline is True


def test_proposed_dump_writes_null_comparison_id_and_omits_absent_feasibility() -> None:
    dumped = COMPARISON.validate_python(proposed()).model_dump()
    assert dumped == proposed()


@pytest.mark.parametrize(
    "data",
    [
        {k: v for k, v in analyzed().items() if k != "comparison_id"},
        analyzed(comparison_id=None),
        analyzed(comparison_id=""),
        {k: v for k, v in analyzed().items() if k != "finding"},
        analyzed(finding=""),
        analyzed(decision_rule="Switch."),
    ],
)
def test_analyzed_comparison_failures(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        COMPARISON.validate_python(data)


@pytest.mark.parametrize(
    "data",
    [
        proposed(comparison_id="ab-test_901"),
        {k: v for k, v in proposed().items() if k != "comparison_id"},
        {k: v for k, v in proposed().items() if k != "decision_rule"},
        proposed(decision_rule=""),
        proposed(finding="Done."),
        proposed(estimated_cost_usd=-5),
    ],
)
def test_proposed_comparison_failures(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        COMPARISON.validate_python(data)


def test_unknown_comparison_status_is_rejected() -> None:
    with pytest.raises(ValidationError, match="union_tag_invalid|does not match any"):
        COMPARISON.validate_python(analyzed(status="planned"))


# --------------------------------------------------------------------------- evidence ref


def test_evidence_ref() -> None:
    ref = EvidenceRef.model_validate({"source_id": "delivery_901", "detail": "Spend $72."})
    assert ref.model_dump() == {"source_id": "delivery_901", "detail": "Spend $72."}
    with pytest.raises(ValidationError):
        EvidenceRef.model_validate({"source_id": "delivery_901", "detail": "x", "note": "y"})


# --------------------------------------------------------------------------- plan row


def test_plan_row_from_csv_row_parses_every_column() -> None:
    row = PlanRow.from_csv_row(csv_row())
    assert row.case_id == "case_9001"
    assert row.unallocated_budget_usd == Decimal(15)
    assert row.allocations[0].allocation_usd == Decimal(55)
    metric = row.decision_metrics[0]
    assert metric.spend_usd == Decimal("72.0")
    assert metric.primary.value == Decimal("5.125")  # exact, never rounded here
    assert metric.secondary.status == "pending" and metric.secondary.value is None
    assert isinstance(row.comparisons[0], ProposedComparison)
    assert row.creative_recommendations == []


def test_plan_row_to_columns_is_neutral_and_matches_input() -> None:
    source = csv_row()
    columns = PlanRow.from_csv_row(source).to_columns()
    assert tuple(columns) == OUTPUT_COLUMNS
    assert columns["unallocated_budget_usd"] == Decimal(15)
    assert columns["decision_metrics_json"][0]["primary"]["value"] == Decimal("5.125")
    for column in OUTPUT_COLUMNS:
        if column.endswith("_json"):
            assert columns[column] == json.loads(source[column], parse_float=Decimal)
        else:
            assert str(columns[column]) == source[column]


def test_plan_row_rejects_wrong_columns() -> None:
    row = csv_row()
    del row["rationale"]
    with pytest.raises(ValueError, match="missing \\['rationale'\\]"):
        PlanRow.from_csv_row(row)
    with pytest.raises(ValueError, match="unexpected \\['extra'\\]"):
        PlanRow.from_csv_row({**csv_row(), "extra": ""})


def test_plan_row_names_the_column_with_bad_json() -> None:
    with pytest.raises(ValueError, match="comparisons_json: invalid JSON"):
        PlanRow.from_csv_row(csv_row(comparisons_json="[{"))


@pytest.mark.parametrize("budget", ["", "-1", "abc"])
def test_plan_row_rejects_bad_unallocated_budget(budget: str) -> None:
    with pytest.raises(ValidationError):
        PlanRow.from_csv_row(csv_row(unallocated_budget_usd=budget))


def test_first_gold_row_parses() -> None:
    with GOLD_CSV.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == OUTPUT_COLUMNS
        first = next(reader)
    row = PlanRow.from_csv_row(first)
    assert row.case_id == first["case_id"]
    assert len(row.allocations) == len(json.loads(first["allocations_json"]))
    assert len(row.decision_metrics) == len(json.loads(first["decision_metrics_json"]))
    assert len(row.comparisons) == len(json.loads(first["comparisons_json"]))
    assert len(row.evidence_refs) == len(json.loads(first["evidence_refs_json"]))
