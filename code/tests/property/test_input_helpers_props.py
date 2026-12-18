"""Property tests for the input helpers: media path lists and ID order (task 2.15).

Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order).
**Validates: Requirements 2.12, 2.15**

Every input is generated. No Dataset file is read; the repository check writes a tiny
sqlite file to a ``tempfile`` folder.
"""

from __future__ import annotations

import random
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from adpilot.data import AdRepo
from adpilot.domain.ids import id_sort_key
from adpilot.domain.inputs import Ad, split_media_paths

# --------------------------------------------------------------------------- media paths

# Every character ``str.splitlines`` treats as a line boundary. A path never holds one.
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
# NUL is left out as well: it is not a realistic path character and sqlite text can't hold it.
_PATH_CHARS = st.characters(codec="utf-8", exclude_characters=LINE_BREAKS + "\x00")

# A path as stored after parsing: non-blank and with no surrounding whitespace.
paths = st.text(_PATH_CHARS, min_size=1, max_size=30).map(str.strip).filter(bool)
path_lists = st.lists(paths, max_size=8)

_SEPARATORS = st.sampled_from(["\n", "\r\n", "\r"])
_PADDING = st.text(alphabet=" \t\u3000\xa0", max_size=3)
blank_texts = st.text(alphabet=" \t\n\r\x0b\x0c\u3000\xa0", max_size=12)


@st.composite
def messy_join(draw: st.DrawFn, items: list[str]) -> str:
    """Join paths with mixed line breaks, padded lines, and blank lines in between."""
    parts: list[str] = []
    if draw(st.booleans()):
        parts.append(draw(blank_texts) + draw(_SEPARATORS))
    for index, item in enumerate(items):
        if index:
            parts.append(draw(_SEPARATORS))
            for _ in range(draw(st.integers(min_value=0, max_value=2))):
                parts.append(draw(_PADDING) + draw(_SEPARATORS))
        parts.append(draw(_PADDING) + item + draw(_PADDING))
    if draw(st.booleans()):
        parts.append(draw(_SEPARATORS) + draw(blank_texts))
    return "".join(parts)


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(items=path_lists, separator=_SEPARATORS)
def test_join_then_split_gives_the_same_list(items: list[str], separator: str) -> None:
    """**Validates: Requirements 2.12**"""
    assert split_media_paths(separator.join(items)) == items


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(data=st.data(), items=path_lists)
def test_blank_lines_and_padding_are_dropped(data: st.DataObject, items: list[str]) -> None:
    """**Validates: Requirements 2.12**"""
    text = data.draw(messy_join(items))
    assert split_media_paths(text) == items


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=100)
@given(text=blank_texts)
def test_empty_and_blank_text_give_no_paths(text: str) -> None:
    """**Validates: Requirements 2.12**"""
    assert split_media_paths("") == []
    assert split_media_paths(text) == []


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(text=st.text(max_size=60), separator=_SEPARATORS)
def test_splitting_is_idempotent(text: str, separator: str) -> None:
    """**Validates: Requirements 2.12**"""
    once = split_media_paths(text)
    assert split_media_paths(separator.join(once)) == once
    assert all(path and path == path.strip() for path in once)
    assert not any(any(mark in path for mark in LINE_BREAKS) for path in once)


# --------------------------------------------------------------------------- ID order

prefixes = st.from_regex(r"[a-z][a-z_-]{0,12}", fullmatch=True)
numbers = st.integers(min_value=0, max_value=10**7)
widths = st.integers(min_value=1, max_value=4)


def _write(prefix: str, number: int, width: int) -> str:
    """``<prefix>_N`` with N zero-padded to at least ``width`` digits (``delivery_01``)."""
    return f"{prefix}_{number:0{width}d}"


def _reference_key(value: str, prefix: str, number: int) -> tuple[str, int, str]:
    """What the order must be: prefix, then the integer N, then the raw text for ties."""
    return prefix, number, value


