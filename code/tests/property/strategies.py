"""Shared hypothesis strategies for valid output models (tasks 2.8, 2.9, 2.10).

Import with ``from strategies import ...`` from a test module in ``tests/property``. There is no
``__init__.py`` under ``tests``, so pytest's default ``prepend`` import mode puts this folder on
``sys.path``.

Every strategy builds a value that satisfies every rule of ``adpilot.domain.outputs``:

- ``pending``/``unavailable`` metrics have ``value`` null (and ``meets_limit`` null on a
  secondary metric); a ``confirmed`` metric has a value; other statuses may have either.
- A secondary metric's ``numerator`` comes with a ``denominator`` and never exceeds it.
- Analyzed comparisons have a non-empty ``comparison_id`` and ``finding``; proposed ones have
  ``comparison_id`` null and a non-empty ``decision_rule``.
- Optional fields (``None`` default) are either given a value or left out entirely, so a model
  built here dumps exactly the keys it was given.

Money values are exact Decimals with at most two decimal places (``c x 10**e`` with
``-2 <= e <= 2``), so the CSV writer's ``round2`` never changes them. Strategies that need
values with more decimals (Property 35, Property 2) draw them separately.

Text mixes arbitrary UTF-8 characters with CSV- and JSON-hostile ones (comma, quote, LF, tab,
backslash, brackets, non-ASCII). Text written into a raw CSV cell (``case_id``,
``rationale``) never contains a carriage return, which the writer rejects; text inside a JSON
cell may contain one, since JSON escapes it as ``\\r``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, get_args

from hypothesis import strategies as st

from adpilot.domain.inputs import Operator
from adpilot.domain.outputs import (
    NO_VALUE_STATUSES,
    Allocation,
    AnalyzedComparison,
    CreativeRecommendation,
    DecisionMetric,
    EvidenceRef,
    MetricStatus,
    PlanRow,
    PrimaryMetric,
    ProposedComparison,
    ScopeRef,
    SecondaryMetric,
)

# --------------------------------------------------------------------------- text

HOSTILE_CHARACTERS: tuple[str, ...] = (
    ",",
    '"',
    "'",
    "\n",
    "\t",
    " ",
    ";",
    "\\",
    "{",
    "}",
    "[",
    "]",
    ":",
    "é",
    "ß",
    "名",
    "€",
    "\u2028",
    "😀",
)
"""Characters that stress CSV quoting, JSON escaping, and UTF-8 encoding."""

STATUSES: tuple[str, ...] = get_args(MetricStatus)
OPERATORS: tuple[str, ...] = get_args(Operator)

MAX_LIST = 3


def texts(
    *, min_size: int = 0, max_size: int = 12, allow_cr: bool = True
) -> st.SearchStrategy[str]:
    """Any UTF-8 text, biased towards CSV-hostile characters. ``allow_cr=False`` for text
    written into a raw CSV cell."""
    excluded = "" if allow_cr else "\r"
    hostile = HOSTILE_CHARACTERS + (("\r", "\r\n") if allow_cr else ())
    fragment = st.one_of(
        st.sampled_from(hostile),
        st.text(
            st.characters(codec="utf-8", exclude_characters=excluded), min_size=1, max_size=4
        ),
    )
    # Every fragment is non-empty, so ``min_size`` fragments give at least ``min_size``
    # characters, and cutting to ``max_size`` keeps that (no filter, no rejected draws).
    max_fragments = max(min_size, max_size // 2)
    return (
        st.lists(fragment, min_size=min_size, max_size=max_fragments)
        .map("".join)
        .map(lambda text: text[:max_size])
    )


def raw_cell_texts(*, min_size: int = 0, max_size: int = 12) -> st.SearchStrategy[str]:
    """Text for ``case_id`` and ``rationale``: anything except a carriage return."""
    return texts(min_size=min_size, max_size=max_size, allow_cr=False)


# --------------------------------------------------------------------------- numbers

MAX_COEFFICIENT = 10**12


@st.composite
def money(draw: st.DrawFn, *, non_negative: bool = False) -> Decimal:
    """An exact Decimal with at most two decimal places: cents (``12.34``), tenths (``4.5``),
    whole values with or without trailing zeros (``6``, ``6.00``, ``1E+2``), and zero."""
    low = 0 if non_negative else -MAX_COEFFICIENT
    coefficient = draw(st.integers(min_value=low, max_value=MAX_COEFFICIENT))
    exponent = draw(st.integers(min_value=-2, max_value=2))
    return Decimal(f"{coefficient}E{exponent}")


def counts() -> st.SearchStrategy[int]:
    return st.integers(min_value=0, max_value=10**9)


# --------------------------------------------------------------------------- helpers


def _optional(draw: st.DrawFn, kwargs: dict[str, Any], name: str, strategy: Any) -> None:
    """Set ``kwargs[name]`` to a drawn value, or leave the key out (the field stays absent)."""
    if draw(st.booleans()):
        kwargs[name] = draw(strategy)


def scope_refs() -> st.SearchStrategy[ScopeRef]:
    return st.builds(ScopeRef, scope_id=texts())


# --------------------------------------------------------------------------- models


def allocations() -> st.SearchStrategy[Allocation]:
    return st.builds(
        Allocation,
        ad_variant_id=texts(),
        scope=scope_refs(),
        allocation_usd=money(non_negative=True),
    )


@st.composite
def _metric_fields(draw: st.DrawFn) -> dict[str, Any]:
    status = draw(st.sampled_from(STATUSES))
    if status in NO_VALUE_STATUSES:
        value = None
    elif status == "confirmed":
        value = draw(money())
    else:
        value = draw(st.none() | money())
    return {"name": draw(texts()), "value": value, "unit": draw(texts()), "status": status}


@st.composite
def primary_metrics(draw: st.DrawFn) -> PrimaryMetric:
    return PrimaryMetric(**draw(_metric_fields()))


@st.composite
def secondary_metrics(draw: st.DrawFn) -> SecondaryMetric:
    kwargs = draw(_metric_fields())
    kwargs["operator"] = draw(st.sampled_from(OPERATORS))
    kwargs["limit"] = draw(money())
    if kwargs["status"] in NO_VALUE_STATUSES:
        kwargs["meets_limit"] = None
    else:
        kwargs["meets_limit"] = draw(st.none() | st.booleans())
    shape = draw(st.sampled_from(("none", "denominator_only", "both")))
    if shape != "none":
        denominator = draw(counts())
        kwargs["denominator"] = denominator
        if shape == "both":
            kwargs["numerator"] = draw(st.integers(min_value=0, max_value=denominator))
    return SecondaryMetric(**kwargs)


@st.composite
def decision_metrics(draw: st.DrawFn) -> DecisionMetric:
    kwargs: dict[str, Any] = {
        "ad_variant_id": draw(texts()),
        "scope": draw(scope_refs()),
        "primary": draw(primary_metrics()),
        "secondary": draw(secondary_metrics()),
    }
    _optional(draw, kwargs, "spend_usd", money(non_negative=True))
    _optional(draw, kwargs, "qualifying_outcomes", counts())
    return DecisionMetric(**kwargs)


@st.composite
def creative_recommendations(draw: st.DrawFn) -> CreativeRecommendation:
    kwargs: dict[str, Any] = {
        "ad_variant_id": draw(st.none() | texts()),
        "element": draw(texts()),
        "proposed_change": draw(texts()),
    }
    _optional(draw, kwargs, "reference", texts())
    _optional(draw, kwargs, "reason", texts())
    _optional(draw, kwargs, "source_id", texts())
    return CreativeRecommendation(**kwargs)


def _id_lists() -> st.SearchStrategy[list[str]]:
    return st.lists(texts(max_size=8), max_size=MAX_LIST)


def analyzed_comparisons() -> st.SearchStrategy[AnalyzedComparison]:
    return st.builds(
        AnalyzedComparison,
        status=st.just("analyzed"),
        comparison_id=texts(min_size=1),
        arms=_id_lists(),
        varied=_id_lists(),
        held_fixed=_id_lists(),
        finding=texts(min_size=1, max_size=40),
    )


@st.composite
def proposed_comparisons(draw: st.DrawFn) -> ProposedComparison:
    kwargs: dict[str, Any] = {
        "status": "proposed",
        "comparison_id": None,
        "arms": draw(_id_lists()),
        "varied": draw(_id_lists()),
        "held_fixed": draw(_id_lists()),
        "decision_rule": draw(texts(min_size=1, max_size=40)),
    }
    _optional(draw, kwargs, "estimated_cost_usd", money(non_negative=True))
    _optional(draw, kwargs, "available_for_test_usd", money())
    _optional(draw, kwargs, "fits_budget", st.booleans())
    _optional(draw, kwargs, "fits_deadline", st.booleans())
    return ProposedComparison(**kwargs)


def comparisons() -> st.SearchStrategy[AnalyzedComparison | ProposedComparison]:
    return st.one_of(analyzed_comparisons(), proposed_comparisons())


def evidence_refs() -> st.SearchStrategy[EvidenceRef]:
    return st.builds(EvidenceRef, source_id=texts(), detail=texts(max_size=40))


@st.composite
def plan_rows(draw: st.DrawFn, case_id: st.SearchStrategy[str] | None = None) -> PlanRow:
    """A valid PlanRow; every list may be empty."""
    return PlanRow(
        case_id=draw(case_id if case_id is not None else raw_cell_texts(max_size=16)),
        allocations=draw(st.lists(allocations(), max_size=MAX_LIST)),
        unallocated_budget_usd=draw(money(non_negative=True)),
        decision_metrics=draw(st.lists(decision_metrics(), max_size=MAX_LIST)),
        creative_recommendations=draw(st.lists(creative_recommendations(), max_size=MAX_LIST)),
        comparisons=draw(st.lists(comparisons(), max_size=MAX_LIST)),
        evidence_refs=draw(st.lists(evidence_refs(), max_size=MAX_LIST)),
        rationale=draw(raw_cell_texts(max_size=60)),
    )


@st.composite
def plan_row_lists(draw: st.DrawFn, *, max_size: int = 5) -> list[PlanRow]:
    """A list of valid PlanRows with distinct ``case_id`` values (possibly empty)."""
    case_ids = draw(st.lists(raw_cell_texts(max_size=16), max_size=max_size, unique=True))
    return [draw(plan_rows(case_id=st.just(case_id))) for case_id in case_ids]
