"""Read-only data access: one repository per sqlite file, plus the brief and Request readers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from adpilot.data.ab_tests import ABTestRepo
from adpilot.data.ad_limits import AdLimitRepo
from adpilot.data.ads import AdRepo
from adpilot.data.base import KeyedRepo, SqliteRepo, open_readonly
from adpilot.data.briefs import BriefReader
from adpilot.data.deliveries import DeliveryRepo
from adpilot.data.outcomes import OutcomeRepo
from adpilot.data.requests import RequestReader
from adpilot.data.scopes import ScopeRepo
from adpilot.data.secondary import SecondaryRepo
from adpilot.data.video_segments import VideoSegmentRepo


@dataclass(frozen=True)
class Repositories:
    """Every reader of one Dataset folder. Each sqlite file is ``<table>.sqlite``."""

    scopes: ScopeRepo
    ad_limits: AdLimitRepo
    ads: AdRepo
    deliveries: DeliveryRepo
    outcomes: OutcomeRepo
    secondary: SecondaryRepo
    ab_tests: ABTestRepo
    video_segments: VideoSegmentRepo
    briefs: BriefReader
    requests: RequestReader

    @classmethod
    def from_dataset(cls, root: Path) -> Repositories:
        """Build every reader for the Dataset folder ``root``. A missing file raises."""

        def file(table: str) -> Path:
            return root / f"{table}.sqlite"

        return cls(
            scopes=ScopeRepo(file(ScopeRepo.TABLE)),
            ad_limits=AdLimitRepo(file(AdLimitRepo.TABLE)),
            ads=AdRepo(file(AdRepo.TABLE)),
            deliveries=DeliveryRepo(file(DeliveryRepo.TABLE)),
            outcomes=OutcomeRepo(file(OutcomeRepo.TABLE)),
            secondary=SecondaryRepo(file(SecondaryRepo.TABLE)),
            ab_tests=ABTestRepo(file(ABTestRepo.TABLE)),
            video_segments=VideoSegmentRepo(file(VideoSegmentRepo.TABLE)),
            briefs=BriefReader(root / "campaign_briefs"),
            requests=RequestReader(),
        )


__all__ = [
    "ABTestRepo",
    "AdLimitRepo",
    "AdRepo",
    "BriefReader",
    "DeliveryRepo",
    "KeyedRepo",
    "OutcomeRepo",
    "Repositories",
    "RequestReader",
    "ScopeRepo",
    "SecondaryRepo",
    "SqliteRepo",
    "VideoSegmentRepo",
    "open_readonly",
]
