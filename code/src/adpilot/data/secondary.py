"""Repository for ``secondary_reports.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import SecondaryReport


class SecondaryRepo(KeyedRepo[SecondaryReport]):
    """``secondary_reports``; key ``report_id``."""

    TABLE = "secondary_reports"
    KEY = ("report_id",)
    MODEL = SecondaryReport

    def for_delivery(self, delivery_id: str) -> list[SecondaryReport]:
        """Every version of every metric of one delivery. No as_of rule is applied."""
        return self._select({"delivery_id": delivery_id})
