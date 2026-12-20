"""Tests for the GEO-Bench dataset loader (T4-1).

Every test runs with sockets blocked. The loader logic is tested against a
synthetic 1000-row fixture injected through ``datasets.load_dataset`` so no
GEO-Bench content is stored in the repository. One extra test reads the real
dataset from the local Hugging Face cache in offline mode and is skipped when
that cache is absent.
"""

from __future__ import annotations

import re
import socket
from collections import Counter
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from benchmarks.datasets import geobench
from benchmarks.datasets.geobench import (
    DATASET_ID,
    DEFAULT_REVISION,
    BenchItem,
    DatasetUnavailableError,
    Source,
    load_geobench,
)

ITEM_COUNT = 1000
# Row indices whose source pool is smaller than 5 in the real test split.
SPECIAL_ROWS: dict[int, tuple[int, int]] = {984: (4, 3), 988: (3, 2), 989: (4, 3)}
TARGET_DISTRIBUTION: dict[int, int] = {0: 197, 1: 189, 2: 200, 3: 215, 4: 199}
TAG_LENGTH_DISTRIBUTION: dict[int, int] = {2: 125, 5: 6, 6: 87, 7: 239, 8: 270, 9: 271, 10: 2}


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _FakeLoadDataset:
    """Stand-in for ``datasets.load_dataset`` that records its arguments."""

    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.rows = rows
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, path: str, name: str | None = None, **kwargs: Any) -> Any:
        self.calls.append({"path": path, "name": name, **kwargs})
        if self.error is not None:
            raise self.error
        return self.rows


def _synthetic_rows() -> list[dict[str, Any]]:
    """Build 1000 synthetic rows matching the real split's shape statistics."""
    remaining_targets: list[int] = []
    for target, count in TARGET_DISTRIBUTION.items():
        remaining_targets.extend([target] * count)
    for target, _ in SPECIAL_ROWS.values():
        remaining_targets.remove(target)

    tag_lengths: list[int] = []
    for length, count in TAG_LENGTH_DISTRIBUTION.items():
        tag_lengths.extend([length] * count)

    rows: list[dict[str, Any]] = []
    target_cursor = 0
    for index in range(ITEM_COUNT):
        special = SPECIAL_ROWS.get(index)
        if special is None:
            source_count = 5
            target_index = remaining_targets[target_cursor]
            target_cursor += 1
        else:
            source_count, target_index = special
        sources = [
            {
                "url": f"https://example.invalid/item/{index}/source/{source_index}",
                "raw_text": f"synthetic raw text {index}-{source_index}",
                "cleaned_text": f"synthetic cleaned text {index}-{source_index}",
            }
            for source_index in range(source_count)
        ]
        tags = [f"synthetic-tag-{tag_index}" for tag_index in range(tag_lengths[index])]
        rows.append(
            {
                "query": f"synthetic query {index}",
                "tags": tags,
                "sources": sources,
                "sugg_idx": target_index,
            }
        )
    assert target_cursor == len(remaining_targets)
    return rows


@pytest.fixture
def synthetic_dataset(monkeypatch: pytest.MonkeyPatch) -> _FakeLoadDataset:
    fake = _FakeLoadDataset(_synthetic_rows())
    monkeypatch.setattr(geobench.datasets, "load_dataset", fake)
    return fake


def test_load_test_split_returns_1000_items(synthetic_dataset: _FakeLoadDataset) -> None:
    """Given split="test", load_geobench returns 1000 BenchItem objects."""
    items = load_geobench()

    assert len(items) == ITEM_COUNT
    assert all(isinstance(item, BenchItem) for item in items)
    assert all(item.dataset_revision == DEFAULT_REVISION for item in items)
    assert synthetic_dataset.calls == [
        {
            "path": DATASET_ID,
            "name": "test",
            "revision": DEFAULT_REVISION,
            "split": "test",
        }
    ]


def test_source_counts_are_between_3_and_5(synthetic_dataset: _FakeLoadDataset) -> None:
    """Every item has 3-5 sources (real distribution: 997/2/1 for 5/4/3)."""
    items = load_geobench()
    counts = Counter(len(item.sources) for item in items)

    assert counts == {5: 997, 4: 2, 3: 1}
    assert set(counts) <= {3, 4, 5}


