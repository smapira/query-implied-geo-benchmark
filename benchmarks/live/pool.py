"""Fixed candidate pool for the live CBX GEO comparison (issue #4).

For each evaluation query the live web search answer cites external URLs.
:func:`select_external_citations` drops the target page and target site, removes
URLs that duplicate after :func:`qigeo.urls.normalize_url`, and keeps the first
``max_competitors`` distinct external URLs. :func:`build_query_pool` fetches and
extracts those pages with :mod:`benchmarks.live.article`, excludes failures
explicitly (URL and reason), truncates long bodies to ``max_chars`` (the
original and stored lengths are kept), and puts the target CBX article at
``target_index = 0`` followed by the competitors.

Queries whose competitors are all unavailable yield a :class:`QueryPool` with
``item = None`` and a ``skip_reason``; a pool containing only the target page
would make the comparison meaningless, so the caller skips those queries.

The retrieved page text stays in memory (or under ``experiments/`` when the
caller saves derived artifacts); it is never written to the repository.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from benchmarks.datasets.geobench import BenchItem, Source
from benchmarks.live.article import (
    Article,
    ArticleExtractionError,
    ArticleFetchError,
    fetch_article,
)
from qigeo.llm.web_search import WebCitation
from qigeo.optimizers import Document, make_document
from qigeo.urls import normalize_url

DATASET_REVISION = "live-cbx-pool-v1"
TARGET_ITEM_ID = "live-cbx:target"
DEFAULT_MAX_COMPETITORS = 4
DEFAULT_MAX_CHARS = 6000
DEFAULT_FETCH_TIMEOUT_SEC = 30.0

PageFetcher = Callable[[str], Article]

# Reasons recorded in ``query_pool.exclusions``. Fetch and extraction failures
# append the exception message after the prefix.
REASON_INVALID_URL = "invalid_url"
REASON_TARGET_URL = "target_url"
REASON_TARGET_SITE = "target_site"
REASON_DUPLICATE = "duplicate"
REASON_MAX_COMPETITORS = "max_competitors"
REASON_FETCH_FAILED = "fetch_failed"
REASON_EXTRACTION_FAILED = "extraction_failed"

# Reasons recorded in ``query_pool.skip_reason``.
SKIP_NO_EXTERNAL_CITATIONS = "no_external_citations"
SKIP_NO_COMPETITORS_AFTER_FETCH = "no_competitors_after_fetch"


@dataclass(frozen=True)
class PoolLimits:
    """Pool construction limits shared by all queries of a run.

    Attributes:
        max_competitors: Maximum number of external pages fetched per query.
        max_chars: Maximum characters of body text kept per source.
        fetch_timeout_sec: HTTP timeout for page fetches in seconds.
    """

    max_competitors: int = DEFAULT_MAX_COMPETITORS
    max_chars: int = DEFAULT_MAX_CHARS
    fetch_timeout_sec: float = DEFAULT_FETCH_TIMEOUT_SEC

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_competitors, bool)
            or not isinstance(self.max_competitors, int)
            or self.max_competitors < 1
        ):
            raise ValueError(
                f"max_competitors must be an integer >= 1, got {self.max_competitors!r}"
            )
        if (
            isinstance(self.max_chars, bool)
            or not isinstance(self.max_chars, int)
            or (self.max_chars < 1)
        ):
            raise ValueError(f"max_chars must be an integer >= 1, got {self.max_chars!r}")
        if (
            isinstance(self.fetch_timeout_sec, bool)
            or not isinstance(self.fetch_timeout_sec, (int, float))
            or not math.isfinite(float(self.fetch_timeout_sec))
            or float(self.fetch_timeout_sec) <= 0.0
        ):
            raise ValueError(
                f"fetch_timeout_sec must be a finite number > 0, got {self.fetch_timeout_sec!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_competitors": self.max_competitors,
            "max_chars": self.max_chars,
            "fetch_timeout_sec": float(self.fetch_timeout_sec),
        }


@dataclass(frozen=True)
class PoolExclusion:
    """One cited URL that did not become a pool source, with the reason."""

    url: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"url": self.url, "reason": self.reason}


@dataclass(frozen=True)
class PoolSource:
    """One pool source (target or competitor) with its fetch metadata.

    ``source.cleaned_text`` is the stored (possibly truncated) body text used
    for prompts; ``source.raw_text`` keeps the full extracted body text in
    memory. ``sha256`` is the digest of the stored text.
    """

    index: int
    url: str
    title: str
    original_chars: int
    stored_chars: int
    truncated: bool
    sha256: str
    source: Source

    def metadata(self) -> dict[str, Any]:
        """Return the serializable metadata without the body text."""
        return {
            "index": self.index,
            "url": self.url,
            "title": self.title,
            "original_chars": self.original_chars,
            "stored_chars": self.stored_chars,
            "truncated": self.truncated,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class CitationSelection:
    """External citation URLs selected for one query before fetching."""

    urls: tuple[str, ...]
    exclusions: tuple[PoolExclusion, ...]
    citation_count: int
    external_url_count: int


@dataclass(frozen=True)
class QueryPool:
    """Candidate pool built for one evaluation query.

    ``item`` is ``None`` when the query could not form a pool (no external
    citations or all candidates failed); ``skip_reason`` then explains why.
    ``target`` is always the fetched target article at index 0.
    """

    query: str
    query_source: str
    item: BenchItem | None
    target: PoolSource
    competitors: tuple[PoolSource, ...]
    exclusions: tuple[PoolExclusion, ...]
    citation_count: int
    external_url_count: int
    skip_reason: str | None


def select_external_citations(
    citations: Sequence[WebCitation],
    *,
    target_url: str,
    target_site_host: str,
    max_competitors: int,
) -> CitationSelection:
    """Select distinct external citation URLs in answer order.

    URLs are normalized with :func:`qigeo.urls.normalize_url`. The target page,
    any URL on the target site host, duplicates after normalization, and URLs
    after the first ``max_competitors`` are recorded as exclusions with their
    reason. Non-http(s) URLs are recorded as ``invalid_url``.

    Args:
        citations: Citation annotations in answer order.
        target_url: Normalized target page URL.
        target_site_host: Hostname of the target site (lowercase).
        max_competitors: Maximum number of URLs to select.

    Raises:
        ValueError: If ``max_competitors`` is smaller than 1.
    """
    if max_competitors < 1:
        raise ValueError(f"max_competitors must be >= 1, got {max_competitors}")
    target_host = target_site_host.lower()
    selected: list[str] = []
    exclusions: list[PoolExclusion] = []
    seen: set[str] = set()
    external_count = 0
    for citation in citations:
        try:
            normalized = normalize_url(citation.url)
        except ValueError:
            exclusions.append(PoolExclusion(url=citation.url, reason=REASON_INVALID_URL))
            continue
        host = (urlsplit(normalized).hostname or "").lower()
        if normalized == target_url:
            exclusions.append(PoolExclusion(url=normalized, reason=REASON_TARGET_URL))
            continue
        if host == target_host:
            exclusions.append(PoolExclusion(url=normalized, reason=REASON_TARGET_SITE))
            continue
        if normalized in seen:
            exclusions.append(PoolExclusion(url=normalized, reason=REASON_DUPLICATE))
            continue
        seen.add(normalized)
        external_count += 1
        if len(selected) >= max_competitors:
            exclusions.append(PoolExclusion(url=normalized, reason=REASON_MAX_COMPETITORS))
            continue
        selected.append(normalized)
    return CitationSelection(
        urls=tuple(selected),
        exclusions=tuple(exclusions),
        citation_count=len(citations),
        external_url_count=external_count,
    )


def build_pool_source(
    *,
    index: int,
    url: str,
    title: str,
    body_text: str,
    limits: PoolLimits,
) -> PoolSource:
    """Build one :class:`PoolSource`, truncating the body to ``limits.max_chars``."""
    stored = body_text[: limits.max_chars]
    truncated = len(stored) < len(body_text)
    source = Source(url=url, raw_text=body_text, cleaned_text=stored)
    return PoolSource(
        index=index,
        url=url,
        title=title,
        original_chars=len(body_text),
        stored_chars=len(stored),
        truncated=truncated,
        sha256=hashlib.sha256(stored.encode("utf-8")).hexdigest(),
        source=source,
    )


def build_target_source(article: Article, *, limits: PoolLimits) -> PoolSource:
    """Build the target source at index 0 from the fetched CBX article."""
    return build_pool_source(
        index=0,
        url=normalize_url(article.url),
        title=article.title,
        body_text=article.body_text,
        limits=limits,
    )


def build_query_pool(
    *,
    query: str,
    query_source: str,
    citations: Sequence[WebCitation],
    target_source: PoolSource,
    target_url: str,
    target_site_host: str,
    limits: PoolLimits,
    fetcher: PageFetcher | None = None,
) -> QueryPool:
    """Build the fixed candidate pool for one query.

    The target source is placed at index 0 and fetched competitors follow in
    citation order. Fetch failures (:class:`ArticleFetchError`) and extraction
    failures (:class:`ArticleExtractionError`) are recorded as exclusions and
    the remaining candidates keep contiguous indices.

    Args:
        query: Evaluation query text.
        query_source: ``gsc`` or ``article`` from the query set.
        citations: Citation annotations of the query's web search answer.
        target_source: Prebuilt target source (index 0).
        target_url: Normalized target page URL.
        target_site_host: Hostname of the target site (lowercase).
        limits: Pool limits (max competitors, truncation, timeout).
        fetcher: Page fetcher used instead of
            :func:`benchmarks.live.article.fetch_article` (tests inject a fake).

    Raises:
        ValueError: If *target_source* is not index 0 or *target_url* differs
            from its URL.
    """
    if target_source.index != 0:
        raise ValueError(f"target_source must have index 0, got {target_source.index}")
    if target_source.url != target_url:
        raise ValueError(
            f"target_source url {target_source.url!r} does not match target_url {target_url!r}"
        )
    selection = select_external_citations(
        citations,
        target_url=target_url,
        target_site_host=target_site_host,
        max_competitors=limits.max_competitors,
    )
    fetch = fetch_article if fetcher is None else fetcher
    exclusions = list(selection.exclusions)
    competitors: list[PoolSource] = []
    for url in selection.urls:
        try:
            article = fetch(url)
        except ArticleFetchError as exc:
            exclusions.append(PoolExclusion(url=url, reason=f"{REASON_FETCH_FAILED}: {exc}"))
            continue
        except ArticleExtractionError as exc:
            exclusions.append(PoolExclusion(url=url, reason=f"{REASON_EXTRACTION_FAILED}: {exc}"))
            continue
        competitors.append(
            build_pool_source(
                index=len(competitors) + 1,
                url=url,
                title=article.title,
                body_text=article.body_text,
                limits=limits,
            )
        )

    if not competitors:
        skip_reason = (
            SKIP_NO_EXTERNAL_CITATIONS
            if selection.external_url_count == 0
            else SKIP_NO_COMPETITORS_AFTER_FETCH
        )
        return QueryPool(
            query=query,
            query_source=query_source,
            item=None,
            target=target_source,
            competitors=(),
            exclusions=tuple(exclusions),
            citation_count=selection.citation_count,
            external_url_count=selection.external_url_count,
            skip_reason=skip_reason,
        )

    sources = (target_source.source,) + tuple(competitor.source for competitor in competitors)
    item = BenchItem(
        item_id=f"live-cbx:{query}",
        query=query,
        tags=("live", query_source),
        sources=sources,
        target_index=0,
        dataset_revision=DATASET_REVISION,
    )
    return QueryPool(
        query=query,
        query_source=query_source,
        item=item,
        target=target_source,
        competitors=tuple(competitors),
        exclusions=tuple(exclusions),
        citation_count=selection.citation_count,
        external_url_count=selection.external_url_count,
        skip_reason=None,
    )


def optimization_document(target: PoolSource) -> Document:
    """Return the query-free document used to optimize the target article once.

    The document is built with :func:`qigeo.optimizers.make_document` from a
    target-only item whose ``item_id`` is :data:`TARGET_ITEM_ID` and whose
    query is empty, so neither the evaluation queries nor their text reach the
    optimizer (``source_id`` is ``"live-cbx:target:source:0"``).
    """
    target_item = BenchItem(
        item_id=TARGET_ITEM_ID,
        query="",
        tags=("live", "target"),
        sources=(target.source,),
        target_index=0,
        dataset_revision=DATASET_REVISION,
    )
    return make_document(target_item, 0)


def replace_target_source(item: BenchItem, optimized_text: str) -> BenchItem:
    """Return *item* with only the target source's ``cleaned_text`` replaced."""
    target = item.sources[item.target_index]
    replacement = Source(url=target.url, raw_text=target.raw_text, cleaned_text=optimized_text)
    sources = (
        item.sources[: item.target_index] + (replacement,) + item.sources[item.target_index + 1 :]
    )
    return BenchItem(
        item_id=item.item_id,
        query=item.query,
        tags=item.tags,
        sources=sources,
        target_index=item.target_index,
        dataset_revision=item.dataset_revision,
    )


__all__ = [
    "DATASET_REVISION",
    "DEFAULT_FETCH_TIMEOUT_SEC",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_COMPETITORS",
    "REASON_DUPLICATE",
    "REASON_EXTRACTION_FAILED",
    "REASON_FETCH_FAILED",
    "REASON_INVALID_URL",
    "REASON_MAX_COMPETITORS",
    "REASON_TARGET_SITE",
    "REASON_TARGET_URL",
    "SKIP_NO_COMPETITORS_AFTER_FETCH",
    "SKIP_NO_EXTERNAL_CITATIONS",
    "TARGET_ITEM_ID",
    "CitationSelection",
    "PageFetcher",
    "PoolExclusion",
    "PoolLimits",
    "PoolSource",
    "QueryPool",
    "build_pool_source",
    "build_query_pool",
    "build_target_source",
    "optimization_document",
    "replace_target_source",
    "select_external_citations",
]
