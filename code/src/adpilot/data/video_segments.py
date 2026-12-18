"""Repository for ``video_segment_metrics.sqlite``."""

from __future__ import annotations

from adpilot.data.base import KeyedRepo
from adpilot.domain.inputs import VideoSegment


class VideoSegmentRepo(KeyedRepo[VideoSegment]):
    """``video_segment_metrics``; key ``segment_report_id``."""

    TABLE = "video_segment_metrics"
    KEY = ("segment_report_id",)
    MODEL = VideoSegment

    def for_delivery(self, delivery_id: str) -> list[VideoSegment]:
        """Every segment row of one delivery. No as_of rule is applied."""
        return self._select({"delivery_id": delivery_id})
