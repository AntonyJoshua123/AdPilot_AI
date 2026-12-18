"""Ordering of stored IDs of the form ``<prefix>_N``.

The Dataset mixes digit widths (``delivery_01``, ``delivery_9``, ``delivery_2487``), so
plain text order is wrong. IDs are ordered by prefix, then by the integer N. Nothing here
assumes that the numbers form a contiguous range.
"""

from __future__ import annotations

import re

_ID = re.compile(r"(?P<prefix>.+?)_(?P<number>[0-9]+)")


def id_sort_key(value: str) -> tuple[str, int]:
    """Return ``(prefix, N)`` for an ID ``<prefix>_N``, for example ``("delivery", 2487)``.

    Any number of ASCII digits is accepted (the Dataset uses widths 1 to 4). The prefix may
    itself contain ``-`` or ``_`` (``outcome-report_5``). An ID without a numeric suffix
    raises ``ValueError``; it is never silently sorted somewhere.
    """
    match = _ID.fullmatch(value)
    if match is None:
        raise ValueError(f"not an ID of the form <prefix>_N: {value!r}")
    return match["prefix"], int(match["number"])
