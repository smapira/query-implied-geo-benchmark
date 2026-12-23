"""Evaluate any web page URL: estimated search intents, live citations, QI-GEO gaps.

The other live runners are bound to the CBX article and its fixed query set
(``configs/live-cbx*.yaml``). This tool takes an arbitrary URL and needs no
configuration file: every setting is a CLI argument, and the target site is
derived from the URL host.

What it does
------------

1. Fetch the page with :func:`benchmarks.live.article.fetch_article` and record
the page facts (title, ``h1``, body length, headings, FAQ questions, updated
date, ``fetched_at``, body SHA-256).
2. When ``--optimize`` is given, or ``--live`` is given without user queries,
run :class:`~qigeo.optimizers.QiGeoOptimizer` once on the page body. Stages
01-07 (``analyze``) are enough to derive the estimated search intents from
stage 05.5; with ``--optimize`` stages 01-08 (``optimize``) also produce the
edit proposals.
3. ``--live`` asks the generative search engine (``web_search``) the queries
and records, per query and repetition, whether the target URL and the target
site were cited (same rule as :mod:`benchmarks.live.citations`).

Query sources
-------------

QI-GEO infers search intents from the document without a query, so the
estimated intents from stage 05.5 (each intent's short search query string) are
the primary query source of ``--live``:

``qi_geo``
    The default: the top ``--max-queries`` stage 05.5 search queries. Older
diagnostics without the ``intents`` key fall back to the top stage 07 gap
concepts used verbatim.
``provided``
    ``--query`` / ``--queries`` given by the user (optional; for real search
    queries or GSC data). When present they replace the estimated intents.
``heading``
    ``--heading-baseline``: article ``h2``-``h6`` headings and JSON-LD FAQ
    questions, the pre-registered H1 baseline. Only used as an explicit
    comparison and always labelled 見出し由来（参考値） in the report.

Whether a QI-GEO estimated intent matches a real user query is unverified
(the H1 LLM judgment did not support it; the two-rater human judgment is issue
#24), so the live citation numbers are "for the estimated intent".

Stage 05.5 / stage 07 caps
--------------------------

``--max-intents`` (default 5) and ``--max-gaps`` (default 5) set the stage
05.5 search-intent cap and the stage 06-07 gap cap (the detection prompt and
the stage 07 ranking). They are passed to the optimizer through
:func:`benchmarks.qi_geo_config.parse_qi_geo_section` with only those two keys,
so every other QI-GEO key keeps its shared default. The defaults are unchanged
and keep the pre-registered H1/H2 evaluation (top 5 gaps) intact; other values
are recorded in the manifest (``max_intents`` / ``max_gaps``), in the dry-run
line and in the report, which labels them as reference only. Only the numbers
in the stage 05.5 / 06 prompts change (``Return at most N ...``): the prompt
structure, thresholds, guardrails and ``max_tokens_per_call`` do not. When
``--max-intents`` exceeds ``--max-queries``, ``--live`` asks at most
``--max-queries`` of the estimated intents and the manifest records the cap
under ``intent_truncation``.

Outputs
-------

``<experiments_dir>/<run_id>/`` (``experiments/`` is ``.gitignore``d):

- ``page_manifest.json``: URL (requested and normalized), flags, query plan,
  page facts, QI-GEO summary, usage, cost, error (written atomically, also on
  failure).
- ``page_results.jsonl``: one ``page`` record, optionally one ``qi_geo``
  record, then one ``citation`` record per query x repetition.
- ``page_report.md``: Japanese report in six sections: (1) page facts,
  (2) QI-GEO estimated search intents, (3) live citation table and domains,
  (4) the estimated gaps (what is missing), (5) the stage 08 edit proposals
  (proposals only, no judgment required), (6) cost and limits.
- ``qi_geo/<sanitized source_id>.json`` and, with ``--optimize``,
  ``optimized_document.txt``.

The evaluation queries are never passed to the optimizer (data-leak
prevention), the QI-GEO prompts/thresholds/guardrails are unchanged, and
protected sections are never adopted automatically. Page bodies, answers and
diagnostics stay under ``experiments/``.
"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Running as a script puts benchmarks/live first on sys.path. Replace it
    # with the repo root (and src/) so ``benchmarks.*`` and ``qigeo`` resolve.
    _SCRIPT_DIR = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if Path(entry).resolve() != _SCRIPT_DIR]
    _REPO_ROOT = _SCRIPT_DIR.parents[1]
    for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "src")):
        if _path not in sys.path:
            sys.path.insert(0, _path)

import argparse
import json
import math
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from benchmarks.live._common import (
    BudgetGuardLLMClient,
    ConfigError,
    JsonlWriter,
    TrackingLLMClient,
    UsageTracker,
    WebSearchClient,
    aggregate_usage,
    as_int,
    as_number,
    as_str,
    check_budget_after_call,
    cost_for_usage,
    create_web_search_client,
    format_cost,
    format_error,
    format_optional_float,
    format_rate,
    mean,
    new_run_id,
    resolve_repo_path,
    sha256_text,
    usage_delta,
    web_search_cost_for_tracker,
    write_json_atomic,
)
from benchmarks.live.article import Article, fetch_article
from benchmarks.live.citations import (
    build_citation_record,
    domain_distribution,
    group_by_query,
    host_of,
)
from benchmarks.live.qi_geo_h1 import (
    heading_candidates,
    selected_gap_candidates,
    summarize_edits,
)
from benchmarks.metrics.cost import PricingTable, load_pricing
from benchmarks.qi_geo_config import parse_qi_geo_section
from qigeo.llm import OpenAICompatibleClient
from qigeo.llm.base import LLMClient
from qigeo.llm.web_search import OpenAIWebSearchClient, WebSearchAnswer
from qigeo.manifest import collect_environment
from qigeo.optimizers import Document, get_optimizer, make_context
from qigeo.optimizers.qi_geo import diagnostics_path, write_diagnostics
from qigeo.optimizers.qi_geo.config import DEFAULT_MAX_GAPS, DEFAULT_MAX_INTENTS
from qigeo.urls import normalize_url

DEFAULT_MODEL = "gpt-5.4-mini"
DEFAULT_REPETITIONS = 1
DEFAULT_MAX_QUERIES = 10
# Stage 05.5 (search intents) and stage 06-07 (gaps: detection prompt and
# ranking) caps share the QI-GEO defaults (DEFAULT_MAX_INTENTS /
# DEFAULT_MAX_GAPS, both 5); they are imported from
# qigeo.optimizers.qi_geo.config so the CLI default cannot drift.
DEFAULT_BUDGET_USD = 0.5
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_PRICING_PATH = "configs/pricing.yaml"
DEFAULT_TIMEOUT_SEC = 180.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_TEMPERATURE = 0.0

MANIFEST_FILENAME = "page_manifest.json"
RESULTS_FILENAME = "page_results.jsonl"
REPORT_FILENAME = "page_report.md"
OPTIMIZED_TEXT_FILENAME = "optimized_document.txt"
TOP_DOMAINS = 10
EXCERPT_MAX_CHARS = 160

# Query sources recorded in page_results.jsonl and shown in the report.
SOURCE_QI_GEO = "qi_geo"
SOURCE_PROVIDED = "provided"
SOURCE_HEADING = "heading"
SOURCE_LABELS: dict[str, str] = {
    SOURCE_QI_GEO: "QI-GEO 推定検索意図",
    SOURCE_PROVIDED: "利用者指定",
    SOURCE_HEADING: "見出し由来（参考値）",
}

# QI-GEO execution modes recorded in the manifest.
QI_GEO_MODE_NONE = "none"
QI_GEO_MODE_ANALYZE = "analyze"
QI_GEO_MODE_OPTIMIZE = "optimize"

HEADING_SOURCE_NOTE = (
    "見出し由来（参考値）: 記事の見出し（h2〜h6）と JSON-LD の FAQ 質問から作ったクエリ。"
    "H1 の実測では、見出し・FAQ 由来の候補は記事の内容をほぼ含むためカバレッジが高く出やすい"
    "（QI-GEO 11.8% 対 見出しベースライン 100%、`docs/live-validation-protocol.md` §11.8）。"
    "実ユーザーの検索クエリでの値ではない。"
)
QI_GEO_QUERY_NOTE = (
    "QI-GEO 推定検索意図: クエリを与えずに文書から推定した検索意図（段階 05.5 が"
    "文書のブロック・エンティティ・関係・カバレッジ・拡張概念だけから推定した意図と"
    "その短い検索クエリ。評価クエリ・利用者クエリは使わない）。"
    "この推定が実際のユーザー検索語と一致するかは未検証（H1 の LLM 判定は不支持、"
    "人手判定は評価者 1 名で 7/17 = 41.2%・基準 50% 未満、protocol §11.11.7）。"
)
QI_GEO_LEGACY_QUERY_NOTE = (
    "QI-GEO 推定検索意図（旧形式の診断）: 段階 05〜07 の上位ギャップ概念を"
    "そのままクエリ文字列にしている。"
    "この推定が実際のユーザー検索語と一致するかは未検証（H1 の LLM 判定は不支持、"
    "人手判定は評価者 1 名で 7/17 = 41.2%・基準 50% 未満、protocol §11.11.7）。"
)

COST_NOTE = (
    "費用は configs/pricing.yaml のトークン単価と web_search ツール呼び出し単価"
    "（web_search_per_1000_calls_usd）による記録額。実請求額ではない（単価は要確認）。"
    "ページ取得の通信費と再試行は含まない。単価未登録・呼び出し回数不明のときは null になる。"
)

NON_DEFAULT_CAP_NOTE = (
    "事前登録の H1/H2 評価候補は上位 5 ギャップ（`max_gaps: 5`、"
    "`docs/live-validation-protocol.md` §9.5.1）のままで、この実行の値は"
    "事前登録の測定ではない（参考値）。段階 05.5・06 のプロンプトの構成は同じで、"
    "上限の数値（`Return at most N search intents.` / `Return at most N gaps.`）"
    "だけを差し替える。他の既定の閾値（`max_expansion_terms` 20 など）・"
    "ガードレール・`max_tokens_per_call`（1024）は変えていないので、"
    "上限を増やすと応答が `max_tokens_per_call` で切れることがある"
    "（診断の `call_records` を確認する）。"
)

YAML_SUFFIXES = frozenset({".yaml", ".yml"})
_QUERY_ENTRY_KEYS = frozenset({"query", "note", "source"})

PageFetcher = Callable[[str], Article]


@dataclass(frozen=True)
class PageQuery:
    """One query to ask the generative search engine, with its provenance."""

    query: str
    source: str
    note: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"query": self.query, "source": self.source, "note": self.note}


@dataclass(frozen=True)
class PageReportConfig:
    """Validated settings of one page report run (CLI arguments only)."""

    url: str
    queries_path: str | None = None
    queries: tuple[str, ...] = ()
    live: bool = False
    optimize: bool = False
    heading_baseline: bool = False
    force_search: bool = False
    model: str = DEFAULT_MODEL
    repetitions: int = DEFAULT_REPETITIONS
    max_queries: int = DEFAULT_MAX_QUERIES
    max_intents: int = DEFAULT_MAX_INTENTS
    max_gaps: int = DEFAULT_MAX_GAPS
    budget_usd: float = DEFAULT_BUDGET_USD
    experiments_dir: str = DEFAULT_EXPERIMENTS_DIR
    pricing_path: str = DEFAULT_PRICING_PATH
    timeout_sec: float = DEFAULT_TIMEOUT_SEC
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    temperature: float = DEFAULT_TEMPERATURE

    def __post_init__(self) -> None:
        as_str(self.url, "url")
        as_str(self.model, "model")
        as_str(self.experiments_dir, "experiments_dir")
        as_str(self.pricing_path, "pricing_path")
        as_int(self.repetitions, "repetitions", minimum=1)
        as_int(self.max_queries, "max_queries", minimum=1)
        as_int(self.max_intents, "max_intents", minimum=1)
        as_int(self.max_gaps, "max_gaps", minimum=1)
        as_int(self.max_attempts, "max_attempts", minimum=1)
        as_number(self.timeout_sec, "timeout_sec", minimum=0.0, exclusive_minimum=True)
        as_number(self.budget_usd, "budget_usd", minimum=0.0, exclusive_minimum=True)
        if not math.isfinite(float(self.temperature)) or float(self.temperature) < 0.0:
            raise ConfigError(f"temperature must be a finite number >= 0, got {self.temperature!r}")
        if self.queries_path is not None:
            as_str(self.queries_path, "queries_path")
        if (self.queries or self.queries_path is not None) and not self.live:
            raise ConfigError("--query/--queries require --live")
        if self.heading_baseline and not self.live:
            raise ConfigError("--heading-baseline requires --live")
        if self.force_search and not self.live:
            raise ConfigError("--force-search requires --live")

    @property
    def has_provided_queries(self) -> bool:
        """Whether the user supplied queries (``--query`` or ``--queries``)."""
        return bool(self.queries) or self.queries_path is not None

    @property
    def qi_geo_mode(self) -> str:
        """QI-GEO stages to run: ``none``, ``analyze`` (01-07) or ``optimize`` (01-08)."""
        if self.optimize:
            return QI_GEO_MODE_OPTIMIZE
        if self.live and not self.has_provided_queries:
            return QI_GEO_MODE_ANALYZE
        return QI_GEO_MODE_NONE

    def to_dict(self) -> dict[str, Any]:
        """Return the effective settings as JSON-compatible data."""
        return {
            "url": self.url,
            "queries_path": self.queries_path,
            "queries": list(self.queries),
            "live": self.live,
            "optimize": self.optimize,
            "heading_baseline": self.heading_baseline,
            "force_search": self.force_search,
            "qi_geo_mode": self.qi_geo_mode,
            "model": self.model,
            "repetitions": self.repetitions,
            "max_queries": self.max_queries,
            "max_intents": self.max_intents,
            "max_gaps": self.max_gaps,
            "budget_usd": float(self.budget_usd),
            "experiments_dir": self.experiments_dir,
            "pricing_path": self.pricing_path,
            "timeout_sec": float(self.timeout_sec),
            "max_attempts": self.max_attempts,
            "temperature": float(self.temperature),
        }


@dataclass(frozen=True)
class PageReportOutcome:
    """Paths and manifest of a completed page report run."""

    run_id: str
    run_dir: Path
    manifest_path: Path
    results_path: Path
    report_path: Path
    manifest: dict[str, Any]


# --- queries ---------------------------------------------------------------


def _normalize_query(value: str) -> str:
    return " ".join(value.split())


def dedupe_queries(queries: Sequence[PageQuery]) -> tuple[PageQuery, ...]:
    """Drop duplicate queries (case-insensitive), keeping the first occurrence."""
    seen: set[str] = set()
    kept: list[PageQuery] = []
    for entry in queries:
        key = entry.query.casefold()
        if key in seen:
            continue
        seen.add(key)
        kept.append(entry)
    return tuple(kept)


def load_page_queries(path: str | os.PathLike[str]) -> tuple[PageQuery, ...]:
    """Load user queries from a YAML or plain-text file.

    Accepted YAML shapes:

    - a mapping with ``queries:`` holding a list of strings or of mappings
      ``{query, note}``; ``source`` is accepted and ignored, and so are
      ``target_url`` / ``target_site`` at the top level, so the existing
      ``configs/live-cbx-queries.yaml`` files load unchanged;
    - a top-level list of strings or of ``{query, note}`` mappings.

    Any other file is read as plain text: one query per line, blank lines and
    lines starting with ``#`` skipped.

    Raises:
        ConfigError: If the file is unreadable, malformed, or yields no query.
    """
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"could not read queries file {path}: {exc}") from exc

    entries: list[PageQuery] | None = None
    parsed = True
    document: Any = None
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        parsed = False
    if parsed:
        entries = _entries_from_yaml(document, path=path)
    if entries is None:
        if file_path.suffix.lower() in YAML_SUFFIXES:
            raise ConfigError(
                f"{path}: expected a YAML mapping with 'queries' or a list of queries"
            )
        entries = _entries_from_text(text)
    if not entries:
        raise ConfigError(f"{path}: no queries found")
    return dedupe_queries(entries)


def _entries_from_yaml(document: Any, *, path: str | os.PathLike[str]) -> list[PageQuery] | None:
    """Parse a recognised YAML query document, or ``None`` when it is not one."""
    if isinstance(document, Mapping):
        raw = document.get("queries")
        if raw is None:
            return None
        if not isinstance(raw, list):
            raise ConfigError(f"{path}: 'queries' must be a list")
        items = raw
    elif isinstance(document, list):
        items = document
    else:
        return None
    return [_entry_from_item(item, path=path, index=index) for index, item in enumerate(items)]


def _entry_from_item(item: Any, *, path: str | os.PathLike[str], index: int) -> PageQuery:
    where = f"{path}: queries[{index}]"
    if isinstance(item, str):
        query = _normalize_query(item)
        if not query:
            raise ConfigError(f"{where}: must be a non-empty string")
        return PageQuery(query=query, source=SOURCE_PROVIDED)
    if isinstance(item, Mapping):
        unknown = sorted(str(key) for key in set(item) - _QUERY_ENTRY_KEYS)
        if unknown:
            raise ConfigError(f"{where}: unknown key(s): {', '.join(unknown)}")
        raw_query = item.get("query")
        if not isinstance(raw_query, str) or not _normalize_query(raw_query):
            raise ConfigError(f"{where}: 'query' must be a non-empty string")
        raw_note = item.get("note", "")
        if raw_note is None:
            raw_note = ""
        if not isinstance(raw_note, str):
            raise ConfigError(f"{where}: 'note' must be a string")
        return PageQuery(
            query=_normalize_query(raw_query),
            source=SOURCE_PROVIDED,
            note=_normalize_query(raw_note),
        )
    raise ConfigError(f"{where}: must be a string or a mapping with 'query'")


def _entries_from_text(text: str) -> list[PageQuery]:
    entries: list[PageQuery] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        query = _normalize_query(stripped)
        if query:
            entries.append(PageQuery(query=query, source=SOURCE_PROVIDED))
    return entries


def collect_provided_queries(config: PageReportConfig) -> tuple[PageQuery, ...]:
    """Return the queries given by ``--queries`` and ``--query``, de-duplicated."""
    entries: list[PageQuery] = []
    if config.queries_path is not None:
        entries.extend(load_page_queries(config.queries_path))
    for raw in config.queries:
        query = _normalize_query(raw)
        if not query:
            raise ConfigError("--query must be a non-empty string")
        entries.append(PageQuery(query=query, source=SOURCE_PROVIDED))
    return dedupe_queries(entries)


def _record_intents(qi_geo_record: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...] | None:
    """Return stage 05.5 intents, or ``None`` for older diagnostics without them."""
    if "intents" not in qi_geo_record:
        return None
    raw = qi_geo_record.get("intents")
    if not isinstance(raw, list):
        return ()
    return tuple(intent for intent in raw if isinstance(intent, Mapping))


def _estimated_query_strings(
    gaps: Sequence[Mapping[str, Any]],
    intents: Sequence[Mapping[str, Any]] | None,
) -> list[str]:
    """Return unique estimated query strings from intents or legacy gap concepts."""
    entries: list[str] = []
    if intents is not None:
        for intent in intents:
            query = _normalize_query(str(intent.get("query") or ""))
            if query:
                entries.append(query)
    else:
        for gap in gaps:
            concept = _normalize_query(str(gap.get("concept") or ""))
            if concept:
                entries.append(concept)
    seen: set[str] = set()
    unique: list[str] = []
    for entry in entries:
        key = entry.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique


def estimated_intent_queries(
    gaps: Sequence[Mapping[str, Any]],
    *,
    intents: Sequence[Mapping[str, Any]] | None = None,
    max_queries: int,
) -> tuple[PageQuery, ...]:
    """Turn the stage 05.5 search intents into query strings (``SOURCE_QI_GEO``).

    Each intent's ``query`` is used verbatim (whitespace-collapsed). When
    ``intents`` is ``None`` (older diagnostics without the ``intents`` key),
    the top stage 07 gap concepts are used verbatim as before.
    """
    queries: list[PageQuery] = []
    if intents is None:
        for gap in gaps:
            if len(queries) >= max_queries:
                break
            concept = _normalize_query(str(gap.get("concept") or ""))
            if not concept:
                continue
            queries.append(
                PageQuery(
                    query=concept,
                    source=SOURCE_QI_GEO,
                    note=f"gap rank {gap.get('rank')} / anchor {gap.get('anchor_id') or '-'}",
                )
            )
        return dedupe_queries(queries)
    for index, intent in enumerate(intents, start=1):
        if len(queries) >= max_queries:
            break
        query = _normalize_query(str(intent.get("query") or ""))
        if not query:
            continue
        queries.append(
            PageQuery(
                query=query,
                source=SOURCE_QI_GEO,
                note=f"intent rank {index} / anchor {intent.get('anchor_id') or '-'}",
            )
        )
    return dedupe_queries(queries)


def heading_baseline_queries(article: Article, *, max_queries: int) -> tuple[PageQuery, ...]:
    """Derive up to *max_queries* baseline queries from headings and FAQ.

    This is the pre-registered H1 heading baseline (``h2``-``h6`` headings plus
    JSON-LD FAQ questions, see :func:`benchmarks.live.qi_geo_h1.heading_candidates`).
    It is only used when ``--heading-baseline`` is given and is always labelled
    as a reference value in the report.
    """
    queries: list[PageQuery] = []
    for candidate in heading_candidates(article):
        if len(queries) >= max_queries:
            break
        queries.append(PageQuery(query=candidate.text, source=SOURCE_HEADING, note=candidate.kind))
    return dedupe_queries(queries)


def plan_live_queries(
    config: PageReportConfig,
    *,
    provided: Sequence[PageQuery],
    gaps: Sequence[Mapping[str, Any]],
    intents: Sequence[Mapping[str, Any]] | None = None,
    article: Article,
) -> tuple[PageQuery, ...]:
    """Return the queries ``--live`` measures, in order, without duplicates.

    The primary source is the user's queries when given, otherwise the QI-GEO
    estimated intents from stage 05.5 (falling back to selected gap concepts
    for older diagnostics). ``--heading-baseline`` appends the heading/FAQ
    baseline as a reference comparison.
    """
    entries: list[PageQuery] = []
    if provided:
        entries.extend(provided)
    else:
        entries.extend(
            estimated_intent_queries(gaps, intents=intents, max_queries=config.max_queries)
        )
    if config.heading_baseline:
        entries.extend(heading_baseline_queries(article, max_queries=config.max_queries))
    return dedupe_queries(entries)


def intent_truncation(
    config: PageReportConfig,
    *,
    intents_count: int | None,
    live_queries: Sequence[PageQuery],
) -> dict[str, Any] | None:
    """Return the ``--max-queries`` cap on the stage 05.5 intents, or ``None``.

    ``--max-intents`` larger than ``--max-queries`` means ``--live`` can ask at
    most ``--max-queries`` of the estimated intents. The cap is recorded only
    when it can bite and something was left over: ``--live`` is on, the queries
    come from the QI-GEO estimated intents (not ``--query`` / ``--queries``),
    the stage 05.5 diagnostics carry the ``intents`` list (``intents_count`` is
    not ``None``), and at least one intent did not become a query. Intent
    queries that are empty or duplicated are not converted either, so
    ``not_converted`` can exceed the number dropped by the cap itself.
    """
    if not config.live or config.has_provided_queries:
        return None
    if config.max_intents <= config.max_queries:
        return None
    if intents_count is None:
        return None
    qi_geo_queries = sum(1 for query in live_queries if query.source == SOURCE_QI_GEO)
    not_converted = max(0, intents_count - qi_geo_queries)
    if not_converted == 0:
        return None
    return {
        "max_intents": config.max_intents,
        "max_queries": config.max_queries,
        "intents_count": intents_count,
        "qi_geo_queries": qi_geo_queries,
        "not_converted": not_converted,
    }


# --- page, QI-GEO, LLM -----------------------------------------------------


def _default_fetcher() -> PageFetcher:
    def fetch(url: str) -> Article:
        return fetch_article(url)

    return fetch


def document_source_id(normalized_url: str) -> str:
    """Return the query-free QI-GEO ``source_id`` of the page."""
    return f"page:{normalized_url}"


def article_summary(article: Article, *, normalized_url: str) -> dict[str, Any]:
    """Return the page facts recorded in the manifest, JSONL and report."""
    return {
        "url": article.url,
        "normalized_url": normalized_url,
        "title": article.title,
        "h1": article.h1,
        "body_chars": len(article.body_text),
        "headings_count": len(article.headings),
        "faq_questions_count": len(article.faq_questions),
        "updated_at": article.updated_at.isoformat() if article.updated_at else None,
        "fetched_at": article.fetched_at.isoformat(),
        "sha256": article.sha256,
        "jsonld_types": list(article.jsonld_types),
    }


def _attempt_summary(attempt: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "rank": attempt.get("rank"),
        "anchor_id": attempt.get("anchor_id"),
        "concept": attempt.get("concept"),
        "status": attempt.get("status"),
        "reason": attempt.get("reason"),
        "detail": attempt.get("detail"),
        "review_required": bool(attempt.get("review_required")),
        "mode": attempt.get("mode"),
        "addition": attempt.get("addition") or "",
        "grounding": list(attempt.get("grounding") or []),
    }


def _create_llm_client(
    config: PageReportConfig,
    *,
    tracker: UsageTracker,
    pricing: PricingTable,
    override: LLMClient | None = None,
) -> LLMClient:
    """Create ``BudgetGuard(Tracking(provider))`` for the QI-GEO run."""
    client: LLMClient = (
        override
        if override is not None
        else OpenAICompatibleClient(
            timeout=config.timeout_sec,
            max_attempts=config.max_attempts,
        )
    )
    tracked = TrackingLLMClient(client, tracker)
    return BudgetGuardLLMClient(tracked, tracker, pricing, config.budget_usd)


def run_qi_geo(
    article: Article,
    *,
    config: PageReportConfig,
    normalized_url: str,
    run_dir: Path,
    client: LLMClient,
    tracker: UsageTracker,
    pricing: PricingTable,
) -> dict[str, Any]:
    """Run QI-GEO once on the page body and return the ``qi_geo`` JSONL record.

    The document is built from the page body only (no query), the optimizer
    configuration is the shared default with the page's ``max_intents`` /
    ``max_gaps`` (:func:`parse_qi_geo_section` receives only those two keys, so
    every other key keeps its shared default and diagnostics stay enabled), and
    diagnostics are written under ``<run_dir>/qi_geo/``. With ``--optimize``
    stages 01-08 run and the edited document is saved; otherwise stages 01-07
    (``analyze``) run and only the diagnostics are written.
    """
    section = parse_qi_geo_section({"max_intents": config.max_intents, "max_gaps": config.max_gaps})
    optimizer = get_optimizer(
        "qi_geo",
        llm=client,
        config=section.config,
        diagnostics_dir=run_dir,
    )
    document = Document(text=article.body_text, source_id=document_source_id(normalized_url))
    context = make_context(model=config.model, temperature=config.temperature)
    optimize = config.qi_geo_mode == QI_GEO_MODE_OPTIMIZE

    before = tracker.snapshot()
    started = time.perf_counter()
    final_text = document.text
    if optimize:
        final_text = optimizer.optimize(document, context).text
    else:
        diagnostics_object = optimizer.analyze(document, context)
        write_diagnostics(diagnostics_object, run_dir)
    wall_time_sec = time.perf_counter() - started
    delta = usage_delta(tracker.snapshot(), before)
    cost = cost_for_usage(delta, pricing, warn=False)

    diag_path = diagnostics_path(run_dir, document.source_id)
    diagnostics: dict[str, Any] = json.loads(diag_path.read_text(encoding="utf-8"))
    gaps = selected_gap_candidates(diagnostics)
    raw_intents = (diagnostics.get("intents") or {}).get("intents") or []
    intents = [intent for intent in raw_intents if isinstance(intent, Mapping)]
    edit_summary = summarize_edits(diagnostics)
    raw_attempts = (diagnostics.get("edits") or {}).get("attempts") or []
    attempts = [_attempt_summary(a) for a in raw_attempts if isinstance(a, Mapping)]

    optimized_text_path: Path | None = None
    if optimize:
        optimized_text_path = run_dir / OPTIMIZED_TEXT_FILENAME
        optimized_text_path.write_text(final_text, encoding="utf-8")

    record: dict[str, Any] = {
        "type": "qi_geo",
        "step": 2,
        "mode": config.qi_geo_mode,
        "max_intents": section.config.max_intents,
        "max_gaps": section.config.max_gaps,
        "source_id": document.source_id,
        "diagnostics_path": str(diag_path.relative_to(run_dir)),
        "optimized_text_path": (
            str(optimized_text_path.relative_to(run_dir)) if optimized_text_path else None
        ),
        "original_chars": len(document.text),
        "optimized_chars": len(final_text),
        "changed": final_text != document.text,
        "original_sha256": sha256_text(document.text),
        "optimized_sha256": sha256_text(final_text),
        "gaps": [gap.to_dict() for gap in gaps],
        "intents": [dict(intent) for intent in intents],
        "edits": edit_summary,
        "attempts": attempts,
        "extraction_fallback": diagnostics.get("extraction_fallback"),
        "llm_usage": diagnostics.get("llm_usage"),
        "usage": aggregate_usage(delta),
        "cost_usd": cost,
        "wall_time_sec": wall_time_sec,
        "model": config.model,
    }
    return record


# --- report ----------------------------------------------------------------


def _records_of(records: Sequence[Mapping[str, Any]], record_type: str) -> list[Mapping[str, Any]]:
    return [record for record in records if record.get("type") == record_type]


def _manifest_caps(manifest: Mapping[str, Any]) -> tuple[Any, Any, bool]:
    """Return ``(max_intents, max_gaps, are_defaults)`` recorded in *manifest*."""
    max_intents = manifest.get("max_intents", DEFAULT_MAX_INTENTS)
    max_gaps = manifest.get("max_gaps", DEFAULT_MAX_GAPS)
    defaults = max_intents == DEFAULT_MAX_INTENTS and max_gaps == DEFAULT_MAX_GAPS
    return max_intents, max_gaps, defaults


def non_default_cap_note(max_intents: Any, max_gaps: Any) -> str:
    """Return the report note shown when the caps differ from the defaults (5 / 5)."""
    return (
        f"**既定値以外の上限で実行**: `max_intents={max_intents}` / "
        f"`max_gaps={max_gaps}`（既定は {DEFAULT_MAX_INTENTS} / {DEFAULT_MAX_GAPS}）。"
        + NON_DEFAULT_CAP_NOTE
    )


def _cap_label(default_caps: bool, *, qi_geo_ran: bool) -> str:
    """Return the report label of the ``max_intents`` / ``max_gaps`` row."""
    if not qi_geo_ran:
        return "（QI-GEO 未実行のため未使用）"
    defaults = f"{DEFAULT_MAX_INTENTS} / {DEFAULT_MAX_GAPS}"
    if default_caps:
        return f"（既定 {defaults}）"
    return f"（既定 {defaults} 以外: 参考値）"


def _escape_cell(value: Any) -> str:
    return str(value).replace("|", "\\|")


def _excerpt(value: Any, *, limit: int = EXCERPT_MAX_CHARS) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _cell(value: Any, *, limit: int = EXCERPT_MAX_CHARS) -> str:
    text = _excerpt(value, limit=limit)
    return _escape_cell(text) if text else "-"


def _source_label(source: Any) -> str:
    return SOURCE_LABELS.get(str(source), str(source))


def _format_reason_counts(counts: Any) -> str:
    if not isinstance(counts, Mapping) or not counts:
        return "(なし)"
    return ", ".join(f"{reason}: {count}" for reason, count in sorted(counts.items()))


def _format_optional_calls(value: Any) -> str:
    if value is None:
        return "unknown"
    return str(value)


def build_report(manifest: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> str:
    """Render the Japanese report (``page_report.md``) from manifest and records."""
    page = manifest.get("page") or {}
    qi_geo_records = _records_of(records, "qi_geo")
    qi_geo_record = qi_geo_records[0] if qi_geo_records else None
    citation_records = _records_of(records, "citation")
    uses_estimated_intents = any(
        record.get("source") == SOURCE_QI_GEO for record in citation_records
    )
    usage = manifest.get("usage_total") or {}
    flags = manifest.get("flags") or {}
    errors = manifest.get("error")
    title = page.get("title") or manifest.get("url") or "(取得できず)"
    max_intents, max_gaps, default_caps = _manifest_caps(manifest)
    qi_geo_ran = manifest.get("qi_geo_mode") != QI_GEO_MODE_NONE

    lines = [
        f"# ページ評価レポート: {_excerpt(title, limit=120)}",
        "",
        "## 1. ページの基本情報",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| 対象 URL | {_escape_cell(manifest.get('url'))} |",
        f"| 正規化 URL | {_escape_cell(manifest.get('normalized_url'))} |",
        f"| 対象ホスト | {_escape_cell(manifest.get('target_host'))} |",
        f"| タイトル | {_cell(page.get('title'), limit=200)} |",
        f"| h1 | {_cell(page.get('h1'), limit=200)} |",
        f"| 本文文字数 | {page.get('body_chars', 'n/a')} |",
        f"| 見出し数 (h2〜h6) | {page.get('headings_count', 'n/a')} |",
        f"| FAQ 数 (JSON-LD) | {page.get('faq_questions_count', 'n/a')} |",
        f"| 更新日 | {page.get('updated_at') or '取得できず'} |",
        f"| 取得時刻 (UTC) | {page.get('fetched_at') or 'n/a'} |",
        f"| 本文 SHA-256 | `{page.get('sha256') or 'n/a'}` |",
        f"| JSON-LD @type | {_cell(', '.join(page.get('jsonld_types') or []))} |",
        f"| モデル | `{manifest.get('model')}` |",
        f"| 実行フラグ | live={str(bool(flags.get('live'))).lower()} / "
        f"optimize={str(bool(flags.get('optimize'))).lower()} / "
        f"heading_baseline={str(bool(flags.get('heading_baseline'))).lower()} / "
        f"force_search={str(bool(flags.get('force_search'))).lower()} |",
        f"| QI-GEO 実行 | {manifest.get('qi_geo_mode')} |",
        f"| 上限 (max_intents / max_gaps) | {max_intents} / {max_gaps}"
        f"{_cap_label(default_caps, qi_geo_ran=qi_geo_ran)} |",
        f"| run_id | `{manifest.get('run_id')}` |",
        f"| 開始 / 終了 (UTC) | {manifest.get('started_at')} / {manifest.get('finished_at')} |",
    ]
    if errors:
        lines.extend(["", f"> **中止**: {_escape_cell(errors)}"])
    if not default_caps and qi_geo_ran:
        lines.extend(["", f"> {non_default_cap_note(max_intents, max_gaps)}"])

    lines.extend(
        [
            "",
            "## 2. QI-GEO が推定した検索意図",
            "",
        ]
    )
    if qi_geo_record is None:
        lines.append(
            "未実施。`--optimize` を付けるか、`--live` でクエリを渡さずに実行すると、"
            "QI-GEO の段階 05.5 が文書だけから推定した検索意図（意図・検索クエリ・根拠）を出す。"
        )
    else:
        gaps = [gap for gap in qi_geo_record.get("gaps") or [] if isinstance(gap, Mapping)]
        record_intents = _record_intents(qi_geo_record)
        mode = qi_geo_record.get("mode")
        stage_text = (
            "段階 01〜08（追記案まで）"
            if mode == QI_GEO_MODE_OPTIMIZE
            else "段階 01〜07（検索意図と不足まで）"
        )
        lines.extend(
            [
                f"QI-GEO の{stage_text}を 1 回実行した結果（`mode={mode}`、"
                f"source_id `{qi_geo_record.get('source_id')}`、"
                f"診断 `{qi_geo_record.get('diagnostics_path')}`）。",
                "",
                "**この節は「どんな検索意図に応えるべきか」だけを示す**（推定検索意図）。"
                "足りない情報の中身は §4、追記案（`--optimize` のみ）は §5 にある。",
                "",
            ]
        )
        if record_intents is None:
            lines.extend(
                [
                    "| # | 推定検索意図 | アンカー | 信頼度 |",
                    "|---|---|---|---|",
                ]
            )
            if not gaps:
                lines.append("| - | (ギャップ検出なし) | - | - |")
            for index, gap in enumerate(gaps, start=1):
                lines.append(
                    f"| {gap.get('rank', index)} | {_cell(gap.get('concept'))} | "
                    f"`{gap.get('anchor_id') or '-'}` | "
                    f"{format_optional_float(gap.get('confidence'), 2)} |"
                )
            lines.extend(
                [
                    "",
                    f"> {QI_GEO_LEGACY_QUERY_NOTE}",
                    ">",
                    "> 旧形式の診断（段階 05.5 の `intents` 無し）なので、段階 05〜07 の"
                    "上位ギャップ概念をそのままクエリ文字列にしている。",
                    "引用率や順位の予測ではなく、「この文書が答えるべきと推定された意図」の一覧である。",
                ]
            )
        else:
            lines.extend(
                [
                    "| # | 推定検索意図 | 検索クエリ | 根拠 | アンカー | 信頼度 |",
                    "|---|---|---|---|---|---|",
                ]
            )
            if not record_intents:
                lines.append("| - | (検出なし) | - | - | - | - |")
                lines.extend(
                    [
                        "",
                        "> 段階 05.5 の検索意図が空（LLM の失敗・空応答など）。"
                        "`--live` の推定クエリも 0 本になる。"
                        "診断の `intents.call_records` を確認する。",
                    ]
                )
            for index, intent in enumerate(record_intents, start=1):
                lines.append(
                    f"| {index} | {_cell(intent.get('intent'))} | "
                    f"{_cell(intent.get('query'))} | {_cell(intent.get('rationale'))} | "
                    f"`{intent.get('anchor_id') or '-'}` | "
                    f"{format_optional_float(intent.get('confidence'), 2)} |"
                )
            lines.extend(
                [
                    "",
                    f"> {QI_GEO_QUERY_NOTE}",
                    ">",
                    "> 推定検索意図は段階 05.5 が文書のブロック・エンティティ・関係・"
                    "カバレッジ・拡張概念だけから推定したもの。検索クエリは文書の語を使った"
                    "短いクエリ文字列で、言い換えや補完はしていない。評価クエリ・利用者クエリは"
                    "使っていない。引用率や順位の予測ではなく、"
                    "「この文書が答えるべきと推定された意図」の一覧である。",
                ]
            )

    lines.extend(["", "## 3. 引用状況（生成AI検索、`--live` のみ）", ""])
    if not flags.get("live"):
        lines.append(
            "未実施。`--live` を付けると、生成AI検索（`web_search`）にクエリを投げて、"
            "この URL と同一サイトが回答で引用されたかを集計する。"
        )
    else:
        legacy_qi_geo = qi_geo_record is not None and _record_intents(qi_geo_record) is None
        lines.extend(_citation_section(manifest, citation_records, legacy_qi_geo=legacy_qi_geo))

    lines.extend(["", "## 4. 推定された不足（情報ギャップ）", ""])
    if qi_geo_record is None:
        lines.append(
            "未実施。QI-GEO が走るのは `--optimize` を付けたときと、`--live` でクエリを"
            "渡さないとき。QI-GEO は文書だけから「この文書が答えるべき検索意図」（§2）と、"
            "そのために足りない情報（この節）を推定する。"
        )
    else:
        lines.extend(_gaps_section(qi_geo_record))

    lines.extend(["", "## 5. 追記案（`--optimize` のみ）", ""])
    if not flags.get("optimize") or qi_geo_record is None:
        lines.append(
            "未実施。`--optimize` を付けると QI-GEO の段階 08 が §4 の不足に対する追記案を出す。"
            "追記案は提案であり、ここで承認・却下しなくても記事は変わらない"
            "（`optimized_document.txt` には自動採用分だけが入る）。"
        )
    else:
        lines.extend(_proposals_section(qi_geo_record))

    lines.extend(
        [
            "",
            "## 6. 費用と限界",
            "",
            "| 項目 | 値 |",
            "|---|---|",
            f"| 記録費用 (USD) | {format_cost(manifest.get('cost_usd'))} |",
            f"| うち web_search 費用 (USD) | {format_cost(manifest.get('web_search_cost_usd'))} |",
            f"| web_search 呼び出し | {_format_optional_calls(manifest.get('web_search_calls'))}"
            f"（source: {manifest.get('web_search_calls_source') or 'n/a'}） |",
            f"| usage (prompt / completion / total) | "
            f"{usage.get('prompt_tokens', 0)} / {usage.get('completion_tokens', 0)} / "
            f"{usage.get('total_tokens', 0)} |",
            f"| 予算上限 (USD) | {format_optional_float(manifest.get('budget_usd'), 2)} |",
            f"| 実行時間 (秒) | {float(manifest.get('wall_time_sec') or 0.0):.3f} |",
            "",
            f"> {COST_NOTE}",
            "",
            "### この評価で分かること",
            "",
            "- この URL（と同一サイト）が、指定クエリの生成AI検索回答で引用されたか、"
            "どのドメインが引用されたか（回答の引用注釈 `url_citation` に基づく）。",
            "- QI-GEO が文書だけから推定した検索意図（§2）、推定された不足（§4）、"
            "`--optimize` での追記案（§5、適用/破棄の理由、要人手レビュー）。",
            "",
            "### この評価で分からないこと",
            "",
            "- **単一 URL では検索順位や表示順位は測れない**。web_search の候補一覧や"
            "検索結果の順位は取得できない（引用の有無だけを見る）。",
            "- 引用の有無は回答生成モデル・時点・地域・索引更新で変わる。"
            "サンプルはクエリ数 × 反復数と少なく、差の有意性は評価できない。",
            "- QI-GEO が推定した検索意図が実際のユーザー検索語と一致するかは未検証。"
            "H1 の LLM 判定は不支持で、人手判定は評価者 1 名で 7/17 = 41.2%（基準 50% 未満、"
            "protocol §11.11.7）。段階 05.5（推定検索意図）は 2026-12-22 に追加した段階で、"
            "既存の H1/H2 の事前登録評価は従来どおり上位 5 ギャップで行っている（実 API での"
            "再測定は未実施）。"
            + (
                "このレポートの `--live` の引用状況は「推定意図に対するもの」である。"
                if uses_estimated_intents
                else ""
            ),
            "- 見出し由来（参考値）のクエリは、記事の見出し・FAQ をそのままクエリにした"
            "ベースラインであり、実ユーザーの検索クエリではない。",
            "- `--optimize` はクエリを最適化に渡さない（データリーク防止）。"
            "保護セクション（規制・法律・薬機法・指定薬物・安全性・医療・用量・用法・副作用）は"
            "自動採用せず、編集案は提案にすぎない。公開はサイト側のコンテンツゲートで判断する。",
            "- 回答本文は保存しない（文字数と SHA-256 のみ）。ページ本文と診断は "
            "`experiments/<run_id>/` にのみ保存し、コミットしない。",
            "",
        ]
    )
    return "\n".join(lines)


def _answer_searched(record: Mapping[str, Any]) -> bool:
    """Return True when the answer ran a web search (or its call count is unknown).

    ``web_search_calls == 0`` means the model answered without invoking the
    hosted search tool, so a citation check on that answer cannot say whether
    the page is cited; such answers are kept out of the citation rates.
    """
    calls = record.get("web_search_calls")
    return calls is None or int(calls) > 0


def _citation_section(
    manifest: Mapping[str, Any],
    citation_records: Sequence[Mapping[str, Any]],
    *,
    legacy_qi_geo: bool = False,
) -> list[str]:
    answer_count = len(citation_records)
    searched_records = [record for record in citation_records if _answer_searched(record)]
    searched_count = len(searched_records)
    target_count = sum(1 for record in searched_records if record["target_cited"])
    site_count = sum(1 for record in searched_records if record["site_cited"])
    shares = [
        record["cited_share"] for record in searched_records if record["cited_share"] is not None
    ]
    excluded_total = sum(record["cited_share_excluded_citations"] for record in citation_records)
    query_sources = Counter(str(record.get("source")) for record in citation_records)
    no_search = "—（web_search を実行した回答なし）"
    lines = [
        "| 項目 | 値 |",
        "|---|---|",
        f"| クエリ数 | {manifest.get('query_count', 0)} |",
        f"| 反復数 | {manifest.get('repetitions', 1)} |",
        f"| 回答数 | {answer_count} |",
        "| クエリの出所 | "
        + (
            ", ".join(
                f"{_source_label(source)} {count}"
                for source, count in sorted(query_sources.items())
            )
            or "(なし)"
        )
        + " |",
        f"| web_search を実行した回答 | {format_rate(searched_count, answer_count)} |",
        "| 対象 URL が引用された回答 | "
        + (format_rate(target_count, searched_count) if searched_count else no_search)
        + " |",
        "| 同一サイトが引用された回答 | "
        + (format_rate(site_count, searched_count) if searched_count else no_search)
        + " |",
        f"| 引用シェア平均 | {format_optional_float(mean(shares), 4)}"
        f"（算出対象 {len(shares)} 回答） |",
        "",
        "### クエリ別結果",
        "",
        "| # | クエリ | 出所 | web_search 呼び出し | 対象 URL 引用 | 同一サイト引用 "
        "| 引用シェア平均 | 引用数平均 | 最初の対象引用位置 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    grouped = group_by_query(citation_records)
    if not grouped:
        lines.append("| - | (記録なし) | - | - | - | - | - | - | - |")
    for index, (query, group) in enumerate(grouped.items(), start=1):
        searched_group = [record for record in group if _answer_searched(record)]
        searched_total = len(searched_group)
        query_target = sum(1 for record in searched_group if record["target_cited"])
        query_site = sum(1 for record in searched_group if record["site_cited"])
        query_shares = [
            record["cited_share"] for record in searched_group if record["cited_share"] is not None
        ]
        citation_mean = mean([len(record["citations"]) for record in group])
        calls = sum(int(record.get("web_search_calls") or 0) for record in group)
        positions = "/".join(
            "-"
            if record["first_citation_position"] is None
            else str(record["first_citation_position"])
            for record in searched_group
        )
        lines.append(
            f"| {index} | `{_escape_cell(query)}` | {_source_label(group[0].get('source'))} | "
            f"{calls} | "
            + (format_rate(query_target, searched_total) if searched_total else "—")
            + " | "
            + (format_rate(query_site, searched_total) if searched_total else "—")
            + " | "
            f"{format_optional_float(mean(query_shares), 4)} | "
            f"{format_optional_float(citation_mean, 2)} | {positions or '-'} |"
        )
    lines.extend(
        [
            "",
            f"### 引用されたドメイン（上位 {TOP_DOMAINS}）",
            "",
            "| ドメイン | 引用数 |",
            "|---|---|",
        ]
    )
    domains = domain_distribution(citation_records, top_n=TOP_DOMAINS)
    if domains:
        lines.extend(f"| {host} | {count} |" for host, count in domains)
    else:
        lines.append("| (引用なし) | 0 |")
    lines.extend(
        [
            "",
            "- 引用シェアは対象 URL の引用の `[start_index, end_index)` の和集合が回答文字数に"
            "占める割合。オフセットの無い対象引用は計算から除外した"
            f"（除外 {excluded_total} 件）。",
            "- 引用 URL は回答の注釈（`url_citation`）に基づく。"
            "web_search の候補一覧そのものは取得できない。",
        ]
    )
    if searched_count < answer_count:
        lines.append(
            f"- web_search を実行しなかった回答が {answer_count - searched_count} 件ある"
            "（`web_search_calls` が 0。モデルが検索ツールを呼ばずに答えた）。その回答は"
            "引用の有無を判定できないため、引用率の分母（web_search を実行した回答）から"
            "除いた。ツールを呼ぶかどうかはモデルが決める。"
        )
    if (manifest.get("flags") or {}).get("force_search"):
        lines.append(
            "- `--force-search` を指定した（`tool_choice` で web_search ツールを指定し、"
            "モデルの判断に任せず検索させる）。"
        )
    if any(source == SOURCE_QI_GEO for source in query_sources):
        note = QI_GEO_LEGACY_QUERY_NOTE if legacy_qi_geo else QI_GEO_QUERY_NOTE
        lines.append(f"- {note}")
    truncation = manifest.get("intent_truncation")
    if isinstance(truncation, Mapping):
        lines.append(
            f"- 推定検索意図 {truncation.get('intents_count')} 件のうち、"
            f"QI-GEO 推定検索意図からの `--live` のクエリは "
            f"{truncation.get('qi_geo_queries')} 件（`--max-intents "
            f"{truncation.get('max_intents')}` > `--max-queries "
            f"{truncation.get('max_queries')}`）。上限の頭打ち、または空・重複の"
            f"クエリにより、{truncation.get('not_converted')} 件の意図をクエリに"
            "変換しなかった（manifest の `intent_truncation`）。"
        )
    if any(source == SOURCE_HEADING for source in query_sources):
        lines.append(f"- {HEADING_SOURCE_NOTE}")
    return lines


def _gaps_section(qi_geo_record: Mapping[str, Any]) -> list[str]:
    """Render section 4: the estimated information gaps (what is missing)."""
    gaps = [gap for gap in qi_geo_record.get("gaps") or [] if isinstance(gap, Mapping)]
    lines = [
        "QI-GEO が §2 の検索意図に答えるために足りないと推定した情報（段階 06〜07 の"
        "上位ギャップ）。検索クエリや追記文は含まず、不足の中身と根拠だけを示す。",
        "",
        "| # | 不足（ギャップ概念） | 何が足りないと推定したか | 根拠 | アンカー |"
        " 信頼度 | 支持エンティティ |",
        "|---|---|---|---|---|---|---|",
    ]
    if not gaps:
        lines.append("| - | (ギャップ検出なし) | - | - | - | - | - |")
    for index, gap in enumerate(gaps, start=1):
        entities = ", ".join(str(value) for value in gap.get("support_entities") or [])
        lines.append(
            f"| {gap.get('rank', index)} | {_cell(gap.get('concept'))} | "
            f"{_cell(gap.get('explanation'))} | {_cell(gap.get('rationale'))} | "
            f"`{gap.get('anchor_id') or '-'}` | "
            f"{format_optional_float(gap.get('confidence'), 2)} | {_cell(entities)} |"
        )
    lines.append("")
    lines.append(
        "- 診断の実データ: `" + str(qi_geo_record.get("diagnostics_path")) + "`。"
        "不足の一覧は `gaps.gaps`、順位付けは `ranking.ranked_gaps`。"
    )
    return lines


def _proposals_section(qi_geo_record: Mapping[str, Any]) -> list[str]:
    """Render section 5: the stage 08 edit proposals (optional to act on)."""
    attempts = [a for a in qi_geo_record.get("attempts") or [] if isinstance(a, Mapping)]
    edits = qi_geo_record.get("edits") or {}
    lines = [
        "段階 08 が §4 の不足に対して作った追記案。**提案であり、ここで判定する義務はない**"
        "（自動採用された分だけが `optimized_document.txt` に反映される）。",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| 元 chars / 最適化後 chars | {qi_geo_record.get('original_chars')} / "
        f"{qi_geo_record.get('optimized_chars')} |",
        f"| 変更 | {'はい' if qi_geo_record.get('changed') else 'いいえ'} |",
        f"| 編集試行 / 採用 / 破棄 | {edits.get('attempt_count')} / "
        f"{edits.get('applied_count')} / {edits.get('discarded_count')} |",
        f"| 破棄理由 | {_format_reason_counts(edits.get('discard_reason_counts'))} |",
        f"| 要人手レビューの試行数 | {edits.get('review_required_attempt_count', 0)} |",
        f"| 最適化文書 | `{qi_geo_record.get('optimized_text_path')}` |",
        f"| 費用 (USD) | {format_cost(qi_geo_record.get('cost_usd'))} |",
        "",
        "| # | 対応する不足 | アンカー | 状態 | 理由 | 要人手レビュー | 追記案 |",
        "|---|---|---|---|---|---|---|",
    ]
    if not attempts:
        lines.append("| - | (編集試行なし) | - | - | - | - | - |")
    for index, attempt in enumerate(attempts, start=1):
        applied = attempt.get("status") == "applied"
        lines.append(
            f"| {attempt.get('rank', index)} | {_cell(attempt.get('concept'))} | "
            f"`{attempt.get('anchor_id') or '-'}` | {'適用' if applied else '破棄'} | "
            f"{_cell(attempt.get('reason'))} | "
            f"{'はい' if attempt.get('review_required') else 'いいえ'} | "
            f"{_cell(attempt.get('addition'))} |"
        )
    lines.extend(
        [
            "",
            "- 保護セクション（規制・法律・薬機法・指定薬物・安全性・医療・用量・用法・副作用）"
            "の追記案は自動採用しない（`review_required`）。判定する場合だけ "
            "`benchmarks/live/qi_geo_review.py` で確認する。",
            "- 数値・引用・URL・出典の創作、根拠（grounding）の無い追記、局所性の違反は"
            "ガードレールで破棄している（プロンプト・閾値・ガードレールは変更していない）。",
        ]
    )
    return lines


# --- runner ----------------------------------------------------------------


def _record_search_usage(
    tracker: UsageTracker,
    answer: WebSearchAnswer,
    *,
    model: str,
) -> None:
    """Record one web search answer in *tracker* (tokens and hosted calls)."""
    reported_model = answer.model or model
    calls = answer.web_search_calls
    source = answer.web_search_calls_source
    if calls is None and answer.search_queries:
        calls = len(answer.search_queries)
        source = "search_queries_proxy"
    tracker.record(reported_model, answer.usage)
    tracker.record_web_search(reported_model, calls, source)


def run_page_report(
    config: PageReportConfig,
    *,
    fetcher: PageFetcher | None = None,
    web_search_client: WebSearchClient | None = None,
    llm: LLMClient | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> PageReportOutcome:
    """Evaluate one page URL and write manifest, JSONL records and the report.

    Args:
        config: Validated :class:`PageReportConfig`.
        fetcher: Page fetcher used instead of
            :func:`benchmarks.live.article.fetch_article` (tests inject a fake).
        web_search_client: Client used instead of :class:`OpenAIWebSearchClient`.
        llm: LLM client used instead of :class:`OpenAICompatibleClient` for the
            QI-GEO run (tests inject a fake).
        repo_root: Repository root for Git / uv.lock environment collection.

    Raises:
        Exception: Any error is re-raised after ``page_manifest.json`` and
            ``page_report.md`` are written with the ``error`` field and the
            partial ``page_results.jsonl`` is preserved.
    """
    started_at = datetime.now(UTC)
    started_perf = time.perf_counter()
    resolved = config
    environment = collect_environment(repo_root=repo_root)
    try:
        target_url = normalize_url(resolved.url)
    except ValueError as exc:
        raise ConfigError(f"invalid url: {exc}") from exc
    target_host = host_of(target_url)
    if target_host is None:  # pragma: no cover - normalize_url guarantees a hostname
        raise ConfigError(f"invalid url: {resolved.url!r}")
    provided = collect_provided_queries(resolved)
    pricing = load_pricing(resolve_repo_path(resolved.pricing_path))
    page_fetcher = fetcher if fetcher is not None else _default_fetcher()

    run_id = new_run_id(started_at)
    run_dir = Path(resolved.experiments_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    results_path = run_dir / RESULTS_FILENAME
    manifest_path = run_dir / MANIFEST_FILENAME
    report_path = run_dir / REPORT_FILENAME

    records: list[dict[str, Any]] = []
    tracker = UsageTracker()
    page_summary: dict[str, Any] | None = None
    qi_geo_record: dict[str, Any] | None = None
    live_queries: tuple[PageQuery, ...] = ()

    def build_manifest(error: str | None) -> dict[str, Any]:
        usage_by_model_totals = tracker.snapshot()
        token_cost = cost_for_usage(usage_by_model_totals, pricing, warn=False)
        web_search_cost = web_search_cost_for_tracker(tracker, pricing, warn=False)
        total_cost = (
            None if token_cost is None or web_search_cost is None else token_cost + web_search_cost
        )
        qi_geo_summary: dict[str, Any] | None = None
        intents_count: int | None = None
        if qi_geo_record is not None:
            gaps = qi_geo_record["gaps"]
            record_intents = _record_intents(qi_geo_record)
            intents_count = None if record_intents is None else len(record_intents)
            qi_geo_summary = {
                "mode": qi_geo_record["mode"],
                "max_intents": qi_geo_record["max_intents"],
                "max_gaps": qi_geo_record["max_gaps"],
                "source_id": qi_geo_record["source_id"],
                "diagnostics_path": qi_geo_record["diagnostics_path"],
                "optimized_text_path": qi_geo_record["optimized_text_path"],
                "original_chars": qi_geo_record["original_chars"],
                "optimized_chars": qi_geo_record["optimized_chars"],
                "changed": qi_geo_record["changed"],
                "intents_count": len(record_intents or ()),
                "intents": (
                    [dict(intent) for intent in record_intents]
                    if record_intents is not None
                    else None
                ),
                "gaps_count": len(gaps),
                "estimated_intents": _estimated_query_strings(gaps, record_intents),
                "edits": qi_geo_record["edits"],
                "usage": qi_geo_record["usage"],
                "cost_usd": qi_geo_record["cost_usd"],
                "wall_time_sec": qi_geo_record["wall_time_sec"],
            }
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "git_sha": environment["git_sha"],
            "dirty": bool(environment["dirty"]),
            "python_version": str(environment["python_version"]),
            "uv_lock_sha256": environment["uv_lock_sha256"],
            "url": resolved.url.strip(),
            "normalized_url": target_url,
            "target_host": target_host,
            "model": resolved.model,
            "reported_models": sorted(usage_by_model_totals),
            "flags": {
                "live": resolved.live,
                "optimize": resolved.optimize,
                "heading_baseline": resolved.heading_baseline,
                "force_search": resolved.force_search,
            },
            "qi_geo_mode": resolved.qi_geo_mode,
            "queries_path": resolved.queries_path,
            "query_count": len(live_queries),
            "query_sources": dict(sorted(Counter(q.source for q in live_queries).items())),
            "queries": [query.to_dict() for query in live_queries],
            "repetitions": resolved.repetitions,
            "max_queries": resolved.max_queries,
            "max_intents": resolved.max_intents,
            "max_gaps": resolved.max_gaps,
            "intent_truncation": intent_truncation(
                resolved,
                intents_count=intents_count,
                live_queries=live_queries,
            ),
            "budget_usd": float(resolved.budget_usd),
            "config": resolved.to_dict(),
            "page": page_summary,
            "qi_geo": qi_geo_summary,
            "usage_total": aggregate_usage(usage_by_model_totals),
            "web_search_calls": tracker.web_search_calls(),
            "web_search_calls_source": tracker.web_search_calls_source(),
            "web_search_cost_usd": web_search_cost,
            "cost_usd": total_cost,
            "wall_time_sec": time.perf_counter() - started_perf,
            "cost_note": COST_NOTE,
        }
        if error is not None:
            manifest["error"] = error
        return manifest

    try:
        with results_path.open("w", encoding="utf-8") as handle:
            writer = JsonlWriter(handle)

            article = page_fetcher(target_url)
            page_summary = article_summary(article, normalized_url=target_url)
            page_record = {"type": "page", "step": 1, **page_summary}
            writer.write(page_record)
            records.append(page_record)

            if resolved.qi_geo_mode != QI_GEO_MODE_NONE:
                client = _create_llm_client(
                    resolved,
                    tracker=tracker,
                    pricing=pricing,
                    override=llm,
                )
                qi_geo_record = run_qi_geo(
                    article,
                    config=resolved,
                    normalized_url=target_url,
                    run_dir=run_dir,
                    client=client,
                    tracker=tracker,
                    pricing=pricing,
                )
                writer.write(qi_geo_record)
                records.append(qi_geo_record)
                check_budget_after_call(tracker, pricing, resolved.budget_usd)

            if resolved.live:
                gaps = qi_geo_record["gaps"] if qi_geo_record is not None else []
                live_intents = _record_intents(qi_geo_record) if qi_geo_record is not None else None
                live_queries = plan_live_queries(
                    resolved,
                    provided=provided,
                    gaps=gaps,
                    intents=live_intents,
                    article=article,
                )
                search_client: WebSearchClient = (
                    web_search_client
                    if web_search_client is not None
                    else create_web_search_client(
                        timeout_sec=resolved.timeout_sec,
                        max_attempts=resolved.max_attempts,
                        client_class=OpenAIWebSearchClient,
                        force_search=resolved.force_search,
                    )
                )
                for query in live_queries:
                    for repetition in range(1, resolved.repetitions + 1):
                        call_started = time.perf_counter()
                        answer = search_client.answer(query.query, model=resolved.model)
                        wall_time_sec = time.perf_counter() - call_started
                        _record_search_usage(tracker, answer, model=resolved.model)
                        record = build_citation_record(
                            query=query.query,
                            source=query.source,
                            repetition=repetition,
                            answer=answer,
                            model=resolved.model,
                            target_url=target_url,
                            target_host=target_host,
                            pricing=pricing,
                            wall_time_sec=wall_time_sec,
                        )
                        record["type"] = "citation"
                        record["step"] = 3
                        record["note"] = query.note
                        writer.write(record)
                        records.append(record)
                        check_budget_after_call(tracker, pricing, resolved.budget_usd)

        manifest = build_manifest(error=None)
        report_path.write_text(build_report(manifest, records), encoding="utf-8")
    except BaseException as exc:
        error_manifest = build_manifest(error=format_error(exc))
        write_json_atomic(manifest_path, error_manifest)
        report_path.write_text(build_report(error_manifest, records), encoding="utf-8")
        raise

    write_json_atomic(manifest_path, manifest)
    return PageReportOutcome(
        run_id=run_id,
        run_dir=run_dir,
        manifest_path=manifest_path,
        results_path=results_path,
        report_path=report_path,
        manifest=manifest,
    )


# --- CLI -------------------------------------------------------------------


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _positive_int(value: str) -> int:
    """Argparse type for an integer >= 1 (invalid values exit with code 2)."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"must be an integer, got {value!r}") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {parsed}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate any web page URL: page facts, QI-GEO estimated search intents, "
            "live citation check with web_search, and QI-GEO information gaps / edit "
            "proposals. No configuration file is needed."
        )
    )
    parser.add_argument("--url", required=True, help="page URL to evaluate (absolute http/https)")
    parser.add_argument(
        "--queries",
        default=None,
        metavar="PATH",
        help=(
            "optional query file. YAML mapping with 'queries' (list of strings or of "
            "{query, note} mappings) or a top-level list; existing "
            "configs/live-cbx-queries.yaml files load with target_url/target_site "
            "ignored; otherwise plain text, one query per line. User queries replace "
            "the QI-GEO estimated intents for --live."
        ),
    )
    parser.add_argument(
        "--query",
        action="append",
        default=[],
        metavar="TEXT",
        help="query to ask directly (repeatable; combined with --queries, de-duplicated)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "ask the generative search engine (web_search) and record whether this URL "
            "and its site were cited. Uses the user queries when given, otherwise the "
            "search intents estimated by QI-GEO"
        ),
    )
    parser.add_argument(
        "--optimize",
        action="store_true",
        help=(
            "run QI-GEO stages 01-08 once on the page body and report the top information "
            "gaps and the edit proposals (applied/discarded, review required)"
        ),
    )
    parser.add_argument(
        "--heading-baseline",
        action="store_true",
        help=(
            "also ask queries derived from the page headings (h2-h6) and JSON-LD FAQ as a "
            "reference baseline (requires --live; labelled 見出し由来（参考値）)"
        ),
    )
    parser.add_argument(
        "--force-search",
        action="store_true",
        help=(
            "ask web_search to look the queries up instead of leaving it to the model "
            "(sets tool_choice; without it the model may answer without searching, so "
            "citations cannot be measured). Requires --live"
        ),
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"model for QI-GEO and web_search (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--repetitions",
        type=int,
        default=DEFAULT_REPETITIONS,
        help=f"repetitions per query for --live (default: {DEFAULT_REPETITIONS})",
    )
    parser.add_argument(
        "--max-queries",
        type=int,
        default=DEFAULT_MAX_QUERIES,
        help=(
            "maximum number of generated queries (QI-GEO estimated intents and the "
            f"heading baseline; default: {DEFAULT_MAX_QUERIES})"
        ),
    )
    parser.add_argument(
        "--max-intents",
        type=_positive_int,
        default=DEFAULT_MAX_INTENTS,
        help=(
            "maximum number of search intents the stage 05.5 inference returns "
            f"(default: {DEFAULT_MAX_INTENTS}; must be >= 1). Values other than the "
            "default are reference only: the pre-registered H1/H2 evaluation keeps the "
            "top 5 gaps"
        ),
    )
    parser.add_argument(
        "--max-gaps",
        type=_positive_int,
        default=DEFAULT_MAX_GAPS,
        help=(
            "maximum number of stage 06-07 gaps (the detection prompt and the stage 07 "
            f"ranking; default: {DEFAULT_MAX_GAPS}; must be >= 1). The pre-registered "
            "H1/H2 evaluation candidates stay the top 5 gaps, so other values are "
            "reference only"
        ),
    )
    parser.add_argument(
        "--budget-usd",
        type=float,
        default=DEFAULT_BUDGET_USD,
        help=(
            "budget cap in USD for --live / --optimize; the run stops when the recorded "
            f"cost exceeds it (default: {DEFAULT_BUDGET_USD})"
        ),
    )
    parser.add_argument(
        "--experiments-dir",
        default=DEFAULT_EXPERIMENTS_DIR,
        help=f"directory for run outputs (default: {DEFAULT_EXPERIMENTS_DIR})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the arguments and print the plan without network or API calls",
    )
    return parser