@st.composite
def id_sets(draw: st.DrawFn) -> list[tuple[str, str, int]]:
    """Distinct IDs ``(text, prefix, N)`` over a few prefixes, with gaps and mixed widths."""
    used_prefixes = draw(st.lists(prefixes, min_size=1, max_size=3, unique=True))
    drawn = draw(
        st.lists(
            st.tuples(st.sampled_from(used_prefixes), numbers, widths),
            min_size=1,
            max_size=25,
        )
    )
    unique: dict[str, tuple[str, str, int]] = {}
    for prefix, number, width in drawn:
        value = _write(prefix, number, width)
        unique[value] = (value, prefix, number)
    return list(unique.values())


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(prefix=prefixes, number=numbers, width=widths)
def test_id_sort_key_reads_prefix_and_number(prefix: str, number: int, width: int) -> None:
    """**Validates: Requirements 2.15**"""
    assert id_sort_key(_write(prefix, number, width)) == (prefix, number)


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(ids=id_sets(), order=st.randoms(use_true_random=False))
def test_sorting_by_id_sort_key_orders_by_number(
    ids: list[tuple[str, str, int]], order: random.Random
) -> None:
    """**Validates: Requirements 2.15**"""
    shuffled = [value for value, _, _ in ids]
    order.shuffle(shuffled)
    expected = [value for value, _, _ in sorted(ids, key=lambda row: _reference_key(*row))]
    # The repositories' total order: id_sort_key, then the raw text (breaks _01/_1 ties).
    assert sorted(shuffled, key=lambda value: (id_sort_key(value), value)) == expected
    # id_sort_key alone already orders by (prefix, N); a stable sort keeps tie order only.
    by_key = sorted(shuffled, key=id_sort_key)
    assert [id_sort_key(value) for value in by_key] == [
        (prefix, number) for _, prefix, number in sorted(ids, key=lambda row: row[1:])
    ]


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(prefix=prefixes, low=numbers, gap=st.integers(min_value=1, max_value=10**6))
@pytest.mark.parametrize("low_width", [1, 2, 4])
def test_smaller_number_sorts_first_whatever_the_width(
    prefix: str, low: int, gap: int, low_width: int
) -> None:
    """**Validates: Requirements 2.15**"""
    high = low + gap
    small, large = _write(prefix, low, low_width), _write(prefix, high, 1)
    assert id_sort_key(small) < id_sort_key(large)
    assert id_sort_key("delivery_9") < id_sort_key("delivery_10") < id_sort_key("delivery_2487")


_NOT_ASCII_DIGITS = st.characters(codec="utf-8", exclude_characters="0123456789")
_UNICODE_DIGITS = st.sampled_from(["\u0663", "\uff15", "\u096b", "\u00b2"])
_DIGITS = st.from_regex(r"[0-9]{1,4}", fullmatch=True)

bad_ids = st.one_of(
    prefixes,  # no suffix at all
    prefixes.map(lambda prefix: prefix + "_"),  # underscore, no digits
    _DIGITS,  # digits, no underscore
    _DIGITS.map(lambda digits: "_" + digits),  # empty prefix
    st.tuples(prefixes, _DIGITS).map(lambda pair: f"{pair[0]}-{pair[1]}"),  # wrong separator
    st.tuples(prefixes, _DIGITS, _NOT_ASCII_DIGITS).map(lambda t: f"{t[0]}_{t[1]}{t[2]}"),
    st.tuples(prefixes, _UNICODE_DIGITS).map(lambda pair: f"{pair[0]}_{pair[1]}"),
)


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=200)
@given(value=bad_ids)
def test_id_without_numeric_suffix_raises(value: str) -> None:
    """**Validates: Requirements 2.15**"""
    with pytest.raises(ValueError):
        id_sort_key(value)


# --------------------------------------------------------------------------- repository

_ADS_SCHEMA = (
    "ad_id TEXT PRIMARY KEY, campaign_id TEXT, ad_copy TEXT, cta TEXT, "
    "media_path TEXT NOT NULL DEFAULT '', ad_source TEXT, brand TEXT"
)


@st.composite
def ad_tables(draw: st.DrawFn) -> list[tuple[str, int, list[str], str]]:
    """Ads ``(ad_id, N, paths, raw media_path)`` with distinct IDs, gaps, and mixed widths."""
    drawn = draw(st.lists(st.tuples(numbers, widths), min_size=1, max_size=12))
    rows: dict[str, tuple[str, int, list[str], str]] = {}
    for number, width in drawn:
        ad_id = _write("ad", number, width)
        items = draw(path_lists)
        rows[ad_id] = (ad_id, number, items, draw(messy_join(items)))
    return list(rows.values())


# Feature: adpilot-campaign-agent, Property 41: Input helpers (media list and ID order)
@settings(max_examples=100, deadline=None)
@given(rows=ad_tables())
def test_ad_repository_orders_by_number_and_splits_media(
    rows: list[tuple[str, int, list[str], str]],
) -> None:
    """**Validates: Requirements 2.12, 2.15**"""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ads.sqlite"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute(f'CREATE TABLE "ads" ({_ADS_SCHEMA})')
            conn.executemany(
                'INSERT INTO "ads" VALUES (?, ?, ?, ?, ?, ?, ?)',
                [(ad_id, "campaign_1", None, None, raw, "campaign", "B")
                 for ad_id, _, _, raw in rows],
            )
            conn.commit()
        ads: list[Ad] = AdRepo(path).all()
    expected = sorted(rows, key=lambda row: ("ad", row[1], row[0]))
    assert [ad.ad_id for ad in ads] == [ad_id for ad_id, _, _, _ in expected]
    assert [ad.media_path for ad in ads] == [raw for _, _, _, raw in expected]
    assert [ad.media_paths for ad in ads] == [items for _, _, items, _ in expected]
