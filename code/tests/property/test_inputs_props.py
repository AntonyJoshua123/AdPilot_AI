"""Property tests for input row validation and budget preservation (task 2.5).

Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation.
**Validates: Requirements 2.3, 2.5, 2.6, 2.7, 2.11**

Every input is generated. No Dataset file is read; Request CSVs are written to temp files.
"""

from __future__ import annotations

import csv
import re
import tempfile
import types
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from adpilot.data.requests import RequestReader
from adpilot.domain.inputs import (
    ABTestRow,
    Ad,
    AdLimit,
    DataValidationError,
    Delivery,
    OutcomeReport,
    Request,
    Scope,
    SecondaryReport,
    VideoSegment,
    parse_row,
)

# --------------------------------------------------------------------------- base rows

REQUEST_COLUMNS = list(Request.model_fields)


def _request_cells(**overrides: str) -> dict[str, str]:
    cells = {
        "case_id": "case_9001",
        "campaign_id": "campaign_91",
        "question": "Divide the budget across the eligible scopes.",
        "as_of": "2026-06-05",
        "decision_deadline": "2026-06-07",
        "budget_usd": "180.0",
        "objective": "cost_per_outcome",
        "success_event": "synthetic_event",
        "outcome_value_usd": "",
        "incentive_cost_usd": "",
        "secondary_metric": "synthetic_rate",
        "secondary_operator": "<=",
        "secondary_limit_pct": "10.0",
    }
    cells.update(overrides)
    return cells


# One valid row per model, with every field filled so a replacement hits a real value.
BASE_ROWS: list[tuple[type[BaseModel], dict[str, Any]]] = [
    (Request, _request_cells(outcome_value_usd="26", incentive_cost_usd="0.55")),
    (
        Scope,
        {
            "scope_id": "scope_901",
            "case_id": "case_9001",
            "country": "US",
            "region": "Springfield",
            "audience": "synthetic audience",
            "platform": "Facebook",
            "channel": "facebook_feed",
            "device": "mobile",
            "os": "iOS",
            "language": "en-US",
            "age_band": "18+",
            "eligible": 1,
            "max_spend_usd": 74.0,
        },
    ),
    (
        AdLimit,
        {
            "limit_id": "ad-limit_901",
            "scope_id": "scope_901",
            "ad_id": "ad_901",
            "max_spend_usd": 55.0,
            "remaining_capacity": 3,
            "effective_on": "2026-06-05",
            "reported_on": "2026-06-05",
            "reason": "Synthetic reason text.",
        },
    ),
    (
        Ad,
        {
            "ad_id": "ad_901",
            "campaign_id": "campaign_91",
            "ad_copy": "Synthetic copy.",
            "cta": "Shop Now",
            "media_path": "media/synthetic/a.jpg",
            "ad_source": "campaign",
            "brand": "Synthetic Brand",
        },
    ),
    (
        Delivery,
        {
            "delivery_id": "delivery_901",
            "scope_id": "scope_901",
            "delivery_date": "2026-05-26",
            "impressions": 6400,
            "clicks": 168,
            "interactions": 40,
            "video_starts": 900,
            "spend_usd": 72.0,
            "ad_id": "ad_901",
        },
    ),
    (
        OutcomeReport,
        {
            "report_id": "outcome-report_901",
            "delivery_id": "delivery_901",
            "event": "synthetic_event",
            "stage": "outcome",
            "count": 12,
            "reported_on": "2026-05-29",
            "settles_on": None,
            "measurement_definition": "Synthetic definition.",
        },
    ),
    (
        SecondaryReport,
        {
            "report_id": "secondary-report_901",
            "delivery_id": "delivery_901",
            "metric": "synthetic_rate",
            "numerator": 3,
            "denominator": 25,
            "window_days": 7,
            "reported_on": "2026-06-03",
            "settles_on": None,
        },
    ),
    (
        ABTestRow,
        {
            "comparison_id": "ab-test_901",
            "arm_id": "arm_01",
            "delivery_id": "delivery_901",
            "assignment_method": "Random split.",
            "changed_element": "The opening shot.",
            "held_fixed": "Copy, audience, and spend.",
            "reported_on": "2026-06-03",
        },
    ),
    (
        VideoSegment,
        {
            "segment_report_id": "video-segment_901",
            "delivery_id": "delivery_901",
            "segment_start_ms": 0,
            "segment_end_ms": 3000,
            "playbacks_at_start": 1180,
            "playbacks_at_end": 690,
            "cta_clicks": 12,
            "reported_on": "2026-05-28",
        },
    ),
]

# --------------------------------------------------------------------------- wrong-type values

