"""The one shared Rounding_Helper (Requirements 3.5 and 5.11).

AdPilot computes with exact ``Decimal`` values and rounds only when a value is written to
output. Both the Calculator and the CSV writer round through :func:`round2`; no other module
calls ``quantize`` or picks a rounding mode.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

CENT = Decimal("0.01")
"""Two decimal places: the output precision of every non-whole amount."""


def round2(value: Decimal) -> Decimal:
    """Round ``value`` to 2 decimal places with round-half-even (banker's rounding).

    A value exactly halfway between two cents goes to the even cent: 5.125 becomes 5.12 and
    9.875 becomes 9.88. The result always has exactly two decimal places (``Decimal("4.5")``
    becomes ``Decimal("4.50")``), so ``round2(round2(x)) == round2(x)``.
    """
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)
