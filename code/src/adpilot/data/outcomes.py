"""Repository for ``outcome_reports.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import OutcomeReport


class OutcomeRepo(KeyedRepo[OutcomeReport]):
    """``outcome_reports``; key ``report_id``."""

    TABLE = "outcome_reports"
    KEY = ("report_id",)
    MODEL = OutcomeReport

    def for_delivery(self, delivery_id: str) -> list[OutcomeReport]:
        """Every version of every event of one delivery. No as_of rule is applied."""
        return self._select({"delivery_id": delivery_id})
