"""Citation aggregation shared by the live runners (issues #3, #36).

One rule for "was the target cited": a citation whose normalized URL equals
the target page URL counts as the target page (``target_cited``), and a
citation whose host equals the target host counts as the same site
(``site_cited``). URL normalization is :func:`qigeo.urls.normalize_url`, so
tracking query parameters and fragments never change the comparison.

``benchmarks.live.runner`` (the CBX baseline) and
``benchmarks.live.page_report`` (any page URL) both build their per-query
records here, so the two tools report the same numbers for the same answer
and the same citation-share definition.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from benchmarks.metrics.cost import PricingTable, execution_cost, web_search_call_cost
from qigeo.llm.web_search import WebCitation, WebSearchAnswer


def host_of(normalized_url: str) -> str | None:
    """Return the lowercased hostname of *normalized_url*, or ``None``."""
    hostname = urlsplit(normalized_url).hostname
    return hostname.lower() if hostname else None


def serialize_citation(citation: WebCitation) -> dict[str, Any]:
    """Return one citation as the JSON-compatible record shape."""
    return {
        "url": citation.url,
        "normalized_url": citation.normalized_url,
        "title": citation.title,
        "start_index": citation.start_index,
        "end_index": citation.end_index,
    }


def union_length(intervals: Sequence[tuple[int, int]]) -> int:
    """Return the number of characters covered by the union of *intervals*."""
    ordered = sorted(intervals)
    if not ordered:
        return 0
    total = 0
    current_start, current_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= current_end:
            current_end = max(current_end, end)
        else:
            total += current_end - current_start
            current_start, current_end = start, end
    total += current_end - current_start
    return total


def cited_share(
    answer_text: str,
    target_citations: Sequence[WebCitation],
) -> tuple[int, int, float | None]:
    """Return ``(covered_chars, excluded_citations, share)`` for target citations."""
    excluded = sum(
        1
        for citation in target_citations
        if citation.start_index is None or citation.end_index is None
    )
    if not answer_text:
        return 0, excluded, None
    intervals: list[tuple[int, int]] = []
    for citation in target_citations:
        if citation.start_index is None or citation.end_index is None:
            continue
        start = max(0, citation.start_index)
        end = min(len(answer_text), citation.end_index)
        if end > start:
            intervals.append((start, end))
    covered = union_length(intervals)
    return covered, excluded, covered / len(answer_text)


def build_citation_record(
    *,
    query: str,
    source: str,
    repetition: int,
    answer: WebSearchAnswer,
    model: str,
    target_url: str,
    target_host: str | None,
    pricing: PricingTable,
    wall_time_sec: float,
) -> dict[str, Any]:
    """Build the per-query citation record of one web search answer.

    ``target_url`` is the normalized target page URL and ``target_host`` its
    lowercased hostname. The record shape is documented in
    :mod:`benchmarks.live.runner`: the answer text itself is never stored, only
    its length and SHA-256, together with every citation and the target / site
    citation flags, citation share, usage and cost.
    """
    answer_text = answer.answer_text
    target_indices = [
        index
        for index, citation in enumerate(answer.citations)
        if citation.normalized_url == target_url
    ]
    target_citations = [answer.citations[index] for index in target_indices]
    first_char_index = min(
        (c.start_index for c in target_citations if c.start_index is not None),
        default=None,
    )
    covered_chars, excluded, share = cited_share(answer_text, target_citations)
    reported_model = answer.model or model
    usage = answer.usage
    token_cost = execution_cost(usage, reported_model, pricing)
    web_search_calls = answer.web_search_calls
    web_search_calls_source = answer.web_search_calls_source
    if web_search_calls is None and answer.search_queries:
        web_search_calls = len(answer.search_queries)
        web_search_calls_source = "search_queries_proxy"
    web_search_cost = web_search_call_cost(web_search_calls, reported_model, pricing)
    total_cost = (
        None if token_cost is None or web_search_cost is None else token_cost + web_search_cost
    )
    return {
        "query": query,
        "source": source,
        "repetition": repetition,
        "answer_chars": len(answer_text),
        "answer_sha256": hashlib.sha256(answer_text.encode("utf-8")).hexdigest(),
        "citations": [serialize_citation(citation) for citation in answer.citations],
        "target_cited": bool(target_indices),
        "site_cited": any(
            host_of(citation.normalized_url) == target_host for citation in answer.citations
        ),
        "first_citation_position": target_indices[0] if target_indices else None,
        "first_citation_char_index": first_char_index,
        "cited_share": share,
        "cited_chars": covered_chars,
        "cited_share_excluded_citations": excluded,
        "search_queries": list(answer.search_queries),
        "web_search_calls": web_search_calls,
        "web_search_calls_source": web_search_calls_source,
        "usage": {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
        },
        "web_search_cost_usd": web_search_cost,
        "cost_usd": total_cost,
        "wall_time_sec": wall_time_sec,
        "model": model,
        "reported_model": reported_model,
    }


def usage_by_model(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, tuple[int, int, int]]:
    """Sum the recorded ``usage`` of *records* per reported model."""
    usage: dict[str, list[int]] = {}
    for record in records:
        totals = usage.setdefault(record["reported_model"], [0, 0, 0])
        record_usage = record["usage"]
        totals[0] += record_usage["prompt_tokens"]
        totals[1] += record_usage["completion_tokens"]
        totals[2] += record_usage["total_tokens"]
    return {model: (values[0], values[1], values[2]) for model, values in usage.items()}


def web_search_summary(
    records: Sequence[Mapping[str, Any]],
) -> tuple[int | None, str | None]:
    """Return ``(total_calls, calls_source)`` across *records*.

    A record with an unknown call count makes the total ``None``.
    """
    if not records:
        return 0, None
    total = 0
    unknown = False
    sources: set[str] = set()
    for record in records:
        calls = record.get("web_search_calls")
        source = record.get("web_search_calls_source")
        if calls is None:
            unknown = True
            sources.add(source or "unknown")
        else:
            total += int(calls)
            if source:
                sources.add(str(source))
    calls_total: int | None = None if unknown else total
    if not sources:
        source_summary = None
    elif len(sources) == 1:
        source_summary = next(iter(sources))
    else:
        source_summary = "mixed"
    return calls_total, source_summary


def group_by_query(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, list[Mapping[str, Any]]]:
    """Group *records* by ``query`` in first-seen order."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for record in records:
        groups.setdefault(record["query"], []).append(record)
    return groups


def domain_distribution(
    records: Sequence[Mapping[str, Any]],
    *,
    top_n: int = 10,
) -> list[tuple[str, int]]:
    """Return the most cited domains across *records* as ``(host, count)``."""
    counts: Counter[str] = Counter()
    for record in records:
        for citation in record["citations"]:
            host = host_of(citation["normalized_url"]) or "(unknown)"
            counts[host] += 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:top_n]


__all__ = [
    "build_citation_record",
    "cited_share",
    "domain_distribution",
    "group_by_query",
    "host_of",
    "serialize_citation",
    "union_length",
    "usage_by_model",
    "web_search_summary",
]
