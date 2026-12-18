"""Property tests for the shared Rounding_Helper (task 2.16).

Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even.
**Validates: Requirements 3.5, 5.6, 5.11**

For any Decimal value, ``round2(value)`` equals the value rounded to the nearest cent; a value
exactly halfway between two cents goes to the even cent (5.125 -> 5.12, 9.875 -> 9.88);
``round2(round2(value)) == round2(value)``; and every output path that rounds (the CSV_Writer
in M1, the Calculator from task 3.3) produces the same rounded result for the same value.

Every value is generated as ``integer x 10**exponent`` so it is exact. The reference result is
computed with ``Fraction`` integer arithmetic and never calls ``round2`` or ``quantize``.
No Dataset file is read.
"""

from __future__ import annotations

import importlib
import inspect
import json
import re
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from adpilot.domain.rounding import round2
from adpilot.io.csv_writer import format_number, to_compact_json

# --------------------------------------------------------------------------- call sites

# Every output path that rounds a non-whole Decimal, as a function returning the rounded
# value it writes. All of them must agree with the reference and with each other.
# Task 3.3 adds the Calculator's output rounding here.
ROUNDING_SITES: list[tuple[str, Callable[[Decimal], Decimal]]] = [
    ("domain.rounding.round2", round2),
    ("io.csv_writer.format_number", lambda value: Decimal(format_number(value))),
]

# Modules that must have no rounding code of their own (no ``quantize``, no ``ROUND_`` mode)
# and must import the shared helper instead. Task 3.3 adds the Calculator module here.
ROUND2_ONLY_MODULES: list[str] = [
    "adpilot.io.csv_writer",
]

# --------------------------------------------------------------------------- strategies

MAGNITUDE = 10**13  # at most 14 digits before scaling: far inside the 28-digit context


@st.composite
def exact_decimals(draw: st.DrawFn) -> Decimal:
    """Any exact Decimal ``coefficient x 10**exponent``: negatives, zero, whole values with
    positive exponents (``1E+2``), and up to 9 decimal places."""
    coefficient = draw(st.integers(min_value=-MAGNITUDE, max_value=MAGNITUDE))
    exponent = draw(st.integers(min_value=-9, max_value=3))
    return Decimal(f"{coefficient}E{exponent}")


@st.composite
def exact_halves(draw: st.DrawFn) -> tuple[Decimal, int]:
    """A value exactly halfway between the cents ``q`` and ``q + 1`` (``q/100 + 0.005``),
    optionally with trailing zeros, returned with ``q``."""
    q = draw(st.integers(min_value=-MAGNITUDE, max_value=MAGNITUDE))
    zeros = draw(st.integers(min_value=0, max_value=4))
    thousandths = (10 * q + 5) * 10**zeros
    return Decimal(f"{thousandths}E{-3 - zeros}"), q


def non_whole(value: Decimal) -> bool:
    return value != value.to_integral_value()


# --------------------------------------------------------------------------- reference


def reference_cents(value: Decimal) -> int:
    """Round-half-even to whole cents with exact rational arithmetic (independent of round2)."""
    cents = Fraction(value) * 100
    floor = cents.numerator // cents.denominator
    remainder = cents - floor
    if remainder > Fraction(1, 2):
        return floor + 1
    if remainder == Fraction(1, 2):
        return floor + (floor % 2)  # odd floor goes up to the even neighbour
    return floor


def reference_value(value: Decimal) -> Decimal:
    return Decimal(reference_cents(value)) / 100


def reference_text(value: Decimal) -> str:
    """Fixed-point text with exactly two decimals; a zero result has no sign."""
    cents = reference_cents(value)
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole}.{frac:02d}"


