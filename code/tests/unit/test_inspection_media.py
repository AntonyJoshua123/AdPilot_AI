"""Tests for the media inventory, path resolution and segment tracing in `--media`."""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path

from adpilot import inspection


def _write(path: Path, data: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _mp4_with_duration(duration: int, timescale: int, version: int = 0) -> bytes:
    if version == 1:
        body = b"\x01\x00\x00\x00" + bytes(16) + struct.pack(">IQ", timescale, duration)
    else:
        body = b"\x00\x00\x00\x00" + bytes(8) + struct.pack(">II", timescale, duration)
    mvhd = struct.pack(">I4s", 8 + len(body), b"mvhd") + body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    ftyp = struct.pack(">I4s", 12, b"ftyp") + b"isom"
    return ftyp + moov


def _make_dataset(dataset: Path) -> None:
    _write(dataset / "media" / "acme" / "a.jpg", b"1234")
    _write(dataset / "media" / "acme" / "Clip.MP4", _mp4_with_duration(5000, 1000))
    _write(dataset / "media" / "zed" / "b.mp4", _mp4_with_duration(2500, 500, version=1))
    _write(dataset / "media" / "zed" / "unused.png")
    conn = sqlite3.connect(dataset / "ads.sqlite")
    conn.executescript(
        """
        CREATE TABLE ads (ad_id TEXT PRIMARY KEY, media_path TEXT NOT NULL, ad_source TEXT);
        INSERT INTO ads VALUES ('ad_1', 'media/acme/a.jpg', 'campaign'),
            ('ad_2', 'media/acme/Clip.MP4', 'campaign'),
            ('ad_3', 'zed/b.mp4', 'peer'),
            ('ad_4', '', 'peer'),
            ('ad_5', 'media/acme/gone.mp4', 'campaign'),
            ('ad_6', 'media\\ACME\\clip.mp4', 'campaign');
        """
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(dataset / "delivery_report.sqlite")
    conn.executescript(
        """
        CREATE TABLE delivery_report (delivery_id TEXT PRIMARY KEY, ad_id TEXT);
        INSERT INTO delivery_report VALUES ('d1', 'ad_2'), ('d2', 'ad_3'), ('d3', 'ad_1'),
            ('d4', 'ad_2');
        """
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(dataset / "video_segment_metrics.sqlite")
    conn.executescript(
        """
        CREATE TABLE video_segment_metrics (
            segment_report_id TEXT PRIMARY KEY, delivery_id TEXT,
            segment_start_ms INTEGER, segment_end_ms INTEGER,
            playbacks_at_start INTEGER, playbacks_at_end INTEGER
        );
        INSERT INTO video_segment_metrics VALUES
            ('s1', 'd1', 0, 3000, 10, 5), ('s2', 'd1', 3000, 6000, 5, 2),
            ('s3', 'd2', 0, 1000, 10, 5), ('s4', 'd2', 900, 2000, 5, 2),
            ('s5', 'd3', 0, 1000, 10, 5),
            ('s6', 'd9', 0, 1000, 10, 5),
            ('s7', 'd4', 0, 3000, 10, 5);
        """
    )
    conn.commit()
    conn.close()


def test_extension_counts_and_brand_folders(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    files = inspection.scan_media(tmp_path)
    assert inspection.extension_counts(files) == {".jpg": 1, ".mp4": 2, ".png": 1}
    assert {item.brand for item in files} == {"acme", "zed"}
    assert next(item for item in files if item.rel.endswith("a.jpg")).size == 4
    assert inspection.media_kind(".mp4") == "video"
    assert inspection.media_kind(".jpg") == "image"
    assert inspection.media_kind(".csv") == "other"


def test_resolve_media_path_variants(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    index = inspection.build_media_index(inspection.scan_media(tmp_path))
    resolve = inspection.resolve_media_path
    assert resolve("media/acme/a.jpg", index).status == inspection.STATUS_EXACT
    assert resolve("zed/b.mp4", index).status == inspection.STATUS_MEDIA_RELATIVE
    assert resolve("media/ACME/a.jpg", index).status == inspection.STATUS_CASE_ONLY
    assert resolve("media/acme/gone.mp4", index).status == inspection.STATUS_MISSING
    assert resolve("   ", index).status == inspection.STATUS_EMPTY
    assert resolve("./media\\acme\\a.jpg", index).status == inspection.STATUS_EXACT


def test_ad_media_stats_and_unreferenced_files(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    files = inspection.scan_media(tmp_path)
    db = inspection.load_media_db(tmp_path)
    stats = inspection.analyze_ad_media(db.ads, inspection.build_media_index(files))
    assert stats.total_ads == 6
    assert stats.statuses[inspection.STATUS_EMPTY] == 1
    assert stats.statuses[inspection.STATUS_MISSING] == 1
    assert stats.statuses[inspection.STATUS_MEDIA_RELATIVE] == 1
    assert stats.statuses[inspection.STATUS_CASE_ONLY] == 1
    assert stats.backslashes == 1
    unreferenced = {item.rel for item in files} - set(stats.referenced)
    assert unreferenced == {"media/zed/unused.png"}


def test_multi_line_media_path_is_split_into_paths(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    index = inspection.build_media_index(inspection.scan_media(tmp_path))
    ads = [
        inspection.AdMedia("ad_a", "media/acme/a.jpg\nmedia/zed/unused.png\n", "campaign"),
        inspection.AdMedia("ad_b", "media/acme/a.jpg\nmedia/acme/nope.jpg", "campaign"),
    ]
    assert inspection.split_media_paths(ads[0].media_path) == [
        "media/acme/a.jpg",
        "media/zed/unused.png",
    ]
    stats = inspection.analyze_ad_media(ads, index)
    assert stats.multi_path_ads == 2
    assert stats.path_statuses[inspection.STATUS_EXACT] == 3
    assert stats.path_statuses[inspection.STATUS_MISSING] == 1
    assert stats.statuses[inspection.STATUS_MISSING] == 1
    assert stats.ads_sharing_a_file == 2


def test_delivery_starting_after_zero_is_reported_as_offset(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    index = inspection.build_media_index(inspection.scan_media(tmp_path))
    db = inspection.MediaDbData(
        ads=[inspection.AdMedia("ad_2", "media/acme/Clip.MP4", "campaign")],
        delivery_ad={"d1": "ad_2", "d2": "ad_2"},
        segments=[
            inspection.SegmentRow("s1", "d1", 0, 2000, 9, 5),
            inspection.SegmentRow("s2", "d2", 500, 2000, 9, 5),
            inspection.SegmentRow("s3", "d2", 2000, 6000, 5, 1),
        ],
    )
    analysis = inspection.analyze_segments(db, index, {ad.ad_id: ad for ad in db.ads})
    assert [item.delivery_id for item in analysis.offset_deliveries] == ["d2"]
    assert analysis.offset_start_values == {500: 1}
    assert analysis.ads_mixing_start_offsets == 1
    assert analysis.deliveries_end_after_duration == 1


def test_mp4_duration_from_mvhd(tmp_path: Path) -> None:
    _write(tmp_path / "v0.mp4", _mp4_with_duration(5000, 1000))
    _write(tmp_path / "v1.mp4", _mp4_with_duration(2500, 500, version=1))
    _write(tmp_path / "bad.mp4", b"not a video")
    assert inspection.read_mp4_duration_ms(tmp_path / "v0.mp4") == 5000
    assert inspection.read_mp4_duration_ms(tmp_path / "v1.mp4") == 5000
    assert inspection.read_mp4_duration_ms(tmp_path / "bad.mp4") is None
    assert inspection.read_mp4_duration_ms(tmp_path / "missing.mp4") is None


def test_segment_analysis_follows_delivery_to_ad_to_file(tmp_path: Path) -> None:
    _make_dataset(tmp_path)
    files = inspection.scan_media(tmp_path)
    db = inspection.load_media_db(tmp_path)
    index = inspection.build_media_index(files)
    ads_by_id = {ad.ad_id: ad for ad in db.ads}
    analysis = inspection.analyze_segments(db, index, ads_by_id)
    assert analysis.rows == 7
    assert analysis.distinct_deliveries == 5
    assert analysis.deliveries_without_report == 1
    assert analysis.row_outcomes["ends at an existing video file"] == 5
    assert analysis.row_outcomes["delivery_id not in delivery_report"] == 1
    assert analysis.row_outcomes["ends at an existing file that is not a video type (.jpg)"] == 1
    assert analysis.distinct_videos == 3
    assert (analysis.min_start_ms, analysis.max_end_ms) == (0, 6000)
    assert analysis.length_stats == (1000, 1100.0, 3000)
    assert analysis.ads_with_several_deliveries == 1
    assert analysis.ads_with_different_boundaries == 1
    assert analysis.layouts["starts at 0, tiles with no gaps or overlaps"] == 4
    assert analysis.layouts["starts at 0, has overlaps"] == 1
    by_rel = {item.rel: item for item in analysis.durations}
    assert by_rel["media/acme/Clip.MP4"].duration_ms == 5000
    assert [item.rel for item in analysis.segment_end_after_duration] == ["media/acme/Clip.MP4"]


def test_media_report_written_without_touching_dataset(tmp_path: Path) -> None:
    root = tmp_path / "code"
    root.mkdir()
    dataset = tmp_path / "dataset"
    _make_dataset(dataset)
    before = sorted((p.relative_to(dataset), p.stat().st_size) for p in dataset.rglob("*"))
    report = inspection.run_media(root)
    after = sorted((p.relative_to(dataset), p.stat().st_size) for p in dataset.rglob("*"))
    assert before == after
    written = (root / inspection.MEDIA_FILE).read_bytes()
    assert b"\r" not in written
    assert written.decode("utf-8") == report
    assert "WHAT video_segment_metrics ROWS REFERENCE" in report
    assert inspection.main(["--media"], root=root) == 0
