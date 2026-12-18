"""Input models bound to the real Dataset tables and columns.

Field names equal the column names in ``docs/data_findings.md`` section
"Structure per table", so a row maps to a model without renaming.

Conversion rules shared by every model:

- A sqlite REAL (a float) becomes ``Decimal(str(value))``, never ``Decimal(value)``.
- A ``YYYY-MM-DD`` text column becomes a ``date``; any other date format is rejected.
- Nullable columns are ``X | None``; NOT NULL columns are plain types.
- The declared sqlite CHECK constraints are re-checked, so a surprising row fails loudly.

Models are strict (no silent coercion of ``"12"`` to ``12`` or ``True`` to ``1``),
forbid unknown fields, and are frozen because input records are read-only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    computed_field,
    model_validator,
)
from pydantic_core import PydanticCustomError

Operator = Literal["<=", ">=", "<", ">"]
"""Comparison operator of a Request's secondary limit."""

ScopeKind = Literal["client", "peer"]
"""Kind of a scope, derived from ``case_id``. The data has no archive kind."""


# --------------------------------------------------------------------------- converters


def _to_decimal(value: object) -> Decimal:
    """Convert a sqlite or CSV number to Decimal without float artefacts."""
    if isinstance(value, bool):
        raise ValueError("a boolean is not a number")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        result = Decimal(str(value))
    elif isinstance(value, str):
        try:
            result = Decimal(value)
        except InvalidOperation:
            raise ValueError(f"not a decimal number: {value!r}") from None
    else:
        raise ValueError(f"expected a number, got {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"NaN and infinity are not allowed: {value!r}")
    return result


def _to_decimal_or_none_if_blank(value: object) -> Decimal | None:
    """CSV cells: ``None`` and blank text stay ``None``; anything else must be a number."""
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return _to_decimal(value)


_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _to_date(value: object) -> date:
    """Accept a ``date`` or a ``YYYY-MM-DD`` string; reject every other form."""
    if isinstance(value, datetime):
        raise ValueError("expected a date, got a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _ISO_DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"not a valid calendar date: {value!r}") from None
    raise ValueError(f"expected a YYYY-MM-DD date, got {value!r}")


def _to_eligible_flag(value: object) -> object:
    """``eligible`` is 0, 1, or NULL. A boolean is rejected (it is not the stored value)."""
    if isinstance(value, bool):
        raise ValueError("eligible must be 0, 1, or NULL, not a boolean")
    return value


Money = Annotated[Decimal, BeforeValidator(_to_decimal)]
NonNegMoney = Annotated[Decimal, BeforeValidator(_to_decimal), Field(ge=0)]
BlankableMoney = Annotated[Decimal | None, BeforeValidator(_to_decimal_or_none_if_blank)]
IsoDate = Annotated[date, BeforeValidator(_to_date)]
NonNegInt = Annotated[int, Field(ge=0)]
EligibleFlag = Annotated[Literal[0, 1] | None, BeforeValidator(_to_eligible_flag)]


def _check_failed(field: str, message: str) -> PydanticCustomError:
    """A model-level CHECK error that still names the failing field."""
    return PydanticCustomError("check_constraint", message, {"field": field})


class _InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


# --------------------------------------------------------------------------- errors


class DataValidationError(ValueError):
    """A Dataset row failed validation. Names the table, the row ID, and the field."""

    def __init__(
        self,
        table: str,
        row_id: str,
        field: str,
        message: str,
        *,
        errors: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.table = table
        self.row_id = row_id
        self.field = field
        self.message = message
        self.errors = errors or ((field, message),)
        super().__init__(str(self))

    def __str__(self) -> str:
        text = f"{self.table}: row {self.row_id}: field {self.field}: {self.message}"
        others = self.errors[1:]
        if others:
            names = ", ".join(name for name, _ in others)
            text += f" (and {len(others)} more: {names})"
        return text

    @classmethod
    def from_pydantic(cls, table: str, row_id: str, exc: ValidationError) -> DataValidationError:
        """Convert a Pydantic ``ValidationError`` for one row."""
        details: list[tuple[str, str]] = []
        for error in exc.errors(include_url=False):
            loc = error["loc"]
            if loc:
                name = ".".join(str(part) for part in loc)
            else:
                name = str(error.get("ctx", {}).get("field", "<row>"))
            details.append((name, error["msg"]))
        if not details:
            details.append(("<row>", str(exc)))
        field, message = details[0]
        return cls(table, row_id, field, message, errors=tuple(details))


def parse_row[M: BaseModel](
    model: type[M], row: Mapping[str, object], *, table: str, row_id: str
) -> M:
    """Validate one row; raise ``DataValidationError`` naming table, row ID, and field."""
    try:
        return model.model_validate(dict(row))
    except ValidationError as exc:
        raise DataValidationError.from_pydantic(table, row_id, exc) from exc


# --------------------------------------------------------------------------- requests and briefs


class Request(_InputModel):
    """One row of ``marketing_requests.csv`` or ``sample_marketing_requests.csv`` (13 columns)."""

    case_id: str
    campaign_id: str
    question: str
    as_of: IsoDate
    decision_deadline: IsoDate
    budget_usd: BlankableMoney
    objective: str
    success_event: str
    outcome_value_usd: BlankableMoney
    incentive_cost_usd: BlankableMoney
    secondary_metric: str
    secondary_operator: Operator
    secondary_limit_pct: Money


class Brief(_InputModel):
    """One file of ``campaign_briefs/``. Budget lines stay text; they are not numbers."""

    campaign_id: str
    file_name: str
    title: str
    about: str
    primary_metric: str
    qualifying_outcome: str
    total_budget_text: str
    testing_allowance_text: str
    decision_deadline_text: str
    raw_markdown: str


# --------------------------------------------------------------------------- sqlite tables


class Scope(_InputModel):
    """One row of ``case_scopes``. ``kind`` is derived from ``case_id`` and cannot be set."""

    scope_id: str
    case_id: str | None
    country: str
    region: str | None
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None
    eligible: EligibleFlag
    max_spend_usd: NonNegMoney | None

    @model_validator(mode="before")
    @classmethod
    def _accept_only_derived_kind(cls, data: Any) -> Any:
        # A dumped Scope carries the derived ``kind``; accept it only when it agrees.
        if isinstance(data, Mapping) and "kind" in data:
            data = dict(data)
            given = data.pop("kind")
            derived = "peer" if data.get("case_id") is None else "client"
            if given != derived:
                raise PydanticCustomError(
                    "derived_kind",
                    "kind is derived from case_id ({derived}); '{given}' is not allowed",
                    {"field": "kind", "given": given, "derived": derived},
                )
        return data

    @model_validator(mode="after")
    def _check_peer_or_client(self) -> Self:
        # CHECK (case_id IS NOT NULL AND eligible IS NOT NULL
        #     OR case_id IS NULL AND eligible IS NULL AND max_spend_usd IS NULL)
        if self.case_id is not None:
            if self.eligible is None:
                raise _check_failed(
                    "eligible", "a client scope (case_id set) needs eligible 0 or 1"
                )
        else:
            if self.eligible is not None:
                raise _check_failed("eligible", "a peer scope (case_id NULL) needs eligible NULL")
            if self.max_spend_usd is not None:
                raise _check_failed(
                    "max_spend_usd", "a peer scope (case_id NULL) needs max_spend_usd NULL"
                )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kind(self) -> ScopeKind:
        """``peer`` when ``case_id`` is NULL, ``client`` otherwise."""
        return "peer" if self.case_id is None else "client"


class AdLimit(_InputModel):
    """One row of ``ad_limits``: a dollar cap for one (scope, ad) pair."""

    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: NonNegMoney | None
    remaining_capacity: NonNegInt | None
    effective_on: IsoDate
    reported_on: IsoDate
    reason: str

    @model_validator(mode="after")
    def _check_one_limit_filled(self) -> Self:
        if self.max_spend_usd is None and self.remaining_capacity is None:
            raise _check_failed(
                "max_spend_usd, remaining_capacity",
                "max_spend_usd or remaining_capacity must be filled",
            )
        return self


def split_media_paths(text: str) -> list[str]:
    """Split a raw ``ads.media_path`` value into paths: one per non-blank line, stripped.

    The empty string ``''`` (the column default) gives an empty list.
    """
    return [line.strip() for line in text.splitlines() if line.strip()]


class Ad(_InputModel):
    """One row of ``ads``. ``media_path`` is the raw text (may hold several lines, or '')."""

    ad_id: str
    campaign_id: str
    ad_copy: str | None
    cta: str | None
    media_path: str
    ad_source: Literal["campaign", "peer"]
    brand: str

    @property
    def media_paths(self) -> list[str]:
        """``media_path`` split on line breaks; ``''`` gives ``[]``. Not a stored field."""
        return split_media_paths(self.media_path)


class Delivery(_InputModel):
    """One row of ``delivery_report``."""

    delivery_id: str
    scope_id: str
    delivery_date: IsoDate
    impressions: NonNegInt
    clicks: NonNegInt
    interactions: NonNegInt | None
    video_starts: NonNegInt | None
    spend_usd: NonNegMoney
    ad_id: str


class OutcomeReport(_InputModel):
    """One row of ``outcome_reports``. A NULL ``count`` means pending."""

    report_id: str
    delivery_id: str
    event: str
    stage: Literal["funnel", "outcome"]
    count: NonNegInt | None
    reported_on: IsoDate
    settles_on: IsoDate | None
    measurement_definition: str | None

    @model_validator(mode="after")
    def _check_settles_on(self) -> Self:
        # CHECK (settles_on IS NULL OR (count IS NULL AND settles_on >= reported_on))
        if self.settles_on is not None:
            if self.count is not None:
                raise _check_failed("count", "a row with settles_on must have count NULL")
            if self.settles_on < self.reported_on:
                raise _check_failed("settles_on", "settles_on must not be before reported_on")
        return self


class SecondaryReport(_InputModel):
    """One row of ``secondary_reports``. A NULL ``numerator`` means pending."""

    report_id: str
    delivery_id: str
    metric: str
    numerator: NonNegInt | None
    denominator: NonNegInt | None
    window_days: NonNegInt
    reported_on: IsoDate
    settles_on: IsoDate | None

    @model_validator(mode="after")
    def _check_constraints(self) -> Self:
        if self.numerator is not None:
            if self.denominator is None:
                raise _check_failed("denominator", "a filled numerator needs a denominator")
            if self.numerator > self.denominator:
                raise _check_failed("numerator", "numerator must be between 0 and denominator")
        if self.settles_on is not None:
            if self.numerator is not None:
                raise _check_failed("numerator", "a row with settles_on must have numerator NULL")
            if self.settles_on < self.reported_on:
                raise _check_failed("settles_on", "settles_on must not be before reported_on")
        return self


class ABTestRow(_InputModel):
    """One row of ``ab_tests``. Composite key (comparison_id, arm_id, delivery_id)."""

    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: IsoDate


class VideoSegment(_InputModel):
    """One row of ``video_segment_metrics``. Times are milliseconds."""

    segment_report_id: str
    delivery_id: str
    segment_start_ms: NonNegInt
    segment_end_ms: int
    playbacks_at_start: NonNegInt
    playbacks_at_end: NonNegInt
    cta_clicks: NonNegInt | None
    reported_on: IsoDate

    @model_validator(mode="after")
    def _check_constraints(self) -> Self:
        if self.segment_end_ms <= self.segment_start_ms:
            raise _check_failed("segment_end_ms", "segment_end_ms must be after segment_start_ms")
        if self.playbacks_at_end > self.playbacks_at_start:
            raise _check_failed(
                "playbacks_at_end", "playbacks_at_end must be between 0 and playbacks_at_start"
            )
        return self
