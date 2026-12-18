"""Read-only repositories and readers, on synthetic sqlite files in ``tmp_path``.

The real Dataset is never opened here (task 2.4 parses every real row).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from adpilot.data import (
    ABTestRepo,
    AdLimitRepo,
    AdRepo,
    BriefReader,
    DeliveryRepo,
    KeyedRepo,
    OutcomeRepo,
    Repositories,
    RequestReader,
    ScopeRepo,
    SecondaryRepo,
    VideoSegmentRepo,
    open_readonly,
)
from adpilot.domain.ids import id_sort_key
from adpilot.domain.inputs import DataValidationError, split_media_paths

SCHEMAS = {
    "case_scopes": "scope_id TEXT PRIMARY KEY, case_id TEXT, country TEXT, region TEXT, "
    "audience TEXT, platform TEXT, channel TEXT, device TEXT, os TEXT, language TEXT, "
    "age_band TEXT, eligible INTEGER, max_spend_usd REAL",
    "ad_limits": "limit_id TEXT PRIMARY KEY, scope_id TEXT, ad_id TEXT, max_spend_usd REAL, "
    "remaining_capacity INTEGER, effective_on TEXT, reported_on TEXT, reason TEXT",
    "ads": "ad_id TEXT PRIMARY KEY, campaign_id TEXT, ad_copy TEXT, cta TEXT, "
    "media_path TEXT NOT NULL DEFAULT '', ad_source TEXT, brand TEXT",
    "delivery_report": "delivery_id TEXT PRIMARY KEY, scope_id TEXT, delivery_date TEXT, "
    "impressions INTEGER, clicks INTEGER, interactions INTEGER, video_starts INTEGER, "
    "spend_usd REAL, ad_id TEXT",
    "outcome_reports": "report_id TEXT PRIMARY KEY, delivery_id TEXT, event TEXT, stage TEXT, "
    "count INTEGER, reported_on TEXT, settles_on TEXT, measurement_definition TEXT",
    "secondary_reports": "report_id TEXT PRIMARY KEY, delivery_id TEXT, metric TEXT, "
    "numerator INTEGER, denominator INTEGER, window_days INTEGER, reported_on TEXT, "
    "settles_on TEXT",
    "ab_tests": "comparison_id TEXT, arm_id TEXT, delivery_id TEXT, assignment_method TEXT, "
    "changed_element TEXT, held_fixed TEXT, reported_on TEXT, "
    "PRIMARY KEY (comparison_id, arm_id, delivery_id)",
    "video_segment_metrics": "segment_report_id TEXT PRIMARY KEY, delivery_id TEXT, "
    "segment_start_ms INTEGER, segment_end_ms INTEGER, playbacks_at_start INTEGER, "
    "playbacks_at_end INTEGER, cta_clicks INTEGER, reported_on TEXT",
}

D = "2026-06-01"
ROWS: dict[str, list[tuple[object, ...]]] = {
    "case_scopes": [
        ("scope_10", "case_91", "KR", "Seoul", "a", "Facebook", "facebook_feed",
         None, None, "ko-KR", None, 1, 120.5),
        ("scope_9", "case_91", "KR", None, "a", "Facebook", "facebook_feed",
         None, None, None, None, 0, None),
        ("scope_2487", None, "US", None, "a", "Instagram", "instagram_feed",
         None, None, "en-US", None, None, None),
    ],
    "ad_limits": [
        ("ad-limit_10", "scope_10", "ad_1", 55.0, None, D, D, "cleared up to $55"),
        ("ad-limit_2", "scope_10", "ad_1", 0.0, None, D, "2026-06-02", "closed"),
        ("ad-limit_3", "scope_9", "ad_1", None, 4, D, D, "4 slots"),
    ],
    "ads": [
        ("ad_2", "campaign_91", "Copy", "Shop Now",
         "media/a.png\nmedia/b.mp4\r\n\n", "campaign", "B"),
        ("ad_1", "campaign_91", None, None, "", "peer", "B"),
    ],
    "delivery_report": [
        ("delivery_2487", "scope_10", D, 100, 5, None, None, 72.1, "ad_1"),
        ("delivery_10", "scope_10", D, 100, 5, 3, 40, 0.0, "ad_2"),
        ("delivery_9", "scope_9", D, 0, 0, None, None, 10.0, "ad_1"),
    ],
    "outcome_reports": [
        ("outcome-report_10", "delivery_9", "order", "outcome", None, D, "2026-06-09", None),
        ("outcome-report_9", "delivery_9", "order", "outcome", 3, "2026-05-30", None, "def"),
        ("outcome-report_1", "delivery_10", "order", "outcome", 0, D, None, None),
    ],
    "secondary_reports": [
        ("secondary-report_2", "delivery_9", "uninstall", 1, 10, 7, D, None),
        ("secondary-report_1", "delivery_10", "uninstall", None, None, 7, D, "2026-06-08"),
    ],
    "ab_tests": [
        ("ab-test_2", "arm_1", "delivery_9", "random", "copy", "image", D),
        ("ab-test_10", "arm_2", "delivery_2487", "random", "copy", "image", D),
        ("ab-test_10", "arm_1", "delivery_10", "random", "copy", "image", D),
        ("ab-test_2", "arm_2", "delivery_10", "random", "copy", "image", D),
    ],
    "video_segment_metrics": [
        ("video-segment_2", "delivery_10", 3000, 6000, 80, 60, 2, D),
        ("video-segment_1", "delivery_10", 0, 3000, 100, 80, None, D),
    ],
}


def make_db(folder: Path, table: str, rows: Sequence[tuple[object, ...]]) -> Path:
    path = folder / f"{table}.sqlite"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f'CREATE TABLE "{table}" ({SCHEMAS[table]})')
        if rows:
            marks = ", ".join("?" * len(rows[0]))
            conn.executemany(f'INSERT INTO "{table}" VALUES ({marks})', rows)
        conn.commit()
    return path


BRIEF_30 = """# Synthetic Brand \u00b7 Get more first workflows
- **Campaign ID** `campaign_30`

