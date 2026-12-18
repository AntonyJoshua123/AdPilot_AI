"""Repository for ``delivery_report.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import Delivery


class DeliveryRepo(KeyedRepo[Delivery]):
    """``delivery_report``; key ``delivery_id``."""

    TABLE = "delivery_report"
    KEY = ("delivery_id",)
    MODEL = Delivery

    def for_scope(self, scope_id: str) -> list[Delivery]:
        """Every delivery in one scope."""
        return self._select({"scope_id": scope_id})
