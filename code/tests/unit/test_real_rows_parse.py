"""Every real Dataset row parses into its strict input model (Requirements 2.4, 2.10).

Reads the real ``dataset/`` folder read-only through the repositories and readers. The
expected counts and facts come from ``docs/data_findings.md``. A missing Dataset folder is a
failure, never a skip.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

from adpilot.data import Repositories
from adpilot.domain.inputs import (
    ABTestRow,
    Ad,
    AdLimit,
    Brief,
    Delivery,
    OutcomeReport,
    Request,
    Scope,
    SecondaryReport,
    VideoSegment,
)

# tests/unit/<this file> -> code/ -> repository root -> dataset/
DATASET = Path(__file__).resolve().parents[3] / "dataset"

EXPECTED_ROWS: dict[str, tuple[int, type[BaseModel]]] = {
    "ab_tests": (210, ABTestRow),
    "ad_limits": (792, AdLimit),
    "ads": (221, Ad),
    "case_scopes": (1239, Scope),
    "delivery_report": (2155, Delivery),
    "outcome_reports": (4571, OutcomeReport),
    "secondary_reports": (2193, SecondaryReport),
    "video_segment_metrics": (594, VideoSegment),
}


@pytest.fixture(scope="module")
def repos() -> Repositories:
    if not DATASET.is_dir():
        pytest.fail(f"The Dataset folder is missing: {DATASET}")
    return Repositories.from_dataset(DATASET)


@pytest.fixture(scope="module")
def table_rows(repos: Repositories) -> dict[str, Sequence[BaseModel]]:
    """Every row of every sqlite table, parsed once for the whole module."""
    return {
        "ab_tests": repos.ab_tests.all(),
        "ad_limits": repos.ad_limits.all(),
        "ads": repos.ads.all(),
        "case_scopes": repos.scopes.all(),
        "delivery_report": repos.deliveries.all(),
        "outcome_reports": repos.outcomes.all(),
        "secondary_reports": repos.secondary.all(),
        "video_segment_metrics": repos.video_segments.all(),
    }


@pytest.fixture(scope="module")
def scored(repos: Repositories) -> list[Request]:
    return repos.requests.read(DATASET / "marketing_requests.csv")


@pytest.fixture(scope="module")
def sample(repos: Repositories) -> list[Request]:
    return repos.requests.read(DATASET / "sample_marketing_requests.csv")


@pytest.mark.parametrize("table", sorted(EXPECTED_ROWS))
def test_every_row_of_every_table_parses(
    table: str, table_rows: dict[str, Sequence[BaseModel]]
) -> None:
    expected_count, model = EXPECTED_ROWS[table]
    rows = table_rows[table]
    assert len(rows) == expected_count
    assert all(type(row) is model for row in rows)


def test_peer_scopes_are_derived_from_null_case_id(
    table_rows: dict[str, Sequence[BaseModel]],
) -> None:
    scopes = [row for row in table_rows["case_scopes"] if isinstance(row, Scope)]
    peers = [scope for scope in scopes if scope.kind == "peer"]
    assert len(peers) == 45
    assert all(scope.case_id is None and scope.eligible is None for scope in peers)


def test_media_paths_split_into_lists(table_rows: dict[str, Sequence[BaseModel]]) -> None:
    ads = [row for row in table_rows["ads"] if isinstance(row, Ad)]
    assert sum(1 for ad in ads if len(ad.media_paths) > 1) == 6
    assert sum(1 for ad in ads if ad.media_paths == []) == 8
    assert sum(len(ad.media_paths) for ad in ads) == 240


def test_every_brief_parses_with_a_distinct_campaign(repos: Repositories) -> None:
    briefs = repos.briefs.all()
    assert len(briefs) == 30
    assert all(type(brief) is Brief for brief in briefs)
    assert len({brief.campaign_id for brief in briefs}) == 30


def test_both_request_files_parse(scored: list[Request], sample: list[Request]) -> None:
    assert len(scored) == 500
    assert len(sample) == 37
    for request in [*scored, *sample]:
        assert type(request.as_of) is date
        assert type(request.decision_deadline) is date
        assert request.budget_usd is not None


def test_the_one_zero_budget_stays_zero(sample: list[Request], scored: list[Request]) -> None:
    zero = [r for r in sample if r.budget_usd == Decimal(0)]
    assert len(zero) == 1
    assert zero[0].case_id == "case_34"  # data_findings.md, request profile
    assert zero[0].budget_usd is not None and zero[0].budget_usd == 0
    assert not any(r.budget_usd == Decimal(0) for r in scored)
