"""Repository for ``ab_tests.sqlite``."""

from __future__ import annotations

from adpilot.data.base import SqliteRepo
from adpilot.domain.inputs import ABTestRow


class ABTestRepo(SqliteRepo[ABTestRow]):
    """``ab_tests``; composite key (``comparison_id``, ``arm_id``, ``delivery_id``).

    There is no ``get()``, because no single column identifies a row.
    """

    TABLE = "ab_tests"
    KEY = ("comparison_id", "arm_id", "delivery_id")
    MODEL = ABTestRow

    def for_comparison(self, comparison_id: str) -> list[ABTestRow]:
        """Every row (every arm and delivery) of one comparison."""
        return self._select({"comparison_id": comparison_id})

    def for_delivery(self, delivery_id: str) -> list[ABTestRow]:
        """Every row that names one delivery."""
        return self._select({"delivery_id": delivery_id})