# --------------------------------------------------------------------------- round2


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=300)
@given(value=exact_decimals())
def test_round2_matches_reference_half_even(value: Decimal) -> None:
    """**Validates: Requirements 3.5, 5.6, 5.11**"""
    rounded = round2(value)
    assert rounded == reference_value(value)
    assert rounded.as_tuple().exponent == -2
    assert abs(rounded - value) <= Decimal("0.005")


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=300)
@given(half=exact_halves())
def test_round2_sends_exact_halves_to_the_even_cent(half: tuple[Decimal, int]) -> None:
    """**Validates: Requirements 3.5, 5.6, 5.11**"""
    value, q = half
    even_cent = q if q % 2 == 0 else q + 1
    rounded = round2(value)
    assert rounded == Decimal(even_cent) / 100
    assert (rounded * 100) % 2 == 0
    assert abs(rounded - value) == Decimal("0.005")


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=300)
@given(value=st.one_of(exact_decimals(), exact_halves().map(lambda half: half[0])))
def test_round2_is_idempotent(value: Decimal) -> None:
    """**Validates: Requirements 3.5, 5.6, 5.11**"""
    once = round2(value)
    twice = round2(once)
    assert twice == once
    assert str(twice) == str(once)


def test_design_examples() -> None:
    """**Validates: Requirements 3.5, 5.11**"""
    assert str(round2(Decimal("5.125"))) == "5.12"
    assert str(round2(Decimal("9.875"))) == "9.88"
    assert format_number(Decimal("5.125")) == "5.12"
    assert format_number(Decimal("9.875")) == "9.88"


# --------------------------------------------------------------------------- output paths


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=300)
@given(value=st.one_of(exact_decimals(), exact_halves().map(lambda half: half[0])))
def test_every_rounding_site_agrees_with_the_reference(value: Decimal) -> None:
    """**Validates: Requirements 3.5, 5.6, 5.11**"""
    if not non_whole(value):
        return
    expected = reference_value(value)
    for name, site in ROUNDING_SITES:
        result = site(value)
        assert result == expected, name
        assert result.as_tuple().exponent == -2, name


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=300)
@given(value=st.one_of(exact_decimals(), exact_halves().map(lambda half: half[0])))
def test_csv_writer_number_text(value: Decimal) -> None:
    """**Validates: Requirements 3.5, 5.11**"""
    text = format_number(value)
    if non_whole(value):
        rounded = round2(value)
        # The writer's text is round2's text; a rounded zero is written without a sign.
        assert text == str(rounded.copy_abs() if rounded.is_zero() else rounded)
        assert text == reference_text(value)
    else:
        assert re.fullmatch(r"-?\d+", text)
        assert Decimal(text) == value
        assert text == str(int(value))


# Feature: adpilot-campaign-agent, Property 35: Shared rounding helper is round-half-even
@settings(max_examples=200)
@given(
    values=st.lists(
        st.one_of(
            exact_decimals(),
            exact_halves().map(lambda half: half[0]),
            st.integers(min_value=-MAGNITUDE, max_value=MAGNITUDE),
        ),
        max_size=8,
    )
)
def test_compact_json_number_tokens(values: list[Decimal | int]) -> None:
    """**Validates: Requirements 3.5, 5.11**"""
    document = {"values": values, "nested": [{"value": item} for item in values]}
    tokens = json.loads(to_compact_json(document), parse_float=str, parse_int=str)
    expected = [format_number(item) for item in values]
    assert tokens["values"] == expected
    assert [entry["value"] for entry in tokens["nested"]] == expected
    for token, item in zip(expected, values, strict=True):
        assert "e" not in token.lower()
        if isinstance(item, Decimal) and non_whole(item):
            assert token == reference_text(item)


@pytest.mark.parametrize("module_name", ROUND2_ONLY_MODULES)
def test_module_has_no_rounding_code_of_its_own(module_name: str) -> None:
    """**Validates: Requirements 5.11**"""
    module = importlib.import_module(module_name)
    source = inspect.getsource(module)
    assert "quantize" not in source
    assert "ROUND_" not in source
    assert getattr(module, "round2", None) is round2
