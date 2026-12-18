"""Repository for ``ad_limits.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import AdLimit


class AdLimitRepo(KeyedRepo[AdLimit]):
    """``ad_limits``; key ``limit_id``."""

    TABLE = "ad_limits"
    KEY = ("limit_id",)
    MODEL = AdLimit

    def for_pair(self, scope_id: str, ad_id: str) -> list[AdLimit]:
        """Every version of the limit of one (scope, ad) pair. No date rule is applied."""
        return self._select({"scope_id": scope_id, "ad_id": ad_id})