def test_target_index_is_within_sources(synthetic_dataset: _FakeLoadDataset) -> None:
    """All target_index values satisfy 0 <= target_index < len(sources)."""
    items = load_geobench()

    assert all(0 <= item.target_index < len(item.sources) for item in items)
    special = {
        item.item_id: (len(item.sources), item.target_index)
        for item in items
        if len(item.sources) < 5
    }
    assert special == {"test:984": (4, 3), "test:988": (3, 2), "test:989": (4, 3)}


def test_limit_and_seed_are_reproducible(synthetic_dataset: _FakeLoadDataset) -> None:
    """limit=3, seed=42 returns the same 3 items in the same order twice."""
    first = load_geobench(limit=3, seed=42)
    second = load_geobench(limit=3, seed=42)

    assert len(first) == 3
    assert [item.item_id for item in first] == [item.item_id for item in second]
    assert first == second


def test_different_seed_selects_different_items(synthetic_dataset: _FakeLoadDataset) -> None:
    """seed=43 selects different items than seed=42."""
    seed42 = load_geobench(limit=3, seed=42)
    seed43 = load_geobench(limit=3, seed=43)

    assert len(seed43) == 3
    assert [item.item_id for item in seed43] != [item.item_id for item in seed42]
    assert {item.item_id for item in seed43} != {item.item_id for item in seed42}


@pytest.mark.parametrize("split", ["val", "train"])
def test_split_without_sources_raises_value_error(
    synthetic_dataset: _FakeLoadDataset, split: str
) -> None:
    """Splits without a sources column fail with ValueError before loading."""
    with pytest.raises(ValueError, match="sources") as excinfo:
        load_geobench(split=split)

    assert split in str(excinfo.value)
    assert synthetic_dataset.calls == []


def test_network_failure_raises_dataset_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Hub/network failure becomes an explicit DatasetUnavailableError."""
    failure = ConnectionError("Couldn't reach GEO-Optim/geo-bench on the Hub")
    fake = _FakeLoadDataset(error=failure)
    monkeypatch.setattr(geobench.datasets, "load_dataset", fake)

    with pytest.raises(DatasetUnavailableError, match=re.escape(DATASET_ID)) as excinfo:
        load_geobench()

    assert excinfo.value.__cause__ is failure
    assert DEFAULT_REVISION in str(excinfo.value)
    assert "local Hugging Face cache" in str(excinfo.value)


def test_offline_load_uses_local_hf_cache_if_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the network unavailable, a populated local HF cache is used."""
    monkeypatch.setattr(geobench.datasets.config, "HF_HUB_OFFLINE", True)
    try:
        items = load_geobench()
    except DatasetUnavailableError as exc:
        if isinstance(exc.__cause__, AssertionError):
            raise
        pytest.skip("GEO-Bench is not present in the local Hugging Face cache")

    assert len(items) == ITEM_COUNT
    assert Counter(len(item.sources) for item in items) == {5: 997, 4: 2, 3: 1}
    assert all(0 <= item.target_index < len(item.sources) for item in items)
    assert all(item.dataset_revision == DEFAULT_REVISION for item in items)


def test_item_ids_are_unique_and_row_numbered(synthetic_dataset: _FakeLoadDataset) -> None:
    """item_id is unique and formatted as "test:<row number>"."""
    items = load_geobench()
    item_ids = [item.item_id for item in items]

    assert len(item_ids) == len(set(item_ids)) == ITEM_COUNT
    assert item_ids == [f"test:{index}" for index in range(ITEM_COUNT)]
    assert all(re.fullmatch(r"test:\d+", item_id) for item_id in item_ids)

    subset = load_geobench(limit=3, seed=42)
    assert all(item.item_id in set(item_ids) for item in subset)


def test_models_are_frozen_dataclasses(synthetic_dataset: _FakeLoadDataset) -> None:
    """BenchItem and Source are frozen dataclasses."""
    item = load_geobench(limit=1)[0]

    assert isinstance(item.sources[0], Source)
    with pytest.raises(FrozenInstanceError):
        item.target_index = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        item.sources[0].url = "https://example.invalid/other"  # type: ignore[misc]
