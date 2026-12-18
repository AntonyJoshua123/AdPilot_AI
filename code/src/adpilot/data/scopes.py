"""Repository for ``case_scopes.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import Scope


class ScopeRepo(KeyedRepo[Scope]):
    """``case_scopes``; key ``scope_id``. ``Scope.kind`` is derived from ``case_id``."""

    TABLE = "case_scopes"
    KEY = ("scope_id",)
    MODEL = Scope

    def for_case(self, case_id: str) -> list[Scope]:
        """Every scope of one case (``case_id = ?``), eligible or not."""
        return self._select({"case_id": case_id})

    def peers(self) -> list[Scope]:
        """Every peer scope (``case_id IS NULL``)."""
        return self._select({"case_id": None})
