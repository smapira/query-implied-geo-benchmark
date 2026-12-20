"""GEO-Bench dataset loader (T4-1).

Loads the ``test`` split of ``GEO-Optim/geo-bench`` at a pinned revision using
``datasets`` and maps each row to a frozen :class:`BenchItem`.

Only the ``test`` split contains the fixed ``sources`` pool. The upstream
``train`` and ``val`` splits have ``query``, ``dset`` and ``sugg_idx`` but no
``sources`` column, so requesting them raises :class:`ValueError`.

When the dataset cannot be fetched from the Hugging Face Hub and is missing
from the local Hugging Face cache, :class:`DatasetUnavailableError` is raised
instead of leaking a library-specific connection error.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import datasets

DATASET_ID = "GEO-Optim/geo-bench"
DATASET_CONFIG = "test"
DEFAULT_SPLIT = "test"
DEFAULT_REVISION = "d60a5051227ab4b7e8f63429a3d25a574a827f9f"

_SUPPORTED_SPLITS = frozenset({DEFAULT_SPLIT})


class DatasetUnavailableError(RuntimeError):
    """Raised when GEO-Bench is unavailable from the Hub and the local cache."""


@dataclass(frozen=True)
class Source:
    """One retrieved source document for a benchmark query."""

    url: str
    raw_text: str
    cleaned_text: str


@dataclass(frozen=True)
class BenchItem:
    """One GEO-Bench test query with its fixed source pool."""

    item_id: str
    query: str
    tags: tuple[str, ...]
    sources: tuple[Source, ...]
    target_index: int
    dataset_revision: str


def load_geobench(
    split: str = DEFAULT_SPLIT,
    revision: str = DEFAULT_REVISION,
    limit: int | None = None,
    seed: int | None = None,
) -> list[BenchItem]:
    """Load GEO-Bench rows as :class:`BenchItem` objects.

    Args:
        split: Dataset split to load. Only ``"test"`` is supported because the
            ``train`` and ``val`` splits do not contain ``sources``.
        revision: Hugging Face dataset revision (commit) to load.
        limit: Maximum number of items to return. ``None`` returns all rows.
        seed: Seed for deterministic subset order. When set, row indices are
            shuffled with ``random.Random(seed)`` before ``limit`` is applied,
            so the same seed and limit always produce the same items in the
            same order. Without a seed, items stay in dataset order.

    Returns:
        A list of :class:`BenchItem` objects. ``item_id`` is ``"<split>:<row>"``
        where ``<row>`` is the original zero-based row index in the split.

    Raises:
        ValueError: If ``split`` lacks ``sources`` or ``limit`` is negative.
        DatasetUnavailableError: If the dataset is neither reachable on the
            Hugging Face Hub nor present in the local Hugging Face cache.
    """
    if split not in _SUPPORTED_SPLITS:
        raise ValueError(
            f"split {split!r} has no 'sources' column; GEO-Bench only provides "
            f"'sources' in the {DEFAULT_SPLIT!r} split (train/val omit it)."
        )
    if limit is not None and limit < 0:
        raise ValueError("limit must be non-negative")

    rows = _load_rows(revision=revision)
    items = [
        _build_item(row, index=index, split=split, revision=revision)
        for index, row in enumerate(rows)
    ]

    order = list(range(len(items)))
    if seed is not None:
        random.Random(seed).shuffle(order)
    if limit is not None:
        order = order[:limit]
    return [items[index] for index in order]


def _load_rows(*, revision: str) -> Iterable[Mapping[str, Any]]:
    """Load raw test-split rows, mapping availability failures to our error."""
    try:
        dataset = datasets.load_dataset(
            DATASET_ID,
            DATASET_CONFIG,
            revision=revision,
            split=DEFAULT_SPLIT,
        )
    except Exception as exc:
        raise DatasetUnavailableError(
            f"Could not load GEO-Bench split {DEFAULT_SPLIT!r} from {DATASET_ID!r} "
            f"at revision {revision!r}. The dataset is not reachable on the Hugging "
            "Face Hub and is not available in the local Hugging Face cache."
        ) from exc
    return dataset


def _build_item(row: Mapping[str, Any], *, index: int, split: str, revision: str) -> BenchItem:
    item_id = f"{split}:{index}"
    sources = tuple(_build_source(source) for source in row["sources"])
    if not sources:
        raise ValueError(f"{item_id} has no sources")
    target_index = int(row["sugg_idx"])
    if not 0 <= target_index < len(sources):
        raise ValueError(
            f"{item_id} has target_index {target_index} outside the {len(sources)} sources"
        )
    return BenchItem(
        item_id=item_id,
        query=str(row["query"]),
        tags=tuple(str(tag) for tag in row["tags"]),
        sources=sources,
        target_index=target_index,
        dataset_revision=revision,
    )


def _build_source(raw: Mapping[str, Any]) -> Source:
    return Source(
        url=str(raw["url"]),
        raw_text=str(raw["raw_text"]),
        cleaned_text=str(raw["cleaned_text"]),
    )


__all__ = [
    "DATASET_CONFIG",
    "DATASET_ID",
    "DEFAULT_REVISION",
    "DEFAULT_SPLIT",
    "BenchItem",
    "DatasetUnavailableError",
    "Source",
    "load_geobench",
]
