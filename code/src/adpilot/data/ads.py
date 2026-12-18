"""Repository for ``ads.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import Ad


class AdRepo(KeyedRepo[Ad]):
    """``ads``; key ``ad_id``.

    Each returned ``Ad`` keeps the raw ``media_path`` text and exposes the split list as
    ``Ad.media_paths`` (one path per non-blank line; ``''`` gives ``[]``).
    """

    TABLE = "ads"
    KEY = ("ad_id",)
    MODEL = Ad
