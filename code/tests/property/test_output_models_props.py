"""Property tests for the output model validity rules (task 2.10).

Feature: adpilot-campaign-agent, Property 3: Output model validity rules.
**Validates: Requirements 3.6, 3.7**

For any generated comparison object, validation succeeds if and only if an ``analyzed`` object
has a non-null ``comparison_id`` and a ``finding``, or a ``proposed`` object has
``comparison_id`` equal to null and a ``decision_rule``. For any secondary metric with Status
``pending`` or ``unavailable``, validation succeeds if and only if ``value`` and
``meets_limit`` are both null.

The tests check both directions:

- Positive: every model the shared strategies build validates, and
  ``model_validate(model_dump())`` gives back an equal model with an equal dump.
- Negative: a valid dumped dict from the shared strategies is mutated and validated again.
  The "if and only if" tests mutate several rule fields at once and compare the outcome with
  an independent oracle written from the rules. The single-mutation tests break exactly one
  rule and check that the Pydantic error names the mutated field. The unknown-key test adds
  one unknown key at any depth of any model and expects ``extra_forbidden`` at that path.

Models are generated one at a time (a PlanRow is only one branch of the round-trip and
unknown-key tests), so the file stays fast. No Dataset file is read.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel, TypeAdapter, ValidationError
from strategies import (
    STATUSES,
    allocations,
    analyzed_comparisons,
    comparisons,
    counts,
    creative_recommendations,
    decision_metrics,
    evidence_refs,
    money,
    plan_rows,
    primary_metrics,
    proposed_comparisons,
    scope_refs,
    secondary_metrics,
    texts,
)

from adpilot.domain import outputs
from adpilot.domain.outputs import (
    NO_VALUE_STATUSES,
    AnalyzedComparison,
    Comparison,
    PrimaryMetric,
    ProposedComparison,
    SecondaryMetric,
)

SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

COMPARISON_ADAPTER: TypeAdapter[AnalyzedComparison | ProposedComparison] = TypeAdapter(
    Comparison
)
COMPARISON_TAGS = ("analyzed", "proposed")

DELETE = object()
"""Marker: remove the key from the dict."""

TEXT = object()
"""Marker: replace the value with a freshly drawn non-empty text."""


# --------------------------------------------------------------------------- model inventory


def _output_model_classes() -> set[type[BaseModel]]:
    """Every public Pydantic model defined in ``adpilot.domain.outputs``."""
    return {
        member
        for name, member in inspect.getmembers(outputs, inspect.isclass)
        if issubclass(member, BaseModel)
        and member.__module__ == outputs.__name__
        and not name.startswith("_")
    }


MODEL_STRATEGIES: dict[type[BaseModel], st.SearchStrategy[Any]] = {
    outputs.ScopeRef: scope_refs(),
    outputs.Allocation: allocations(),
    PrimaryMetric: primary_metrics(),
    SecondaryMetric: secondary_metrics(),
    outputs.DecisionMetric: decision_metrics(),
    outputs.CreativeRecommendation: creative_recommendations(),
    AnalyzedComparison: analyzed_comparisons(),
    ProposedComparison: proposed_comparisons(),
    outputs.EvidenceRef: evidence_refs(),
    outputs.PlanRow: plan_rows(),
}

ANY_MODEL: st.SearchStrategy[BaseModel] = st.one_of(*MODEL_STRATEGIES.values())

ALL_FIELD_NAMES: frozenset[str] = frozenset(
    name for model in MODEL_STRATEGIES for name in model.model_fields
)


def unknown_keys() -> st.SearchStrategy[str]:
    """A key that no output model declares (and that is not a comparison tag, which can
    appear in an error location)."""
    near_misses = st.sampled_from(
        ("extra", "Value", "comparisonId", "finding ", "decision-rule", "notes", "forecast")
    )
    return (near_misses | texts(min_size=1)).filter(
        lambda key: key not in ALL_FIELD_NAMES and key not in COMPARISON_TAGS
    )


def unknown_statuses(known: tuple[str, ...]) -> st.SearchStrategy[str]:
    near_misses = st.sampled_from(
        ("", "Analyzed", "PROPOSED", "analyzed ", "Pending", "unavailable\n", "done", "null")
    )
    return (near_misses | texts()).filter(lambda status: status not in known)


# --------------------------------------------------------------------------- helpers


def _non_empty_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _apply(data: dict[str, Any], key: str, new: object) -> None:
    if new is DELETE:
        data.pop(key, None)
    else:
        data[key] = new


def _error_field(error: Any) -> object:
    """The field an error names: the ``field`` context of a model rule, else the last
    location element."""
    if error["type"] == "output_rule":
        return error["ctx"]["field"]
    return error["loc"][-1] if error["loc"] else None


def _validation_errors(validate: Any, data: dict[str, Any]) -> list[Any]:
    with pytest.raises(ValidationError) as info:
        validate(data)
    return list(info.value.errors())


def _dict_paths(value: object, path: tuple[str | int, ...] = ()) -> Iterator[tuple[Any, ...]]:
    """The path of every dict (model) node in a dump, the root included."""
    if isinstance(value, dict):
        yield path
        for key, child in value.items():
            yield from _dict_paths(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _dict_paths(child, (*path, index))


def _node(data: Any, path: tuple[Any, ...]) -> dict[str, Any]:
    node = data
    for step in path:
        node = node[step]
    assert isinstance(node, dict)
    return node


# --------------------------------------------------------------------------- positive


def test_every_output_model_has_a_strategy() -> None:
    """**Validates: Requirements 3.6, 3.7**"""
    assert _output_model_classes() == set(MODEL_STRATEGIES)


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(model=ANY_MODEL)
def test_generated_models_validate_and_round_trip(model: BaseModel) -> None:
    """**Validates: Requirements 3.6, 3.7**"""
    dumped = model.model_dump()
    again = type(model).model_validate(dumped)
    assert again == model
    assert again.model_dump() == dumped
    if isinstance(model, AnalyzedComparison | ProposedComparison):
        through_union = COMPARISON_ADAPTER.validate_python(dumped)
        assert type(through_union) is type(model)
        assert through_union == model


# --------------------------------------------------------------------------- comparisons


def comparison_rules_hold(data: dict[str, Any]) -> bool:
    """Oracle for Requirement 3.7, written from the rules rather than from the models.

    Only ``status``, ``comparison_id``, ``finding`` and ``decision_rule`` are ever mutated, so
    every other key keeps a valid value of the kind it was generated for.
    """
    status = data.get("status")
    model: type[BaseModel]
    if status == "analyzed":
        model = AnalyzedComparison
        rules = _non_empty_text(data.get("comparison_id")) and _non_empty_text(
            data.get("finding")
        )
    elif status == "proposed":
        model = ProposedComparison
        rules = (
            "comparison_id" in data
            and data["comparison_id"] is None
            and _non_empty_text(data.get("decision_rule"))
        )
    else:
        return False
    fields = model.model_fields
    required = {name for name, info in fields.items() if info.is_required()}
    return rules and set(data) <= set(fields) and required <= set(data)


RULE_FIELD_VALUES = st.sampled_from((DELETE, None, "", TEXT, 0))


@st.composite
def mutated_comparison_dicts(draw: st.DrawFn) -> dict[str, Any]:
    """A dumped valid comparison with any combination of its rule fields changed."""
    data: dict[str, Any] = draw(comparisons()).model_dump()
    status = draw(
        st.sampled_from(("keep", "analyzed", "proposed", "unknown", "delete"))
    )
    if status == "unknown":
        data["status"] = draw(unknown_statuses(COMPARISON_TAGS))
    elif status == "delete":
        del data["status"]
    elif status != "keep":
        data["status"] = status
    for key in ("comparison_id", "finding", "decision_rule"):
        if draw(st.booleans()):
            new = draw(RULE_FIELD_VALUES)
            _apply(data, key, draw(texts(min_size=1)) if new is TEXT else new)
    return data


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(data=mutated_comparison_dicts())
def test_comparison_validates_iff_its_status_rules_hold(data: dict[str, Any]) -> None:
    """**Validates: Requirements 3.7**"""
    expected = comparison_rules_hold(data)
    try:
        COMPARISON_ADAPTER.validate_python(data)
    except ValidationError:
        assert not expected, "a comparison that meets the rules was rejected"
    else:
        assert expected, "a comparison that breaks the rules was accepted"


ANALYZED_BREAKS: tuple[tuple[str, object], ...] = (
    ("comparison_id", None),
    ("comparison_id", ""),
    ("comparison_id", DELETE),
    ("finding", None),
    ("finding", ""),
    ("finding", DELETE),
)
PROPOSED_BREAKS: tuple[tuple[str, object], ...] = (
    ("comparison_id", TEXT),
    ("comparison_id", ""),
    ("comparison_id", DELETE),
    ("decision_rule", None),
    ("decision_rule", ""),
    ("decision_rule", DELETE),
)
STATUS_BREAKS: tuple[tuple[str, object], ...] = (("status", "unknown"), ("status", DELETE))


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(model=comparisons(), data=st.data())
def test_one_broken_comparison_rule_fails_at_that_field(
    model: AnalyzedComparison | ProposedComparison, data: st.DataObject
) -> None:
    """**Validates: Requirements 3.7**"""
    dumped = model.model_dump()
    tag = dumped["status"]
    breaks = (ANALYZED_BREAKS if tag == "analyzed" else PROPOSED_BREAKS) + STATUS_BREAKS
    key, new = data.draw(st.sampled_from(breaks))
    if new is TEXT:
        new = data.draw(texts(min_size=1))
    elif key == "status" and new == "unknown":
        new = data.draw(unknown_statuses(COMPARISON_TAGS))
    _apply(dumped, key, new)

    errors = _validation_errors(COMPARISON_ADAPTER.validate_python, dumped)

    assert len(errors) == 1, errors
    error = errors[0]
    if key == "status":
        assert error["type"] == ("union_tag_not_found" if new is DELETE else "union_tag_invalid")
        assert error["loc"] == ()
    else:
        assert error["loc"] == (tag, key)


# --------------------------------------------------------------------------- metrics


def metric_rules_hold(data: dict[str, Any], *, secondary: bool) -> bool:
    """Oracle for Requirement 3.6 and the secondary count rule, written from the rules."""
    status = data["status"]
    if status not in STATUSES:
        return False
    if status in NO_VALUE_STATUSES and data["value"] is not None:
        return False
    if status == "confirmed" and data["value"] is None:
        return False
    if not secondary:
        return True
    if status in NO_VALUE_STATUSES and data["meets_limit"] is not None:
        return False
    numerator = data.get("numerator")
    denominator = data.get("denominator")
    if numerator is not None:
        if denominator is None:
            return False
        if numerator > denominator:
            return False
    return True


METRIC_STATUSES = st.sampled_from(STATUSES) | unknown_statuses(STATUSES)
COUNT_VALUES = st.sampled_from((DELETE, None)) | counts()


@st.composite
def mutated_metric_dicts(draw: st.DrawFn) -> tuple[bool, dict[str, Any]]:
    """A dumped valid primary or secondary metric with any of its rule fields changed."""
    secondary = draw(st.booleans())
    model = draw(secondary_metrics() if secondary else primary_metrics())
    data: dict[str, Any] = model.model_dump()
    if draw(st.booleans()):
        data["status"] = draw(METRIC_STATUSES)
    if draw(st.booleans()):
        data["value"] = draw(st.none() | money())
    if secondary:
        if draw(st.booleans()):
            data["meets_limit"] = draw(st.sampled_from((None, True, False)))
        for key in ("numerator", "denominator"):
            if draw(st.booleans()):
                _apply(data, key, draw(COUNT_VALUES))
    return secondary, data


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(case=mutated_metric_dicts())
def test_metric_validates_iff_its_status_rules_hold(case: tuple[bool, dict[str, Any]]) -> None:
    """**Validates: Requirements 3.6**"""
    secondary, data = case
    model = SecondaryMetric if secondary else PrimaryMetric
    expected = metric_rules_hold(data, secondary=secondary)
    try:
        model.model_validate(data)
    except ValidationError:
        assert not expected, "a metric that meets the rules was rejected"
    else:
        assert expected, "a metric that breaks the rules was accepted"


METRIC_BREAKS = ("no_value_status_with_value", "confirmed_without_value", "unknown_status")
SECONDARY_BREAKS = (
    "no_value_status_with_meets_limit",
    "numerator_over_denominator",
    "numerator_without_denominator",
)


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(secondary=st.booleans(), data=st.data())
def test_one_broken_metric_rule_fails_at_that_field(secondary: bool, data: st.DataObject) -> None:
    """**Validates: Requirements 3.6**"""
    model_class = SecondaryMetric if secondary else PrimaryMetric
    strategy = secondary_metrics() if secondary else primary_metrics()
    dumped: dict[str, Any] = data.draw(strategy).model_dump()
    rule = data.draw(st.sampled_from(METRIC_BREAKS + (SECONDARY_BREAKS if secondary else ())))

    if rule == "no_value_status_with_value":
        dumped["status"] = data.draw(st.sampled_from(sorted(NO_VALUE_STATUSES)))
        dumped["value"] = data.draw(money())
        if secondary:
            dumped["meets_limit"] = None  # keep the other no-value rule satisfied
        field = "value"
    elif rule == "confirmed_without_value":
        dumped["status"] = "confirmed"
        dumped["value"] = None
        field = "value"
    elif rule == "unknown_status":
        dumped["status"] = data.draw(unknown_statuses(STATUSES))
        field = "status"
    elif rule == "no_value_status_with_meets_limit":
        dumped["status"] = data.draw(st.sampled_from(sorted(NO_VALUE_STATUSES)))
        dumped["value"] = None
        dumped["meets_limit"] = data.draw(st.booleans())
        field = "meets_limit"
    elif rule == "numerator_over_denominator":
        denominator = data.draw(counts())
        dumped["denominator"] = denominator
        dumped["numerator"] = denominator + data.draw(st.integers(min_value=1, max_value=10**6))
        field = "numerator"
    else:  # numerator_without_denominator
        dumped["numerator"] = data.draw(counts())
        _apply(dumped, "denominator", data.draw(st.sampled_from((DELETE, None))))
        field = "denominator"

    errors = _validation_errors(model_class.model_validate, dumped)

    assert len(errors) == 1, errors
    assert _error_field(errors[0]) == field
    if field == "status":
        assert errors[0]["type"] == "literal_error"
        assert errors[0]["loc"] == ("status",)


def test_secondary_rule_examples() -> None:
    """**Validates: Requirements 3.6**"""
    base: dict[str, Any] = {
        "name": "cost_per_signup",
        "value": None,
        "unit": "usd",
        "status": "pending",
        "operator": "<=",
        "limit": Decimal("12.50"),
        "meets_limit": None,
    }
    assert SecondaryMetric.model_validate(base).value is None
    for key, new in (("value", Decimal("0")), ("meets_limit", False)):
        errors = _validation_errors(SecondaryMetric.model_validate, {**base, key: new})
        assert [_error_field(error) for error in errors] == [key]
    confirmed = {**base, "status": "confirmed", "value": Decimal("0"), "meets_limit": True}
    assert SecondaryMetric.model_validate({**confirmed, "numerator": 3, "denominator": 3})
    errors = _validation_errors(
        SecondaryMetric.model_validate, {**confirmed, "numerator": 4, "denominator": 3}
    )
    assert [_error_field(error) for error in errors] == ["numerator"]


# --------------------------------------------------------------------------- unknown keys


# Feature: adpilot-campaign-agent, Property 3: Output model validity rules
@SETTINGS
@given(model=ANY_MODEL, data=st.data())
def test_any_unknown_key_at_any_depth_fails(model: BaseModel, data: st.DataObject) -> None:
    """**Validates: Requirements 3.6, 3.7**"""
    dumped = model.model_dump()
    path = data.draw(st.sampled_from(list(_dict_paths(dumped))))
    key = data.draw(unknown_keys())
    node = _node(dumped, path)
    node[key] = data.draw(st.none() | st.booleans() | texts() | money())

    errors = _validation_errors(type(model).model_validate, dumped)

    assert len(errors) == 1, errors
    error = errors[0]
    assert error["type"] == "extra_forbidden"
    # A comparison inside a PlanRow adds its union tag to the location.
    located = tuple(step for step in error["loc"] if step not in COMPARISON_TAGS)
    assert located == (*path, key)
