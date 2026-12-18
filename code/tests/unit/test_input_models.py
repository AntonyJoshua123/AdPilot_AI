"""Unit tests for the input models (task 2.2; Requirements 2.3, 2.5, 2.6, 2.10, 2.16).

All rows are small and hand-built. No Dataset file is read.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from adpilot.domain.inputs import (
    ABTestRow,
    Ad,
    AdLimit,
    Brief,
    DataValidationError,
    Delivery,
    OutcomeReport,
    Request,
    Scope,
    SecondaryReport,
    VideoSegment,
    parse_row,
)


def request_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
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
    row.update(overrides)
    return row


def brief_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "campaign_id": "campaign_91",
        "file_name": "synthetic-brand.md",
        "title": "Synthetic campaign",
        "about": "A made-up campaign.",
        "primary_metric": "Cost per outcome",
        "qualifying_outcome": "One synthetic event",
        "total_budget_text": "USD 500",
        "testing_allowance_text": "Up to USD 200",
        "decision_deadline_text": "Within three days of the reporting cutoff",
        "raw_markdown": "# Synthetic campaign\n",
    }
    row.update(overrides)
    return row


def scope_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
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
    }
    row.update(overrides)
    return row


def peer_scope_row(**overrides: Any) -> dict[str, Any]:
    return scope_row(**{"case_id": None, "eligible": None, "max_spend_usd": None, **overrides})


def ad_limit_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "limit_id": "ad-limit_901",
        "scope_id": "scope_901",
        "ad_id": "ad_901",
        "max_spend_usd": 55.0,
        "remaining_capacity": None,
        "effective_on": "2026-06-05",
        "reported_on": "2026-06-05",
        "reason": "Synthetic reason text.",
    }
    row.update(overrides)
    return row


def ad_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "ad_id": "ad_901",
        "campaign_id": "campaign_91",
        "ad_copy": None,
        "cta": "Shop Now",
        "media_path": "media/synthetic/a.jpg\nmedia/synthetic/b.mp4",
        "ad_source": "campaign",
        "brand": "Synthetic Brand",
    }
    row.update(overrides)
    return row


def delivery_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "delivery_id": "delivery_901",
        "scope_id": "scope_901",
        "delivery_date": "2026-05-26",
        "impressions": 6400,
        "clicks": 168,
        "interactions": None,
        "video_starts": None,
        "spend_usd": 72.0,
        "ad_id": "ad_901",
    }
    row.update(overrides)
    return row


def outcome_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "report_id": "outcome-report_901",
        "delivery_id": "delivery_901",
        "event": "synthetic_event",
        "stage": "outcome",
        "count": 12,
        "reported_on": "2026-05-29",
        "settles_on": None,
        "measurement_definition": None,
    }
    row.update(overrides)
    return row


def secondary_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "report_id": "secondary-report_901",
        "delivery_id": "delivery_901",
        "metric": "synthetic_rate",
        "numerator": 3,
        "denominator": 25,
        "window_days": 7,
        "reported_on": "2026-06-03",
        "settles_on": None,
    }
    row.update(overrides)
    return row


def ab_test_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "comparison_id": "ab-test_901",
        "arm_id": "arm_01",
        "delivery_id": "delivery_901",
        "assignment_method": "Random split.",
        "changed_element": "The opening shot.",
        "held_fixed": "Copy, audience, and spend.",
        "reported_on": "2026-06-03",
    }
    row.update(overrides)
    return row


def video_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "segment_report_id": "video-segment_901",
        "delivery_id": "delivery_901",
        "segment_start_ms": 0,
        "segment_end_ms": 3000,
        "playbacks_at_start": 1180,
        "playbacks_at_end": 690,
        "cta_clicks": None,
        "reported_on": "2026-05-28",
    }
    row.update(overrides)
    return row


VALID_ROWS: list[tuple[type[BaseModel], dict[str, Any]]] = [
    (Request, request_row()),
    (Brief, brief_row()),
    (Scope, scope_row()),
    (Scope, peer_scope_row()),
    (AdLimit, ad_limit_row()),
    (Ad, ad_row()),
    (Delivery, delivery_row()),
    (OutcomeReport, outcome_row()),
    (SecondaryReport, secondary_row()),
    (ABTestRow, ab_test_row()),
    (VideoSegment, video_row()),
]
IDS = [f"{model.__name__}-{i}" for i, (model, _) in enumerate(VALID_ROWS)]


@pytest.mark.parametrize(("model", "row"), VALID_ROWS, ids=IDS)
def test_valid_row_parses(model: type[BaseModel], row: dict[str, Any]) -> None:
    record = parse_row(model, row, table="t", row_id="r")
    for name in row:
        assert hasattr(record, name)


@pytest.mark.parametrize(("model", "row"), VALID_ROWS, ids=IDS)
def test_extra_field_is_rejected(model: type[BaseModel], row: dict[str, Any]) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(model, {**row, "surprise": "x"}, table="t", row_id="r")
    assert info.value.field == "surprise"


def test_wrong_type_names_table_row_and_field() -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(
            Delivery,
            delivery_row(impressions="many"),
            table="delivery_report",
            row_id="delivery_901",
        )
    err = info.value
    assert (err.table, err.row_id, err.field) == ("delivery_report", "delivery_901", "impressions")
    text = str(err)
    assert "delivery_report" in text and "delivery_901" in text and "impressions" in text


@pytest.mark.parametrize(
    ("model", "row", "field"),
    [
        (Delivery, delivery_row(clicks="168"), "clicks"),
        (Delivery, delivery_row(clicks=True), "clicks"),
        (Delivery, delivery_row(clicks=-1), "clicks"),
        (Ad, ad_row(brand=None), "brand"),
        (Ad, ad_row(ad_source="archive"), "ad_source"),
        (Ad, ad_row(campaign_id=30), "campaign_id"),
        (OutcomeReport, outcome_row(stage="other"), "stage"),
        (Request, request_row(secondary_operator="=<"), "secondary_operator"),
        (Request, request_row(secondary_limit_pct=""), "secondary_limit_pct"),
    ],
)
def test_wrong_value_is_rejected_with_field(
    model: type[BaseModel], row: dict[str, Any], field: str
) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(model, row, table="t", row_id="r")
    assert info.value.field == field


def test_real_float_becomes_exact_decimal() -> None:
    delivery = Delivery.model_validate(delivery_row(spend_usd=72.1))
    assert delivery.spend_usd == Decimal("72.1")
    assert str(delivery.spend_usd) == "72.1"
    assert delivery.spend_usd != Decimal(72.1)


def test_decimal_accepts_int_str_and_decimal() -> None:
    assert Delivery.model_validate(delivery_row(spend_usd=72)).spend_usd == Decimal("72")
    assert Delivery.model_validate(delivery_row(spend_usd="72.5")).spend_usd == Decimal("72.5")
    value = Decimal("1.25")
    assert Delivery.model_validate(delivery_row(spend_usd=value)).spend_usd == value


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "NaN", "Infinity", "abc"])
def test_decimal_rejects_bool_nan_inf_and_text(bad: object) -> None:
    with pytest.raises(ValidationError):
        Delivery.model_validate(delivery_row(spend_usd=bad))


def test_request_budget_and_blank_values_are_preserved() -> None:
    with_point = Request.model_validate(request_row(budget_usd="180.0"))
    without_point = Request.model_validate(request_row(budget_usd="180"))
    assert with_point.budget_usd == without_point.budget_usd == Decimal("180")
    zero = Request.model_validate(request_row(budget_usd="0"))
    assert zero.budget_usd == Decimal("0")
    blank = Request.model_validate(request_row(budget_usd=""))
    assert blank.budget_usd is None
    assert with_point.outcome_value_usd is None
    assert with_point.incentive_cost_usd is None
    filled = Request.model_validate(request_row(outcome_value_usd="26", incentive_cost_usd="0.55"))
    assert filled.outcome_value_usd == Decimal("26")
    assert filled.incentive_cost_usd == Decimal("0.55")
    assert with_point.secondary_limit_pct == Decimal("10.0")


def test_dates_parse_from_iso_text_and_date() -> None:
    request = Request.model_validate(request_row())
    assert request.as_of == date(2026, 6, 5)
    assert request.decision_deadline == date(2026, 6, 7)
    report = OutcomeReport.model_validate(outcome_row(reported_on=date(2026, 5, 29)))
    assert report.reported_on == date(2026, 5, 29)


@pytest.mark.parametrize(
    "bad",
    ["2026/06/05", "05-06-2026", "2026-6-5", "2026-02-30", "", 20260605, datetime(2026, 6, 5)],
)
def test_dates_reject_other_formats(bad: object) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(OutcomeReport, outcome_row(reported_on=bad), table="t", row_id="r")
    assert info.value.field == "reported_on"


def test_scope_kind_is_derived_from_case_id() -> None:
    client = Scope.model_validate(scope_row())
    peer = Scope.model_validate(peer_scope_row())
    assert client.kind == "client"
    assert peer.kind == "peer"
    assert peer.eligible is None and peer.max_spend_usd is None
    assert client.max_spend_usd == Decimal("74.0")


def test_scope_round_trips_with_its_derived_kind() -> None:
    scope = Scope.model_validate(scope_row())
    dumped = scope.model_dump()
    assert dumped["kind"] == "client"
    assert Scope.model_validate(dumped) == scope


@pytest.mark.parametrize(
    "row",
    [scope_row(kind="archive"), scope_row(kind="peer"), peer_scope_row(kind="client")],
)
def test_scope_kind_cannot_be_set_against_the_data(row: dict[str, Any]) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(Scope, row, table="case_scopes", row_id="scope_901")
    assert info.value.field == "kind"


@pytest.mark.parametrize(("eligible", "cap"), [(0, None), (1, 74.0)])
def test_scope_eligible_accepts_zero_and_one(eligible: int, cap: float | None) -> None:
    scope = Scope.model_validate(scope_row(eligible=eligible, max_spend_usd=cap))
    assert scope.eligible == eligible


@pytest.mark.parametrize("bad", [2, True, "1"])
def test_scope_eligible_rejects_other_values(bad: object) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(Scope, scope_row(eligible=bad), table="case_scopes", row_id="scope_901")
    assert info.value.field == "eligible"


@pytest.mark.parametrize(
    ("model", "row", "field"),
    [
        (Scope, scope_row(eligible=None), "eligible"),
        (Scope, peer_scope_row(eligible=1), "eligible"),
        (Scope, scope_row(case_id=None, eligible=None), "max_spend_usd"),
        (AdLimit, ad_limit_row(max_spend_usd=None), "max_spend_usd, remaining_capacity"),
        (OutcomeReport, outcome_row(settles_on="2026-06-01"), "count"),
        (OutcomeReport, outcome_row(count=None, settles_on="2026-05-01"), "settles_on"),
        (SecondaryReport, secondary_row(numerator=30), "numerator"),
        (SecondaryReport, secondary_row(denominator=None), "denominator"),
        (SecondaryReport, secondary_row(settles_on="2026-06-08"), "numerator"),
        (VideoSegment, video_row(segment_end_ms=0), "segment_end_ms"),
        (VideoSegment, video_row(playbacks_at_end=2000), "playbacks_at_end"),
    ],
)
def test_check_constraints_name_the_field(
    model: type[BaseModel], row: dict[str, Any], field: str
) -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(model, row, table="t", row_id="r")
    assert info.value.field == field


def test_pending_rows_parse() -> None:
    outcome = OutcomeReport.model_validate(outcome_row(count=None, settles_on="2026-06-01"))
    assert outcome.count is None and outcome.settles_on == date(2026, 6, 1)
    secondary = SecondaryReport.model_validate(
        secondary_row(numerator=None, settles_on="2026-06-08")
    )
    assert secondary.numerator is None


def test_ad_media_path_stays_raw_text() -> None:
    ad = Ad.model_validate(ad_row())
    assert ad.media_path == "media/synthetic/a.jpg\nmedia/synthetic/b.mp4"
    assert Ad.model_validate(ad_row(media_path="")).media_path == ""


def test_data_validation_error_lists_every_failing_field() -> None:
    with pytest.raises(DataValidationError) as info:
        parse_row(Delivery, delivery_row(clicks="x", ad_id=None), table="t", row_id="r")
    assert {name for name, _ in info.value.errors} == {"clicks", "ad_id"}
    assert "1 more" in str(info.value)