_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _is_iso_date(text: str) -> bool:
    if not _ISO_DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _field_type(model: type[BaseModel], name: str) -> tuple[Any, bool]:
    """The field's base type (``Annotated`` and ``None`` removed) and whether it is nullable."""
    annotation: Any = model.model_fields[name].annotation
    nullable = False
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin in (Union, types.UnionType):
            members = [arg for arg in get_args(annotation) if arg is not types.NoneType]
            nullable = nullable or len(members) < len(get_args(annotation))
            assert len(members) == 1, f"{model.__name__}.{name}: unexpected union {annotation}"
            annotation = members[0]
        else:
            return annotation, nullable


# Wrong for every field type: containers and bytes are never a str, int, Decimal, or date.
_ANY_WRONG = st.one_of(
    st.lists(st.integers(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
    st.binary(max_size=4),
)
_LETTERS = st.text(alphabet="abcdefghijklmnopqrstuvwxyzINFAN", min_size=1, max_size=8)


def wrong_values(model: type[BaseModel], name: str) -> st.SearchStrategy[object]:
    """Values of the wrong type for one field (``None`` only when the field is NOT NULL)."""
    base, nullable = _field_type(model, name)
    options: list[st.SearchStrategy[object]] = [_ANY_WRONG]
    if not nullable:
        options.append(st.none())
    if base is str:
        options += [st.integers(), st.floats(), st.booleans()]
    elif base is int:
        options += [st.integers().map(str), st.floats(), st.booleans()]
    elif base is Decimal:
        # Letters never parse to a finite Decimal; NaN and infinity are rejected too.
        options += [st.booleans(), _LETTERS, st.sampled_from([float("nan"), float("inf")])]
    elif base is date:
        options += [
            st.integers(),
            st.floats(),
            st.datetimes(),
            st.text(max_size=12).filter(lambda text: not _is_iso_date(text)),
        ]
    elif get_origin(base) is Literal:
        allowed = get_args(base)
        options += [
            st.text(max_size=6).filter(lambda text: text not in allowed),
            st.integers().filter(lambda number: number not in allowed),
            st.booleans(),
        ]
    else:
        raise AssertionError(f"{model.__name__}.{name}: no wrong-value rule for {base}")
    return st.one_of(options)


@st.composite
def row_with_one_wrong_field(draw: st.DrawFn) -> tuple[type[BaseModel], dict[str, Any], str]:
    model, row = draw(st.sampled_from(BASE_ROWS))
    name = draw(st.sampled_from(sorted(row)))
    return model, {**row, name: draw(wrong_values(model, name))}, name


_TABLES = st.sampled_from(
    ["marketing_requests.csv", "case_scopes", "ad_limits", "ads", "delivery_report"]
)
_ROW_IDS = st.from_regex(r"[a-z][a-z-]{0,10}_[0-9]{1,4}", fullmatch=True)

# --------------------------------------------------------------------------- decimal texts

_WHOLE = st.integers(min_value=0, max_value=10**12)
_FRACTION = st.text(alphabet="0123456789", min_size=1, max_size=4)


@st.composite
def decimal_texts(draw: st.DrawFn) -> str:
    """A non-negative decimal written as ``n`` or ``n.ffff`` (0 to 4 fractional digits)."""
    whole = draw(_WHOLE)
    if draw(st.booleans()):
        return str(whole)
    return f"{whole}.{draw(_FRACTION)}"


def _read_requests(rows: list[dict[str, str]]) -> list[Request]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "marketing_requests.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=REQUEST_COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        return RequestReader().read(path)


# --------------------------------------------------------------------------- properties


# Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation
@settings(max_examples=200)
@given(
    data=row_with_one_wrong_field(),
    table=_TABLES,
    row_id=_ROW_IDS,
)
def test_wrong_type_field_is_named_with_table_and_row(
    data: tuple[type[BaseModel], dict[str, Any], str], table: str, row_id: str
) -> None:
    """**Validates: Requirements 2.3, 2.5**"""
    model, row, field = data
    try:
        parse_row(model, row, table=table, row_id=row_id)
    except DataValidationError as err:
        assert (err.table, err.row_id, err.field) == (table, row_id, field), str(err)
        assert table in str(err) and row_id in str(err) and field in str(err)
    else:
        raise AssertionError(f"{model.__name__}.{field} accepted {row[field]!r}")


# Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation
@settings(max_examples=100)
@given(
    delivery_id=_ROW_IDS,
    text=st.text(max_size=20),
    day=st.dates(),
    counts=st.tuples(*[st.integers(min_value=0, max_value=10**9)] * 2),
    optional_counts=st.tuples(*[st.none() | st.integers(min_value=0, max_value=10**9)] * 2),
    spend=st.floats(min_value=0, max_value=1e9, allow_nan=False),
    ad_source=st.sampled_from(["campaign", "peer"]),
    optional_text=st.none() | st.text(max_size=20),
)
def test_rows_with_correct_types_parse(
    delivery_id: str,
    text: str,
    day: date,
    counts: tuple[int, int],
    optional_counts: tuple[int | None, int | None],
    spend: float,
    ad_source: str,
    optional_text: str | None,
) -> None:
    """**Validates: Requirements 2.3, 2.6**"""
    delivery = parse_row(
        Delivery,
        {
            "delivery_id": delivery_id,
            "scope_id": text,
            "delivery_date": day.isoformat(),
            "impressions": counts[0],
            "clicks": counts[1],
            "interactions": optional_counts[0],
            "video_starts": optional_counts[1],
            "spend_usd": spend,
            "ad_id": text,
        },
        table="delivery_report",
        row_id=delivery_id,
    )
    assert delivery.delivery_date == day
    assert (delivery.impressions, delivery.clicks) == counts
    assert (delivery.interactions, delivery.video_starts) == optional_counts
    assert delivery.spend_usd == Decimal(str(spend))
    ad = parse_row(
        Ad,
        {
            "ad_id": delivery_id,
            "campaign_id": text,
            "ad_copy": optional_text,
            "cta": optional_text,
            "media_path": text,
            "ad_source": ad_source,
            "brand": text,
        },
        table="ads",
        row_id=delivery_id,
    )
    assert (ad.ad_copy, ad.media_path, ad.ad_source) == (optional_text, text, ad_source)


# Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation
@settings(max_examples=200)
@given(x=st.floats(allow_nan=False, allow_infinity=False))
def test_real_float_becomes_decimal_of_its_str(x: float) -> None:
    """**Validates: Requirements 2.6**"""
    expected = Decimal(str(x))
    limit = Request.model_validate(_request_cells() | {"secondary_limit_pct": x})
    assert limit.secondary_limit_pct == expected
    assert str(limit.secondary_limit_pct) == str(expected)
    if x >= 0:
        row = dict(BASE_ROWS[4][1]) | {"spend_usd": x}
        spend = parse_row(Delivery, row, table="delivery_report", row_id="delivery_901").spend_usd
        assert spend == expected and str(spend) == str(expected)
        cap_row = dict(BASE_ROWS[1][1]) | {"max_spend_usd": x}
        cap = parse_row(Scope, cap_row, table="case_scopes", row_id="scope_901").max_spend_usd
        assert cap == expected and cap is not None and str(cap) == str(expected)


_ZERO_TEXTS = st.sampled_from(["0", "0.0", "0.00", "0.000"])
_BLANK_TEXTS = st.sampled_from(["", " "])


# Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation
@settings(max_examples=100, deadline=None)
@given(
    budget=st.one_of(_BLANK_TEXTS, _ZERO_TEXTS, decimal_texts()),
    outcome_value=st.one_of(_BLANK_TEXTS, _ZERO_TEXTS, decimal_texts()),
    incentive_cost=st.one_of(_BLANK_TEXTS, _ZERO_TEXTS, decimal_texts()),
)
def test_request_reader_preserves_budget_and_blank_money(
    budget: str, outcome_value: str, incentive_cost: str
) -> None:
    """**Validates: Requirements 2.7**"""
    cells = _request_cells(
        budget_usd=budget, outcome_value_usd=outcome_value, incentive_cost_usd=incentive_cost
    )
    [request] = _read_requests([cells])
    for name, text in [
        ("budget_usd", budget),
        ("outcome_value_usd", outcome_value),
        ("incentive_cost_usd", incentive_cost),
    ]:
        value = getattr(request, name)
        if text.strip() == "":
            assert value is None, f"{name}: blank {text!r} became {value!r}"
        else:
            assert value is not None, f"{name}: {text!r} became None"
            assert value == Decimal(text), f"{name}: {text!r} became {value!r}"


# Feature: adpilot-campaign-agent, Property 4: Input row validation and budget preservation
@settings(max_examples=100, deadline=None)
@given(text=decimal_texts(), zeros=st.integers(min_value=1, max_value=3))
def test_trailing_zeros_give_the_same_decimal(text: str, zeros: int) -> None:
    """**Validates: Requirements 2.11**"""
    padded = f"{text}{'' if '.' in text else '.'}{'0' * zeros}"
    plain, longer = _read_requests(
        [_request_cells(budget_usd=text), _request_cells(budget_usd=padded)]
    )
    assert plain.budget_usd is not None and longer.budget_usd is not None
    assert plain.budget_usd == longer.budget_usd == Decimal(text)
    assert str(plain.budget_usd) == str(longer.budget_usd)
