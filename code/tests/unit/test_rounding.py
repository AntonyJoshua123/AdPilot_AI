"""Unit tests for the shared Rounding_Helper (task 2.7; Requirements 3.5 and 5.11)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from adpilot.domain.rounding import round2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5.125", "5.12"),  # halfway, 2 is even: stays
        ("9.875", "9.88"),  # halfway, 7 is odd: goes up to the even 8
        ("2.675", "2.68"),
        ("2.665", "2.66"),
        ("0.005", "0.00"),
        ("0.015", "0.02"),
        ("-5.125", "-5.12"),
        ("-9.875", "-9.88"),
        ("5.1251", "5.13"),  # not halfway: nearest cent
        ("3.333333", "3.33"),
        ("6.666666", "6.67"),
    ],
)
def test_round2_is_round_half_even(value: str, expected: str) -> None:
    assert round2(Decimal(value)) == Decimal(expected)
    assert str(round2(Decimal(value))) == expected


def test_round2_always_has_two_decimal_places() -> None:
    assert str(round2(Decimal("4.5"))) == "4.50"
    assert str(round2(Decimal("6"))) == "6.00"
    assert str(round2(Decimal("1E+2"))) == "100.00"


def test_round2_is_idempotent() -> None:
    for text in ("5.125", "9.875", "0.004", "-1.005", "12"):
        once = round2(Decimal(text))
        assert round2(once) == once
        assert str(round2(once)) == str(once)