## What the campaign is about
Get developers to complete a first workflow.

## Success criteria
- **Primary metric** Cost per first workflow.
- **Qualifying outcome** One verified first workflow.
## Budget
- **Total budget** USD 530.
- **Testing allowance** Up to USD 260 of the total.
- **Decision deadline** Within three days of the cutoff.
"""

BRIEF_3 = BRIEF_30.replace("`campaign_30`", "campaign_3").replace("Synthetic Brand", "Other")


@pytest.fixture()
def dataset(tmp_path: Path) -> Path:
    for table, rows in ROWS.items():
        make_db(tmp_path, table, rows)
    briefs = tmp_path / "campaign_briefs"
    briefs.mkdir()
    (briefs / "synthetic-brand.md").write_text(BRIEF_30, encoding="utf-8")
    (briefs / "other-brand.md").write_text(BRIEF_3, encoding="utf-8")
    return tmp_path


@pytest.fixture()
def repos(dataset: Path) -> Repositories:
    return Repositories.from_dataset(dataset)


# --------------------------------------------------------------------------- ids


def test_id_sort_key_orders_by_number_not_text() -> None:
    ids = ["delivery_2487", "delivery_10", "delivery_9", "delivery_01"]
    assert sorted(ids, key=id_sort_key) == [
        "delivery_01", "delivery_9", "delivery_10", "delivery_2487",
    ]
    assert id_sort_key("delivery_9") < id_sort_key("delivery_10") < id_sort_key("delivery_2487")
    assert id_sort_key("outcome-report_5") == ("outcome-report", 5)


@pytest.mark.parametrize("bad", ["delivery", "delivery_", "delivery_x1", "_12", ""])
def test_id_sort_key_rejects_ids_without_numeric_suffix(bad: str) -> None:
    with pytest.raises(ValueError):
        id_sort_key(bad)


# --------------------------------------------------------------------------- read-only


def test_connection_is_read_only(dataset: Path) -> None:
    with closing(open_readonly(dataset / "ads.sqlite")) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM ads")


def test_missing_file_is_an_error_and_is_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "ads.sqlite"
    with pytest.raises(FileNotFoundError):
        AdRepo(missing)
    with pytest.raises(FileNotFoundError):
        open_readonly(missing)
    assert not missing.exists()


# --------------------------------------------------------------------------- sqlite repos


def test_rows_come_back_in_id_order(repos: Repositories) -> None:
    ids = [d.delivery_id for d in repos.deliveries.all()]
    assert ids == ["delivery_9", "delivery_10", "delivery_2487"]
    assert [s.scope_id for s in repos.scopes.all()] == ["scope_9", "scope_10", "scope_2487"]
    assert [r.limit_id for r in repos.ad_limits.all()] == [
        "ad-limit_2", "ad-limit_3", "ad-limit_10",
    ]


def test_get_returns_typed_row_or_none(repos: Repositories) -> None:
    delivery = repos.deliveries.get("delivery_2487")
    assert delivery is not None
    assert delivery.spend_usd == Decimal("72.1")
    assert delivery.delivery_date == date(2026, 6, 1)
    assert repos.deliveries.get("delivery_11") is None


def test_scope_repo_kind_eligible_and_queries(repos: Repositories) -> None:
    by_id = {s.scope_id: s for s in repos.scopes.all()}
    assert by_id["scope_10"].kind == "client"
    assert by_id["scope_10"].eligible == 1
    assert by_id["scope_10"].max_spend_usd == Decimal("120.5")
    assert by_id["scope_9"].eligible == 0
    assert by_id["scope_2487"].kind == "peer"
    assert by_id["scope_2487"].eligible is None
    assert [s.scope_id for s in repos.scopes.for_case("case_91")] == ["scope_9", "scope_10"]
    assert [s.scope_id for s in repos.scopes.peers()] == ["scope_2487"]


def test_ad_repo_splits_media_path(repos: Repositories) -> None:
    multi = repos.ads.get("ad_2")
    empty = repos.ads.get("ad_1")
    assert multi is not None and empty is not None
    assert multi.media_paths == ["media/a.png", "media/b.mp4"]
    assert empty.media_path == ""
    assert empty.media_paths == []
    assert split_media_paths("") == []


def test_filter_queries_return_all_versions_in_order(repos: Repositories) -> None:
    assert [r.report_id for r in repos.outcomes.for_delivery("delivery_9")] == [
        "outcome-report_9", "outcome-report_10",
    ]
    assert [r.report_id for r in repos.secondary.for_delivery("delivery_10")] == [
        "secondary-report_1",
    ]
    assert [r.limit_id for r in repos.ad_limits.for_pair("scope_10", "ad_1")] == [
        "ad-limit_2", "ad-limit_10",
    ]
    assert [d.delivery_id for d in repos.deliveries.for_scope("scope_10")] == [
        "delivery_10", "delivery_2487",
    ]
    segments = repos.video_segments.for_delivery("delivery_10")
    assert [s.segment_report_id for s in segments] == ["video-segment_1", "video-segment_2"]
    assert repos.outcomes.for_delivery("delivery_404") == []


def test_ab_test_repo_composite_key(repos: Repositories) -> None:
    assert not isinstance(repos.ab_tests, KeyedRepo)
    assert not hasattr(repos.ab_tests, "get")
    rows = repos.ab_tests.for_comparison("ab-test_10")
    assert [(r.comparison_id, r.arm_id, r.delivery_id) for r in rows] == [
        ("ab-test_10", "arm_1", "delivery_10"),
        ("ab-test_10", "arm_2", "delivery_2487"),
    ]
    assert [r.comparison_id for r in repos.ab_tests.all()] == [
        "ab-test_2", "ab-test_2", "ab-test_10", "ab-test_10",
    ]
    assert [r.comparison_id for r in repos.ab_tests.for_delivery("delivery_10")] == [
        "ab-test_2", "ab-test_10",
    ]


def test_bad_row_names_table_row_and_field(tmp_path: Path) -> None:
    path = make_db(
        tmp_path, "delivery_report",
        [("delivery_7", "scope_1", "06/01/2026", 1, 1, None, None, 1.0, "ad_1")],
    )
    with pytest.raises(DataValidationError) as info:
        DeliveryRepo(path).all()
    assert (info.value.table, info.value.row_id, info.value.field) == (
        "delivery_report", "delivery_7", "delivery_date",
    )


def test_key_without_numeric_suffix_is_a_validation_error(tmp_path: Path) -> None:
    path = make_db(tmp_path, "ads", [("ad-x", "campaign_1", None, None, "", "peer", "B")])
    with pytest.raises(DataValidationError) as info:
        AdRepo(path).all()
    assert (info.value.table, info.value.field) == ("ads", "ad_id")


def test_every_repository_class_is_provided() -> None:
    tables = {
        repo.TABLE
        for repo in (ScopeRepo, AdLimitRepo, AdRepo, DeliveryRepo, OutcomeRepo,
                     SecondaryRepo, ABTestRepo, VideoSegmentRepo)
    }
    assert tables == set(SCHEMAS)


# --------------------------------------------------------------------------- briefs


def test_brief_reader_finds_brief_by_campaign_id_line(dataset: Path) -> None:
    reader = BriefReader(dataset / "campaign_briefs")
    brief = reader.for_campaign("campaign_30")
    assert brief.file_name == "synthetic-brand.md"
    assert brief.campaign_id == "campaign_30"
    assert brief.title == "Synthetic Brand \u00b7 Get more first workflows"
    assert brief.about == "Get developers to complete a first workflow."
    assert brief.primary_metric == "Cost per first workflow."
    assert brief.total_budget_text == "USD 530."
    assert brief.testing_allowance_text == "Up to USD 260 of the total."
    assert brief.decision_deadline_text == "Within three days of the cutoff."
    # No backticks around the ID is accepted too, and the match is exact.
    assert reader.for_campaign("campaign_3").file_name == "other-brand.md"
    assert [b.campaign_id for b in reader.all()] == ["campaign_3", "campaign_30"]


def test_brief_reader_no_match_raises(dataset: Path) -> None:
    with pytest.raises(DataValidationError) as info:
        BriefReader(dataset / "campaign_briefs").for_campaign("campaign_99")
    assert info.value.table == "campaign_briefs"


def test_brief_reader_two_files_with_same_id_raise(dataset: Path) -> None:
    briefs = dataset / "campaign_briefs"
    (briefs / "copy.md").write_text(BRIEF_30, encoding="utf-8")
    with pytest.raises(DataValidationError) as info:
        BriefReader(briefs).for_campaign("campaign_30")
    assert "copy.md" in str(info.value)


# --------------------------------------------------------------------------- requests

HEADER = (
    "case_id,campaign_id,question,as_of,decision_deadline,budget_usd,objective,success_event,"
    "outcome_value_usd,incentive_cost_usd,secondary_metric,secondary_operator,secondary_limit_pct"
)


def request_line(case_id: str, budget: str, value: str = "", incentive: str = "") -> str:
    return (
        f'{case_id},campaign_91,"Divide the $180, then test.",2026-06-05,2026-06-07,{budget},'
        f"cost_per_outcome,order,{value},{incentive},uninstall,<=,10.0"
    )


def test_request_reader_preserves_budgets_and_blanks(tmp_path: Path) -> None:
    path = tmp_path / "requests.csv"
    lines = [
        HEADER,
        request_line("case_91", ""),
        request_line("case_92", "0"),
        request_line("case_93", "180.0", "25.5", "2"),
        request_line("case_94", "180"),
    ]
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    requests = RequestReader().read(path)
    assert [r.case_id for r in requests] == ["case_91", "case_92", "case_93", "case_94"]
    null_budget, zero_budget, with_fraction, whole = requests
    assert null_budget.budget_usd is None
    assert zero_budget.budget_usd == Decimal(0)
    assert zero_budget.budget_usd is not None
    assert with_fraction.budget_usd == whole.budget_usd == Decimal("180")
    assert str(with_fraction.budget_usd) == str(whole.budget_usd) == "180"
    assert with_fraction.outcome_value_usd == Decimal("25.5")
    assert with_fraction.incentive_cost_usd == Decimal("2")
    assert whole.outcome_value_usd is None and whole.incentive_cost_usd is None
    assert whole.question == "Divide the $180, then test."
    assert whole.as_of == date(2026, 6, 5)


def test_request_reader_bad_row_names_case_and_field(tmp_path: Path) -> None:
    path = tmp_path / "requests.csv"
    path.write_text(HEADER + "\n" + request_line("case_95", "lots") + "\n", encoding="utf-8")
    with pytest.raises(DataValidationError) as info:
        RequestReader().read(path)
    assert (info.value.table, info.value.row_id, info.value.field) == (
        "requests.csv", "case_95", "budget_usd",
    )
