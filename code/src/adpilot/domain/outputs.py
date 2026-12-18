"""Output models for one row of ``output.csv`` (the published contract).

The contract is ``dataset/output_json.md`` and the "Required Output" section of the problem
statement. Every key the 37 Gold_Set rows use has an explicit typed field here, including the
extras the contract example does not show: ``spend_usd`` and ``qualifying_outcomes`` on a
decision metric, ``numerator`` and ``denominator`` on a secondary metric, ``reason`` and
``source_id`` on a creative recommendation, and ``estimated_cost_usd``,
``available_for_test_usd``, ``fits_budget`` and ``fits_deadline`` on a proposed comparison.

Extra keys: every model forbids unknown keys. All Gold_Set keys are typed, and the only
producer of these models is AdPilot's own Assembler, so an unknown key is a bug, not data.
The contract lets a plan add forecast, uncertainty, or test feasibility fields "when the
request calls for them"; a milestone that needs such a field adds it here as a typed field.

Rules shared by every model:

- Money and metric values are exact ``Decimal`` values. The models never round; rounding
  happens only when the CSV writer formats a value (the shared Rounding_Helper).
- Models are strict, frozen, and reject unknown keys, like the input models.
- Optional fields (those with a ``None`` default) are left out of a dump when they are
  ``None``, so a key that was absent stays absent. Required nullable fields (``value``,
  ``meets_limit``, a creative's ``ad_variant_id``, a proposed comparison's ``comparison_id``)
  are always written, as ``null`` when ``None``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from functools import cache
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)
from pydantic_core import PydanticCustomError

from adpilot.domain.inputs import Money, NonNegInt, NonNegMoney, Operator

MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
"""Status of a decision metric, as defined by the output contract."""

NO_VALUE_STATUSES: frozenset[str] = frozenset({"pending", "unavailable"})
"""Statuses that require a null ``value`` (and a null ``meets_limit`` on a secondary metric)."""

OUTPUT_COLUMNS: tuple[str, ...] = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)
"""The ``output.csv`` columns in contract order."""

JSON_COLUMNS: Mapping[str, str] = {
    "allocations_json": "allocations",
    "decision_metrics_json": "decision_metrics",
    "creative_recommendations_json": "creative_recommendations",
    "comparisons_json": "comparisons",
    "evidence_refs_json": "evidence_refs",
}
"""Each ``_json`` column and the PlanRow field that holds it."""

NonEmptyStr = Annotated[str, Field(min_length=1)]


def _rule_failed(field: str, message: str) -> PydanticCustomError:
    return PydanticCustomError("output_rule", message, {"field": field})


@cache
def _omittable_fields(model: type[BaseModel]) -> frozenset[str]:
    """Fields with a ``None`` default: left out of a dump when they are ``None``."""
    return frozenset(
        name
        for name, info in model.model_fields.items()
        if not info.is_required() and info.default is None
    )


class _OutputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    @model_serializer(mode="wrap")
    def _omit_absent_optionals(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name in _omittable_fields(type(self)):
            if name in data and data[name] is None:
                del data[name]
        return data


# --------------------------------------------------------------------------- allocations


class ScopeRef(_OutputModel):
    """``{"scope_id": ...}`` as used by allocations and decision metrics."""

    scope_id: str


class Allocation(_OutputModel):
    """One funded placement in ``allocations_json``."""

    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: NonNegMoney


# --------------------------------------------------------------------------- decision metrics


class PrimaryMetric(_OutputModel):
    """The metric to optimise. ``pending``/``unavailable`` need ``value`` null; ``confirmed``
    needs a value."""

    name: str
    value: Money | None
    unit: str
    status: MetricStatus

    @model_validator(mode="after")
    def _check_value_matches_status(self) -> Self:
        if self.status in NO_VALUE_STATUSES and self.value is not None:
            raise _rule_failed("value", f"a {self.status} metric must have value null")
        if self.status == "confirmed" and self.value is None:
            raise _rule_failed("value", "a confirmed metric must have a value")
        return self


class SecondaryMetric(PrimaryMetric):
    """The metric with a limit. ``pending``/``unavailable`` also need ``meets_limit`` null."""

    operator: Operator
    limit: Money
    meets_limit: bool | None
    numerator: NonNegInt | None = None
    denominator: NonNegInt | None = None

    @model_validator(mode="after")
    def _check_limit_and_counts(self) -> Self:
        if self.status in NO_VALUE_STATUSES and self.meets_limit is not None:
            raise _rule_failed("meets_limit", f"a {self.status} metric must have meets_limit null")
        if self.numerator is not None:
            if self.denominator is None:
                raise _rule_failed("denominator", "a numerator needs a denominator")
            if self.numerator > self.denominator:
                raise _rule_failed("numerator", "numerator must not exceed denominator")
        return self


class DecisionMetric(_OutputModel):
    """One entry of ``decision_metrics_json``. ``spend_usd`` and ``qualifying_outcomes`` are
    the Gold_Set extras."""

    ad_variant_id: str
    scope: ScopeRef
    spend_usd: NonNegMoney | None = None
    qualifying_outcomes: NonNegInt | None = None
    primary: PrimaryMetric
    secondary: SecondaryMetric


# --------------------------------------------------------------------------- creative


class CreativeRecommendation(_OutputModel):
    """One entry of ``creative_recommendations_json``. ``ad_variant_id`` is always written and
    is null for a new idea with no base variant. ``reason`` and ``source_id`` are the Gold_Set
    extras."""

    ad_variant_id: str | None
    element: str
    reference: str | None = None
    proposed_change: str
    reason: str | None = None
    source_id: str | None = None


# --------------------------------------------------------------------------- comparisons


class AnalyzedComparison(_OutputModel):
    """A completed test, cited by its recorded ``comparison_id``."""

    status: Literal["analyzed"]
    comparison_id: NonEmptyStr
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: NonEmptyStr


class ProposedComparison(_OutputModel):
    """A proposed test. ``comparison_id`` is always written as null; the feasibility fields
    appear only when the request gives prices or a result deadline."""

    status: Literal["proposed"]
    comparison_id: None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    estimated_cost_usd: NonNegMoney | None = None
    available_for_test_usd: Money | None = None
    fits_budget: bool | None = None
    fits_deadline: bool | None = None
    decision_rule: NonEmptyStr


Comparison = Annotated[AnalyzedComparison | ProposedComparison, Field(discriminator="status")]
"""One entry of ``comparisons_json``, discriminated on ``status``."""


# --------------------------------------------------------------------------- evidence and row


class EvidenceRef(_OutputModel):
    """One entry of ``evidence_refs_json``."""

    source_id: str
    detail: str


class PlanRow(_OutputModel):
    """One row of ``output.csv``. Field names drop the ``_json`` suffix of the columns."""

    case_id: str
    allocations: list[Allocation]
    unallocated_budget_usd: NonNegMoney
    decision_metrics: list[DecisionMetric]
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str

    @classmethod
    def from_csv_row(cls, row: Mapping[str, str]) -> PlanRow:
        """Build a PlanRow from one CSV row of strings keyed by the contract columns.

        Each ``_json`` cell is parsed with JSON floats as ``Decimal`` and JSON integers as
        ``int``, so no value passes through a binary float.
        """
        missing = [column for column in OUTPUT_COLUMNS if column not in row]
        unexpected = sorted(column for column in row if column not in OUTPUT_COLUMNS)
        if missing or unexpected:
            raise ValueError(
                f"output row columns differ from the contract: missing {missing}, "
                f"unexpected {unexpected}"
            )
        data: dict[str, Any] = {
            "case_id": row["case_id"],
            "unallocated_budget_usd": row["unallocated_budget_usd"],
            "rationale": row["rationale"],
        }
        for column, field in JSON_COLUMNS.items():
            try:
                data[field] = json.loads(row[column], parse_float=Decimal)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"case {row['case_id']!r}: column {column}: invalid JSON: {exc}"
                ) from exc
        return cls.model_validate(data)

    def to_columns(self) -> dict[str, Any]:
        """Each contract column as a plain Python value, in contract order.

        ``_json`` columns are lists of dicts; numbers stay exact ``Decimal`` (or ``int`` for
        counts). Formatting and rounding are left to the CSV writer.
        """
        dumped = self.model_dump(mode="python")
        columns: dict[str, Any] = {}
        for column in OUTPUT_COLUMNS:
            columns[column] = dumped[JSON_COLUMNS.get(column, column)]
        return columns