def config_from_args(args: argparse.Namespace) -> PageReportConfig:
    """Build a :class:`PageReportConfig` from parsed CLI arguments."""
    return PageReportConfig(
        url=args.url,
        queries_path=args.queries,
        queries=tuple(args.query or ()),
        live=bool(args.live),
        optimize=bool(args.optimize),
        heading_baseline=bool(args.heading_baseline),
        force_search=bool(args.force_search),
        model=args.model,
        repetitions=args.repetitions,
        max_queries=args.max_queries,
        max_intents=args.max_intents,
        max_gaps=args.max_gaps,
        budget_usd=args.budget_usd,
        experiments_dir=args.experiments_dir,
    )


def _dry_run(config: PageReportConfig) -> int:
    try:
        target_url = normalize_url(config.url)
    except ValueError as exc:
        raise ConfigError(f"invalid url: {exc}") from exc
    provided = collect_provided_queries(config)
    if provided:
        query_source = SOURCE_PROVIDED
    elif config.live:
        query_source = SOURCE_QI_GEO
    else:
        query_source = "none"
    print(
        f"dry_run=true url={target_url} host={host_of(target_url)} model={config.model} "
        f"repetitions={config.repetitions} live={_flag(config.live)} "
        f"optimize={_flag(config.optimize)} heading_baseline={_flag(config.heading_baseline)} "
        f"force_search={_flag(config.force_search)} "
        f"qi_geo_mode={config.qi_geo_mode} query_source={query_source} "
        f"provided_queries={len(provided)} max_queries={config.max_queries} "
        f"max_intents={config.max_intents} max_gaps={config.max_gaps} "
        f"budget_usd={config.budget_usd:g} experiments_dir={config.experiments_dir}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/page_report.py --url ...``."""
    args = build_parser().parse_args(argv)
    try:
        config = config_from_args(args)
        if args.dry_run:
            return _dry_run(config)
        outcome = run_page_report(config)
    except Exception as exc:
        print(f"page report error: {format_error(exc)}", file=sys.stderr)
        return 1
    print(
        f"run_id={outcome.run_id} manifest={outcome.manifest_path} "
        f"results={outcome.results_path} report={outcome.report_path}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
