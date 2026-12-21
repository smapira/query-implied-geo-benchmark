"""Fixed-pool GEO comparison over live-retrieved competitor pages (issue #4).

This runner measures gate 2 (generation and citation) of the live validation
protocol on the CBX article without using the GEO-Bench dataset:

1. Fetch the target CBX article (``benchmarks.live.article``).
2. For each selected query, call the live ``web_search`` client once and build
   a fixed candidate pool from the cited external pages (``benchmarks.live.pool``):
   target article at ``target_index = 0``, then up to ``pool.max_competitors``
   fetched competitors, each truncated to ``pool.max_chars``. Queries without a
   usable competitor are skipped and recorded (a pool containing only the target
   makes the comparison meaningless).
3. Optimize the target article once per optimizer. The optimizer receives a
   query-free :class:`~qigeo.optimizers.Document` built by
   :func:`benchmarks.live.pool.optimization_document`, so the same optimized
   text is used for every evaluation query (``identity`` makes no LLM call).
4. For each evaluated query x optimizer, generate ``n`` answers with the
   existing fixed-pool answer prompt (``### Source N:``), extract citations, and
   compute ``citation_rate``, ``word_count_impression`` and ``pawc`` (paper
   mode) at ``target_index = 0``.
5. Compare every optimizer with ``identity`` using the existing derived metrics
   (``mean_gain``, ``win_tie_rate``, ``worst_case_performance``,
   ``downside_risk``); the primary metric is ``pawc`` and the secondary metric
   is ``citation_rate``.

Outputs
-------

Each run writes ``<experiments_dir>/<run_id>/`` (``experiments/`` is ignored by
Git; third-party page text is never committed):

- ``manifest.json``: run conditions (model, temperature, n, pool limits,
  target article metadata, optimized document hashes, budget projection, usage,
  cost, wall time). A failure partway through writes the manifest with an
  ``error`` field and the partial usage/cost totals.
- ``results.jsonl``: one JSON object per line, flushed as the run progresses
  (``target_article``, ``pool``, ``optimized_document``, ``result``,
  ``derived_metrics``, ``summary``).
- ``report.md``: Japanese summary, optimizer table, derived metrics, per-query
  table, skipped queries, exclusions and limitations.
- ``optimized_documents/<optimizer>.txt``: optimized target text for review
  (derived from the target article only).

Costs use :func:`benchmarks.metrics.cost.execution_cost` and
``web_search_call_cost`` with the pricing table from ``pricing_path`` (token
prices plus ``web_search_per_1000_calls_usd``). Pool-building web_search call
counts come from each answer (``web_search_calls`` /
``web_search_calls_source``) and are recorded in the pool record, summary, and
manifest; ``cost_usd`` includes them. A model without a pricing entry, a
missing web_search rate, or an unknown call count yields ``cost_usd: null``
with a ``UserWarning``. The LLM client (optimization and answer generation) is
wrapped in :class:`~qigeo.llm.cache.CachedLLMClient`; web search calls and page
fetches are not cached. Before answer generation the runner projects the answer
phase cost and aborts with :class:`BudgetExceededError` when the projection
exceeds ``budget_usd``; observed cost is also checked after every billable call.

The optional ``qi_geo:`` section holds the QI-GEO optimizer settings from
protocol §9.3 plus ``diagnostics`` (default ``true``). When ``qi_geo`` is in
``optimizers``, the optimizer is built with
``get_optimizer("qi_geo", llm=client, config=..., diagnostics_dir=...)`` and
``diagnostics_dir`` is the run directory ``experiments/<run_id>/``, so the
optimizer writes ``experiments/<run_id>/qi_geo/<sanitized source_id>.json``
(``diagnostics: false`` writes nothing). Unknown ``qi_geo`` keys are rejected.
Other optimizers keep the ``get_optimizer(name, llm=client)`` shape and are
unchanged when ``qi_geo`` is omitted or absent from ``optimizers``.

The optional top-level ``review_file`` key (issue #32) points to a human review
YAML written by ``benchmarks/live/qi_geo_review.py export``. It requires
``qi_geo`` in ``optimizers`` and ``qi_geo.diagnostics: true`` (checked in
configuration validation). After the ``qi_geo`` optimization, the approved
additions are applied to the optimized document (built from
``optimization_document`` = the ``max_chars``-truncated target text) via
:func:`benchmarks.live.qi_geo_review.apply_approved_edits`, and that text is
used for answer generation and saved as ``optimized_documents/qi_geo.txt``.
Verification: every item's ``source_id`` must match the target document
(``live-cbx:target:source:0``), its ``anchor_id`` / ``block_sha256`` /
``block_excerpt`` must match the diagnostics written for this run, and the
diagnostics blocks and auto-applied edits must reproduce the base and optimized
texts. Any structural mismatch raises ``ReviewError`` and aborts the run (the
manifest records the error). Approved items that fail the stage 08 guardrail
re-check are **skipped and recorded** (not fatal): counts and reasons go into
``manifest.json`` / ``results.jsonl``'s ``optimized_document`` record (``review``
key) and into the diagnostics JSON (``review_applied`` key). Without
``review_file``, behavior is unchanged.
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
import os
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from benchmarks.datasets.geobench import BenchItem
from benchmarks.evaluators.answer_generator import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TEMPERATURE,
    GeneratedAnswer,
    build_answer_prompt,
    generate_answers,
)
from benchmarks.evaluators.citation import extract_citations
from benchmarks.live._common import (
    BudgetExceededError,
    ConfigError,
    JsonlWriter,
    TrackingLLMClient,
    UsageTracker,
    WebSearchClient,
    aggregate_usage,
    as_bool,
    as_int,
    as_number,
    as_optional_str,
    as_str,
    check_budget_after_call,
    cost_for_tracker,
    cost_for_usage,
    estimate_call_cost,
    format_cost,
    format_error,
    format_optional_float,
    format_rate,
    mean,
    new_run_id,
    reject_unknown,
    resolve_repo_path,
    section,
    sha256_text,
    usage_delta,
    write_json_atomic,
)
from benchmarks.live.article import Article, fetch_article
from benchmarks.live.pool import (
    DATASET_REVISION,
    DEFAULT_FETCH_TIMEOUT_SEC,
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_COMPETITORS,
    PageFetcher,
    PoolLimits,
    QueryPool,
    build_query_pool,
    build_target_source,
    optimization_document,
    replace_target_source,
)
from benchmarks.live.qi_geo_review import (
    ReviewError,
    apply_approved_edits,
    build_review_record,
    load_diagnostics_document,
    load_review_queue,
)
from benchmarks.live.queries import QuerySet, QuerySpec, load_query_set
from benchmarks.metrics import (
    citation_rate,
    downside_risk,
    load_pricing,
    mean_gain,
    pawc,
    win_tie_rate,
    word_count_impression,
    worst_case_performance,
)
from benchmarks.metrics.cost import PricingTable, web_search_call_cost
from benchmarks.qi_geo_config import (
    QI_GEO_OPTIMIZER_NAME,
    QiGeoSection,
    QiGeoSectionError,
    create_optimizers,
    parse_qi_geo_section,
)
from qigeo.llm import (
    CachedLLMClient,
    FakeLLMClient,
    LLMClient,
    OpenAICompatibleClient,
    OpenAIWebSearchClient,
)
from qigeo.llm.openai_client import DEFAULT_MAX_TOKENS_PARAM, SUPPORTED_MAX_TOKENS_PARAMS
from qigeo.manifest import collect_environment, sha256_file
from qigeo.optimizers import list_optimizers, make_context
from qigeo.optimizers.qi_geo.diagnostics import diagnostics_path
from qigeo.urls import normalize_url

DEFAULT_CONFIG_PATH = "configs/live-cbx-pool.yaml"
DEFAULT_QUERIES_PATH = "configs/live-cbx-queries.yaml"
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_PRICING_PATH = "configs/pricing.yaml"
DEFAULT_N = 3
DEFAULT_BUDGET_USD = 10.0
DEFAULT_TIMEOUT_SEC = 180.0
DEFAULT_MAX_ATTEMPTS = 3
PROVIDER_OPENAI_COMPATIBLE = "openai_compatible"
PROVIDER_FAKE = "fake"
SUPPORTED_LLM_PROVIDERS = frozenset({PROVIDER_OPENAI_COMPATIBLE, PROVIDER_FAKE})
DEFAULT_LLM_PROVIDER = PROVIDER_OPENAI_COMPATIBLE
PROVIDER_WEB_SEARCH = "openai_web_search"
SUPPORTED_WEB_SEARCH_PROVIDERS = frozenset({PROVIDER_WEB_SEARCH})
BASELINE_OPTIMIZER = "identity"
OBJECTIVE_MODE = "paper"
POS_INDEX_BASE = 0
WORD_COUNT_DEFINITION = "all_tokens"
NUMERIC_METRICS: tuple[str, ...] = ("citation_rate", "word_count_impression", "pawc")
REPORT_DERIVED_METRICS: tuple[str, ...] = ("pawc", "citation_rate")

MANIFEST_FILENAME = "manifest.json"
RESULTS_FILENAME = "results.jsonl"
REPORT_FILENAME = "report.md"
OPTIMIZED_DIRNAME = "optimized_documents"

COST_NOTE = (
    "費用は configs/pricing.yaml のトークン単価と web_search ツール呼び出し単価"
    "（web_search_per_1000_calls_usd）で計算する。呼び出し回数は応答の "
    "web_search_call（無ければ search_queries 本数の代理値）を使い、単価未登録・"
    "回数不明のときは null になる。ページ取得の通信費は含まない。"
)
BUDGET_METHOD = (
    "回答生成の前に、評価対象の全クエリ × optimizer の回答プロンプト文字数を"
    "1 文字 = 1 トークンと上限側に見積もり、completion は max_tokens × n で"
    "見積もった費用に既存の累積費用を足して budget_usd と比較する。"
    "実測費用も呼び出しごとに累積し、budget_usd を超えたら中止する。"
    "pricing に単価が無いモデルでは見積もりと判定を行わない。"
)

_TOP_LEVEL_KEYS = frozenset(
    {
        "model",
        "temperature",
        "n",
        "max_tokens",
        "queries_path",
        "queries",
        "optimizers",
        "qi_geo",
        "pool",
        "llm",
        "web_search",
        "cache",
        "pricing_path",
        "experiments_dir",
        "budget_usd",
        "review_file",
    }
)
_LLM_KEYS = frozenset({"provider", "base_url", "timeout_sec", "max_attempts", "max_tokens_param"})
_WEB_SEARCH_KEYS = frozenset({"provider", "timeout_sec", "max_attempts"})
_POOL_KEYS = frozenset({"max_competitors", "max_chars", "fetch_timeout_sec"})
_CACHE_KEYS = frozenset({"enabled", "path"})


@dataclass(frozen=True)
class PoolLLMConfig:
    """LLM client settings for optimization and answer generation."""

    provider: str
    base_url: str | None
    timeout_sec: float
    max_attempts: int
    max_tokens_param: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "timeout_sec": self.timeout_sec,
            "max_attempts": self.max_attempts,
            "max_tokens_param": self.max_tokens_param,
        }


@dataclass(frozen=True)
class WebSearchConfig:
    """Live web search client settings used to build the candidate pool."""

    provider: str
    timeout_sec: float
    max_attempts: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "timeout_sec": self.timeout_sec,
            "max_attempts": self.max_attempts,
        }


@dataclass(frozen=True)
class PoolCacheConfig:
    """LLM JSONL cache settings (same shape as ``benchmarks/runner.py``)."""

    enabled: bool
    path: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "path": self.path}


@dataclass(frozen=True)
class PoolRunnerConfig:
    """Validated fixed-pool comparison configuration parsed from YAML."""

    model: str
    temperature: float
    n: int
    max_tokens: int
    queries_path: str
    queries: tuple[str, ...] | None
    optimizers: tuple[str, ...]
    qi_geo: QiGeoSection
    pool: PoolLimits
    llm: PoolLLMConfig
    web_search: WebSearchConfig
    cache: PoolCacheConfig
    pricing_path: str
    experiments_dir: str
    budget_usd: float
    review_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the effective configuration as JSON-compatible data."""
        return {
            "model": self.model,
            "temperature": self.temperature,
            "n": self.n,
            "max_tokens": self.max_tokens,
            "queries_path": self.queries_path,
            "queries": list(self.queries) if self.queries is not None else None,
            "optimizers": list(self.optimizers),
            "qi_geo": self.qi_geo.to_dict(),
            "pool": self.pool.to_dict(),
            "llm": self.llm.to_dict(),
            "web_search": self.web_search.to_dict(),
            "cache": self.cache.to_dict(),
            "pricing_path": self.pricing_path,
            "experiments_dir": self.experiments_dir,
            "budget_usd": self.budget_usd,
            "review_file": self.review_file,
        }


@dataclass(frozen=True)
class PoolRunOutcome:
    """Paths and manifest of a completed fixed-pool comparison run."""

    run_id: str
    run_dir: Path
    manifest_path: Path
    results_path: Path
    report_path: Path
    manifest: dict[str, Any]


def _parse_queries(data: Mapping[str, Any]) -> tuple[str, ...] | None:
    raw = data.get("queries")
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfigError("queries must be a list of query strings")
    names: list[str] = []
    for entry in raw:
        name = " ".join(as_str(entry, "queries[]").split())
        if name in names:
            raise ConfigError(f"duplicate query in queries: {name!r}")
        names.append(name)
    if not names:
        raise ConfigError("queries must contain at least one query")
    return tuple(names)


def _parse_optimizers(data: Mapping[str, Any]) -> tuple[str, ...]:
    raw = data.get("optimizers", [BASELINE_OPTIMIZER])
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfigError("optimizers must be a list of optimizer names")
    names: list[str] = []
    for entry in raw:
        name = as_str(entry, "optimizers[]")
        if name in names:
            raise ConfigError(f"duplicate optimizer {name!r}")
        names.append(name)
    if not names:
        raise ConfigError("optimizers must contain at least one optimizer")
    registered = list_optimizers()
    unknown = [name for name in names if name not in registered]
    if unknown:
        raise ConfigError(
            f"unknown optimizer(s): {', '.join(unknown)}; registered: {', '.join(registered)}"
        )
    if BASELINE_OPTIMIZER not in names:
        raise ConfigError(
            f"optimizers must include {BASELINE_OPTIMIZER!r} as the comparison baseline"
        )
    return tuple(names)


def parse_config(data: Any) -> PoolRunnerConfig:
    """Validate a parsed YAML mapping and return a :class:`PoolRunnerConfig`."""
    if not isinstance(data, Mapping):
        raise ConfigError("config must be a YAML mapping")
    reject_unknown(data, _TOP_LEVEL_KEYS, "config")

    llm_raw = section(data, "llm", _LLM_KEYS)
    llm_provider = as_str(llm_raw.get("provider", DEFAULT_LLM_PROVIDER), "llm.provider")
    if llm_provider not in SUPPORTED_LLM_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_LLM_PROVIDERS))
        raise ConfigError(f"llm.provider must be one of ({supported}), got {llm_provider!r}")
    max_tokens_param = as_str(
        llm_raw.get("max_tokens_param", DEFAULT_MAX_TOKENS_PARAM), "llm.max_tokens_param"
    )
    if max_tokens_param not in SUPPORTED_MAX_TOKENS_PARAMS:
        supported = ", ".join(sorted(SUPPORTED_MAX_TOKENS_PARAMS))
        raise ConfigError(
            f"llm.max_tokens_param must be one of ({supported}), got {max_tokens_param!r}"
        )
    llm = PoolLLMConfig(
        provider=llm_provider,
        base_url=as_optional_str(llm_raw.get("base_url"), "llm.base_url"),
        timeout_sec=as_number(
            llm_raw.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            "llm.timeout_sec",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        max_attempts=as_int(
            llm_raw.get("max_attempts", DEFAULT_MAX_ATTEMPTS), "llm.max_attempts", minimum=1
        ),
        max_tokens_param=max_tokens_param,
    )

    web_search_raw = section(data, "web_search", _WEB_SEARCH_KEYS)
    web_search_provider = as_str(
        web_search_raw.get("provider", PROVIDER_WEB_SEARCH), "web_search.provider"
    )
    if web_search_provider not in SUPPORTED_WEB_SEARCH_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_WEB_SEARCH_PROVIDERS))
        raise ConfigError(
            f"web_search.provider must be one of ({supported}), got {web_search_provider!r}"
        )
    web_search = WebSearchConfig(
        provider=web_search_provider,
        timeout_sec=as_number(
            web_search_raw.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            "web_search.timeout_sec",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        max_attempts=as_int(
            web_search_raw.get("max_attempts", DEFAULT_MAX_ATTEMPTS),
            "web_search.max_attempts",
            minimum=1,
        ),
    )

    pool_raw = section(data, "pool", _POOL_KEYS)
    pool = PoolLimits(
        max_competitors=as_int(
            pool_raw.get("max_competitors", DEFAULT_MAX_COMPETITORS),
            "pool.max_competitors",
            minimum=1,
        ),
        max_chars=as_int(pool_raw.get("max_chars", DEFAULT_MAX_CHARS), "pool.max_chars", minimum=1),
        fetch_timeout_sec=as_number(
            pool_raw.get("fetch_timeout_sec", DEFAULT_FETCH_TIMEOUT_SEC),
            "pool.fetch_timeout_sec",
            minimum=0.0,
            exclusive_minimum=True,
        ),
    )

    cache_raw = section(data, "cache", _CACHE_KEYS)
    cache = PoolCacheConfig(
        enabled=as_bool(cache_raw.get("enabled", True), "cache.enabled"),
        path=as_optional_str(cache_raw.get("path"), "cache.path"),
    )

    try:
        qi_geo = parse_qi_geo_section(data.get("qi_geo"))
    except QiGeoSectionError as exc:
        raise ConfigError(str(exc)) from exc

    optimizers = _parse_optimizers(data)
    review_file = as_optional_str(data.get("review_file"), "review_file")
    if review_file is not None:
        if QI_GEO_OPTIMIZER_NAME not in optimizers:
            raise ConfigError(
                "review_file requires 'qi_geo' in optimizers; add qi_geo to the optimizer list"
            )
        if not qi_geo.diagnostics:
            raise ConfigError(
                "review_file requires qi_geo.diagnostics: true (the review queue is verified "
                "against the run diagnostics)"
            )

    return PoolRunnerConfig(
        model=as_str(data.get("model"), "model"),
        temperature=as_number(
            data.get("temperature", DEFAULT_TEMPERATURE), "temperature", minimum=0.0
        ),
        n=as_int(data.get("n", DEFAULT_N), "n", minimum=1),
        max_tokens=as_int(data.get("max_tokens", DEFAULT_MAX_TOKENS), "max_tokens", minimum=1),
        queries_path=as_str(data.get("queries_path", DEFAULT_QUERIES_PATH), "queries_path"),
        queries=_parse_queries(data),
        optimizers=optimizers,
        qi_geo=qi_geo,
        pool=pool,
        llm=llm,
        web_search=web_search,
        cache=cache,
        pricing_path=as_str(data.get("pricing_path", DEFAULT_PRICING_PATH), "pricing_path"),
        experiments_dir=as_str(
            data.get("experiments_dir", DEFAULT_EXPERIMENTS_DIR), "experiments_dir"
        ),
        budget_usd=as_number(
            data.get("budget_usd", DEFAULT_BUDGET_USD),
            "budget_usd",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        review_file=review_file,
    )


def load_config(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> PoolRunnerConfig:
    """Load and validate a fixed-pool comparison configuration YAML file."""
    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_config(raw)


def _coerce_config(
    config: PoolRunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
) -> PoolRunnerConfig:
    if isinstance(config, PoolRunnerConfig):
        return config
    if isinstance(config, Mapping):
        return parse_config(config)
    return load_config(config)


def select_queries(
    query_set: QuerySet,
    subset: tuple[str, ...] | None,
) -> tuple[QuerySpec, ...]:
    """Return the configured query subset in config order, or all queries.

    Raises:
        ConfigError: If a query in *subset* is not in *query_set*.
    """
    if subset is None:
        return query_set.queries
    by_query = {spec.query: spec for spec in query_set.queries}
    selected: list[QuerySpec] = []
    missing: list[str] = []
    for name in subset:
        spec = by_query.get(name)
        if spec is None:
            missing.append(name)
            continue
        selected.append(spec)
    if missing:
        raise ConfigError(f"queries not found in query set: {', '.join(missing)}")
    return tuple(selected)


def _create_web_search_client(config: PoolRunnerConfig) -> OpenAIWebSearchClient:
    return OpenAIWebSearchClient(
        timeout=config.web_search.timeout_sec,
        max_attempts=config.web_search.max_attempts,
    )


def resolve_cache_path(config: PoolRunnerConfig) -> Path | None:
    """Return the LLM cache path for *config*, or ``None`` if disabled."""
    if not config.cache.enabled:
        return None
    if config.cache.path is not None:
        return Path(config.cache.path)
    return Path(config.experiments_dir) / ".cache" / "llm_cache.jsonl"


def create_llm_client(
    config: PoolRunnerConfig,
    *,
    override: LLMClient | None = None,
    tracker: UsageTracker | None = None,
) -> LLMClient:
    """Create the configured LLM client, usage tracker, and disk cache.

    The layering is ``CachedLLMClient(TrackingLLMClient(provider))``, so only
    actual provider calls are recorded by *tracker*. ``override`` replaces the
    provider-created client (used by tests) while still honoring the cache
    setting.
    """
    if override is not None:
        client: LLMClient = override
    elif config.llm.provider == PROVIDER_FAKE:
        client = FakeLLMClient()
    elif config.llm.provider == PROVIDER_OPENAI_COMPATIBLE:
        client = OpenAICompatibleClient(
            base_url=config.llm.base_url,
            timeout=config.llm.timeout_sec,
            max_attempts=config.llm.max_attempts,
            max_tokens_param=config.llm.max_tokens_param,
        )
    else:  # pragma: no cover - parse_config validates provider
        raise ConfigError(f"unsupported llm.provider {config.llm.provider!r}")
    if tracker is not None:
        client = TrackingLLMClient(client, tracker)
    cache_path = resolve_cache_path(config)
    if cache_path is None:
        return client
    return CachedLLMClient(client, cache_path)


def _default_fetcher(config: PoolRunnerConfig) -> PageFetcher:
    timeout = config.pool.fetch_timeout_sec

    def fetch(url: str) -> Article:
        return fetch_article(url, timeout=timeout)

    return fetch


def evaluate_answers(
    item: BenchItem,
    answers: Sequence[GeneratedAnswer],
) -> dict[str, Any]:
    """Compute target-source metrics for one query's answers (paper mode)."""
    n_sources = len(item.sources)
    rate_result = citation_rate(answers, target_index=item.target_index, n_sources=n_sources)
    word_count_values: list[float] = []
    pawc_values: list[float] = []
    for answer in answers:
        word_count_scores = word_count_impression(
            answer.text,
            n_sources=n_sources,
            mode=OBJECTIVE_MODE,
            word_count_definition=WORD_COUNT_DEFINITION,
        )
        pawc_scores = pawc(
            answer.text,
            n_sources=n_sources,
            mode=OBJECTIVE_MODE,
            pos_index_base=POS_INDEX_BASE,
            word_count_definition=WORD_COUNT_DEFINITION,
        )
        word_count_values.append(word_count_scores[item.target_index])
        pawc_values.append(pawc_scores[item.target_index])
    word_count_mean = sum(word_count_values) / len(word_count_values) if word_count_values else 0.0
    pawc_mean = sum(pawc_values) / len(pawc_values) if pawc_values else 0.0
    return {
        "citation_rate": {
            "rate": rate_result.rate,
            "cited": rate_result.cited,
            "total": rate_result.total,
            "skipped": rate_result.skipped,
        },
        "word_count_impression": word_count_mean,
        "pawc": pawc_mean,
    }


def _metric_value(metrics: Mapping[str, Any], metric: str) -> float:
    if metric == "citation_rate":
        return float(metrics["citation_rate"]["rate"])
    return float(metrics[metric])


def _serialize_answer(answer: GeneratedAnswer, n_sources: int) -> dict[str, Any]:
    sentences = extract_citations(answer.text, n_sources=n_sources)
    return {
        "answer_index": answer.answer_index,
        "chars": len(answer.text),
        "sha256": sha256_text(answer.text),
        "model": answer.model,
        "provider": answer.provider,
        "sentences": [
            {
                "index": sentence.index,
                "citations": list(sentence.citations),
                "invalid_citations": list(sentence.invalid_citations),
            }
            for sentence in sentences
        ],
    }


def project_answer_cost(
    items: Sequence[BenchItem],
    *,
    model: str,
    pricing: PricingTable,
    max_tokens: int,
    n: int,
) -> float | None:
    """Project the answer-phase cost from the actual answer prompts."""
    if pricing.lookup(model) is None:
        return None
    total = 0.0
    for item in items:
        prompt_chars = len(build_answer_prompt(item))
        cost = estimate_call_cost(
            prompt_chars=prompt_chars,
            completion_tokens=max_tokens * n,
            model=model,
            pricing=pricing,
        )
        if cost is None:  # pragma: no cover - pricing.lookup checked above
            return None
        total += cost
    return total


def _spent_cost(tracker: UsageTracker, pricing: PricingTable) -> float | None:
    return cost_for_tracker(tracker, pricing, warn=False)


def _tracker_web_search_cost(
    tracker: UsageTracker,
    pricing: PricingTable,
    fallback_model: str,
) -> float | None:
    if tracker.web_search_calls_unknown:
        return web_search_call_cost(None, fallback_model, pricing)
    total = 0.0
    for model, calls in sorted(tracker.web_search_calls_by_model().items()):
        if calls == 0:
            continue
        cost = web_search_call_cost(calls, model, pricing)
        if cost is None:
            return None
        total += cost
    return total


def _records_of(records: Sequence[Mapping[str, Any]], record_type: str) -> list[Mapping[str, Any]]:
    return [record for record in records if record.get("type") == record_type]


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|")


def _short_sha(value: Any) -> str:
    if isinstance(value, str) and value:
        return value[:12]
    return "(なし)"


def _format_usage_cell(usage: Mapping[str, Any]) -> str:
    return (
        f"{usage.get('prompt_tokens', 0)} / {usage.get('completion_tokens', 0)} / "
        f"{usage.get('total_tokens', 0)}"
    )


def _format_optional_calls(value: Any) -> str:
    if value is None:
        return "unknown"
    return str(value)


def _budget_cell(budget: Mapping[str, Any]) -> str:
    budget_usd = budget.get("budget_usd")
    if budget_usd is None:
        return "n/a"
    if budget.get("enforced"):
        projected = budget.get("projected_total_usd")
        projected_cell = format_optional_float(projected, 6)
        return (
            f"上限 {float(budget_usd):.6f} USD（回答フェーズ前に見積 {projected_cell} USD で判定）"
        )
    reason = budget.get("skipped_reason") or "unknown"
    return f"上限 {float(budget_usd):.6f} USD（判定なし: {reason}）"


def _reason_summary(reason: str) -> str:
    return reason.split(":", 1)[0]


def _exclusion_counts(
    pool_records: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str, int]]:
    counts: Counter[tuple[str, str]] = Counter()
    for record in pool_records:
        for exclusion in record.get("exclusions", []):
            counts[(str(record["query"]), _reason_summary(str(exclusion.get("reason", ""))))] += 1
    ordered = sorted(counts.items(), key=lambda item: (item[0][0], -item[1], item[0][1]))
    return [(query, reason, count) for (query, reason), count in ordered]


def _optimizer_mean(
    result_index: Mapping[tuple[str, str], Mapping[str, Any]],
    evaluated_queries: Sequence[str],
    optimizer: str,
    metric: str,
) -> float | None:
    values: list[float] = []
    for query in evaluated_queries:
        record = result_index.get((query, optimizer))
        if record is not None:
            values.append(_metric_value(record["metrics"], metric))
    return mean(values)


def _review_cell(review: Mapping[str, Any]) -> str:
    file_cell = (
        f"`{review.get('review_file')}` (sha256 `{_short_sha(review.get('review_file_sha256'))}…`)"
    )
    if not review.get("applied"):
        return f"{file_cell}、適用なし（評価クエリなし）"
    decisions = review.get("decision_counts") or {}
    return (
        f"{file_cell}、承認 {decisions.get('approve', 0)} 件のうち適用 "
        f"{decisions.get('approve_applied', 0)} 件・ガードレール拒否 "
        f"{decisions.get('approve_guardrail_blocked', 0)} 件、却下 "
        f"{decisions.get('reject', 0)} 件、未承認 {decisions.get('pending', 0)} 件"
    )


def build_report(manifest: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> str:
    """Render the Japanese summary report (``report.md``) from manifest and records."""
    pool_records = _records_of(records, "pool")
    optimized_records = _records_of(records, "optimized_document")
    result_records = _records_of(records, "result")
    derived_records = _records_of(records, "derived_metrics")
    optimizers = list(manifest.get("optimizers") or [])
    result_index = {(record["query"], record["optimizer"]): record for record in result_records}
    optimized_index = {record["optimizer"]: record for record in optimized_records}
    derived_index = {(record["optimizer"], record["metric"]): record for record in derived_records}
    evaluated_queries = [record["query"] for record in pool_records if not record.get("skipped")]
    skipped_records = [record for record in pool_records if record.get("skipped")]
    usage = manifest.get("usage_total", {})
    budget = manifest.get("budget") or {}
    target_article = manifest.get("target_article") or {}
    pool_limits = manifest.get("pool_limits") or {}
    reported_models = ", ".join(manifest.get("reported_models") or []) or "(なし)"
    review = manifest.get("review")
    review_rows = (
        [f"| 承認済み編集 (review_file) | {_review_cell(review)} |"]
        if isinstance(review, Mapping)
        else []
    )
    review_limitations = (
        [
            "- `qi_geo` に `review_file` を指定した場合、保護セクションの人手承認済み追記を"
            "最適化文書に適用したテキストで回答を生成する。承認済みでもガードレール再検査で"
            "拒否した項目は適用せず、件数と理由を `manifest.json` / `results.jsonl` の `review` "
            "と診断の `review_applied` に記録する。"
        ]
        if isinstance(review, Mapping)
        else []
    )

    lines = [
        "# 固定プール GEO 比較レポート（CBX 記事、関門②）",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| run_id | `{manifest.get('run_id')}` |",
        f"| 開始 (UTC) | {manifest.get('started_at')} |",
        f"| 終了 (UTC) | {manifest.get('finished_at')} |",
        f"| 対象ページ | {manifest.get('target_url')} |",
        f"| 対象サイト | {manifest.get('target_site')} |",
        f"| データセット revision | `{manifest.get('dataset_revision')}` |",
        f"| モデル（設定） | `{manifest.get('model')}` |",
        f"| 報告モデル | {reported_models} |",
        f"| 実行クエリ数 | {manifest.get('query_count', 0)}",
        f"| 評価クエリ数 | {manifest.get('evaluated_query_count', len(evaluated_queries))}",
        f"| スキップクエリ数 | {len(skipped_records)}",
        f"| optimizer | {', '.join(f'`{name}`' for name in optimizers) or '(なし)'} |",
        *review_rows,
        f"| n（回答数 / クエリ） | {manifest.get('n')} |",
        f"| 温度 | {manifest.get('temperature')} |",
        f"| 最大トークン | {manifest.get('max_tokens')} |",
        f"| プール | 最大競合 {pool_limits.get('max_competitors')} / "
        f"切り詰め {pool_limits.get('max_chars')} 文字 / "
        f"取得タイムアウト {pool_limits.get('fetch_timeout_sec')} 秒 |",
        f"| 対象記事 | {target_article.get('original_chars')} 文字"
        f"（保持 {target_article.get('stored_chars')} 文字、"
        f"切り詰め {'あり' if target_article.get('truncated') else 'なし'}、"
        f"本文 sha256 `{_short_sha(target_article.get('sha256'))}`…） |",
        f"| usage (prompt / completion / total) | {_format_usage_cell(usage)} |",
        f"| web_search 呼び出し | "
        f"{_format_optional_calls(manifest.get('web_search_calls'))}"
        f"（source: {manifest.get('web_search_calls_source') or 'n/a'}） |",
        f"| web_search 費用 (USD) | {format_cost(manifest.get('web_search_cost_usd'))} |",
        f"| 費用 (USD) | {format_cost(manifest.get('cost_usd'))} |",
        f"| 予算 | {_budget_cell(budget)} |",
        f"| 実行時間 (秒) | {float(manifest.get('wall_time_sec') or 0.0):.3f} |",
        "",
        f"> {COST_NOTE}",
        "",
        "## プール（クエリ別）",
        "",
        "| # | クエリ | source | 引用数 | 外部 URL 数 | 競合数 | 切り詰め | 除外数 | 状態 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    if not pool_records:
        lines.append("| - | (記録なし) | - | - | - | - | - | - | - |")
    for index, record in enumerate(pool_records, start=1):
        sources = record.get("sources", [])
        truncated_count = sum(1 for source in sources if source.get("truncated"))
        status = f"スキップ: {record.get('skip_reason')}" if record.get("skipped") else "評価"
        lines.append(
            f"| {index} | `{_escape_cell(str(record.get('query')))}` | "
            f"{record.get('source')} | {record.get('citation_count')} | "
            f"{record.get('external_url_count')} | {record.get('competitor_count')} | "
            f"{truncated_count} | {len(record.get('exclusions', []))} | {status} |"
        )

    lines.extend(
        [
            "",
            "## optimizer 別結果",
            "",
            "| optimizer | 最適化 chars | 変更 | optimized sha256 | "
            "citation_rate 平均 | word_count_impression 平均 | pawc 平均 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    if not optimizers:
        lines.append("| (なし) | - | - | - | - | - | - |")
    for optimizer in optimizers:
        optimized = optimized_index.get(optimizer)
        chars_cell = str(optimized.get("optimized_chars")) if optimized else "n/a"
        changed_cell = ("はい" if optimized.get("changed") else "いいえ") if optimized else "n/a"
        sha_cell = _short_sha(optimized.get("optimized_sha256")) if optimized else "(なし)"
        if optimized:
            sha_cell += "…"
        rate_mean = _optimizer_mean(result_index, evaluated_queries, optimizer, "citation_rate")
        wc_mean = _optimizer_mean(
            result_index, evaluated_queries, optimizer, "word_count_impression"
        )
        pawc_mean = _optimizer_mean(result_index, evaluated_queries, optimizer, "pawc")
        lines.append(
            f"| `{optimizer}` | {chars_cell} | {changed_cell} | `{sha_cell}` | "
            f"{format_optional_float(rate_mean, 4)} | "
            f"{format_optional_float(wc_mean, 4)} | "
            f"{format_optional_float(pawc_mean, 4)} |"
        )

    lines.extend(
        [
            "",
            "平均は評価クエリごとの値の単純平均（各クエリで n 回答を平均した値を使う）。"
            "`identity` が比較基準。",
            "",
            "### identity に対する派生指標",
            "",
            "| optimizer | metric | mean_gain | win_tie_rate (WTR) | "
            "worst_case_performance (WCP) | downside_risk (DR) | クエリ数 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    if not optimizers:
        lines.append("| (なし) | - | - | - | - | - | - |")
    for optimizer in optimizers:
        for metric in REPORT_DERIVED_METRICS:
            derived = derived_index.get((optimizer, metric))
            values = (derived.get("values") or {}) if derived else {}
            query_count = derived.get("query_count", 0) if derived else 0
            lines.append(
                f"| `{optimizer}` | {metric} | "
                f"{format_optional_float(values.get('mean_gain'), 4)} | "
                f"{format_optional_float(values.get('win_tie_rate'), 4)} | "
                f"{format_optional_float(values.get('worst_case_performance'), 4)} | "
                f"{format_optional_float(values.get('downside_risk'), 4)} | {query_count} |"
            )

    lines.extend(
        [
            "",
            "## クエリ × optimizer 結果",
            "",
            "| # | クエリ | optimizer | 競合数 | citation_rate | word_count_impression | pawc |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    has_evaluated = any(not record.get("skipped") for record in pool_records)
    if not has_evaluated or not optimizers:
        lines.append("| - | (評価対象なし) | - | - | - | - | - |")
    for index, pool_record in enumerate(pool_records, start=1):
        query = str(pool_record.get("query"))
        if pool_record.get("skipped"):
            continue
        for optimizer in optimizers:
            result = result_index.get((query, optimizer))
            if result is None:
                lines.append(
                    f"| {index} | `{_escape_cell(query)}` | `{optimizer}` | "
                    f"{pool_record.get('competitor_count')} | n/a | n/a | n/a |"
                )
                continue
            metrics = result["metrics"]
            rate = metrics["citation_rate"]
            lines.append(
                f"| {index} | `{_escape_cell(query)}` | `{optimizer}` | "
                f"{result.get('competitor_count')} | "
                f"{format_rate(int(rate['cited']), int(rate['total']))} | "
                f"{format_optional_float(float(metrics['word_count_impression']), 4)} | "
                f"{format_optional_float(float(metrics['pawc']), 4)} |"
            )

    lines.extend(
        [
            "",
            "## スキップしたクエリ",
            "",
            "| クエリ | 理由 | 引用数 | 外部 URL 数 |",
            "|---|---|---|---|",
        ]
    )
    if not skipped_records:
        lines.append("| (なし) | - | - | - |")
    for record in skipped_records:
        lines.append(
            f"| `{_escape_cell(str(record.get('query')))}` | `{record.get('skip_reason')}` | "
            f"{record.get('citation_count')} | {record.get('external_url_count')} |"
        )

    lines.extend(
        [
            "",
            "## プール除外の内訳",
            "",
            "| クエリ | 理由 | 件数 |",
            "|---|---|---|",
        ]
    )
    exclusion_rows = _exclusion_counts(pool_records)
    if not exclusion_rows:
        lines.append("| (除外なし) | - | 0 |")
    for query, reason, count in exclusion_rows:
        lines.append(f"| `{_escape_cell(query)}` | `{reason}` | {count} |")
    lines.append("")
    lines.append("除外した URL とエラー内容は `results.jsonl` の `pool` レコードに記録している。")

    lines.extend(
        [
            "",
            "## 最適化文書（optimizer ごとに 1 回、対象記事のみ）",
            "",
            "| optimizer | source_id | 元 chars | 最適化後 chars | 変更 | 元 sha256 | "
            "最適化後 sha256 | 保存先 | 費用 (USD) |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
    )
    if not optimized_records:
        lines.append("| (記録なし) | - | - | - | - | - | - | - | - |")
    for record in optimized_records:
        lines.append(
            f"| `{record.get('optimizer')}` | `{record.get('source_id')}` | "
            f"{record.get('original_chars')} | {record.get('optimized_chars')} | "
            f"{'はい' if record.get('changed') else 'いいえ'} | "
            f"`{_short_sha(record.get('original_sha256'))}…` | "
            f"`{_short_sha(record.get('optimized_sha256'))}…` | "
            f"`{record.get('optimized_text_path')}` | "
            f"{format_cost(record.get('cost_usd'))} |"
        )

    lines.extend(
        [
            "",
            "## 注意と限界",
            "",
            "- 本比較は関門②（固定プールからの回答生成と引用）のみを測る。"
            "関門①（検索エンジンが候補を集め、どのページを使うかを選ぶ段階）は測らない。",
            "- プールは各クエリの web_search 回答の引用注釈（url_citation）から作る。"
            "検索結果の全候補一覧は取得できないため、回答に引用されなかったページはプールに入らない。"
            "対象サイト配下の URL を除外し、正規化 URL で重複を除いた上位 N 件だけを取得する。",
            "- 取得失敗・本文抽出失敗は除外して URL・理由を記録する。"
            "長すぎる本文は `pool.max_chars` で切り詰め、元の文字数と切り詰めの有無を記録する。",
            "- 最適化は optimizer ごとに 1 回だけ、対象 CBX 記事（切り詰め後）に適用する。"
            "評価クエリは最適化に渡さず、全クエリで同じ最適化文書を使う。"
            "`identity` は LLM を呼ばない。",
            *review_limitations,
            "- 回答は固定プールの既存プロンプト（`### Source N:`）で生成し、"
            "回答本文は保存せず、文字数・SHA-256・引用のみを `results.jsonl` に記録する。",
            "- 指標は paper モードで `target_index = 0` の対象記事に対して計算する。"
            "派生指標は評価クエリ単位で `identity` と比較する"
            "（主指標 pawc、副次指標 citation_rate）。"
            "`word_count_impression` の派生指標は `results.jsonl` の "
            "`derived_metrics` を参照。",
            "- サンプル数はクエリ数 × n と少なく、ライブ検索結果は時事・索引更新で変わる。"
            "`identity` の引用率が 0 の場合や差が小さい場合は結論不能として扱う。"
            "対象記事は未公開ページのため、公開後の前後比較（§4.5）とは別物である。",
            f"- {COST_NOTE}",
            "- キャッシュ: LLM 呼び出し（最適化・回答生成）は ``CachedLLMClient`` を使う。"
            "web_search とページ取得はキャッシュしない。"
            "キャッシュファイルは `experiments/` 配下にあり、"
            "取得ページ本文を含むプロンプトが入り得るがコミットしない。",
            f"- 予算: {BUDGET_METHOD}",
            "- 第三者ページの本文はリポジトリにコミットしない"
            "（`experiments/` は `.gitignore` 対象）。"
            "最適化文書は対象記事由来で `optimized_documents/` に保存する。",
            "",
        ]
    )
    return "\n".join(lines)


# --- runner ---------------------------------------------------------------


def run_pool_benchmark(
    config: PoolRunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
    *,
    web_search_client: WebSearchClient | None = None,
    llm: LLMClient | None = None,
    fetcher: PageFetcher | None = None,
    queries: Sequence[QuerySpec] | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> PoolRunOutcome:
    """Run the fixed-pool comparison and write manifest/results/report.

    Args:
        config: :class:`PoolRunnerConfig` or path to a pool runner YAML file.
        web_search_client: Client used instead of constructing
            :class:`OpenAIWebSearchClient` (tests inject a fake).
        llm: LLM client used instead of the provider-selected client. The
            configured cache still wraps it.
        fetcher: Page fetcher used instead of
            :func:`benchmarks.live.article.fetch_article` (tests inject a fake).
        queries: Optional query list replacing the config query subset; target
            URL/site still come from ``queries_path``.
        repo_root: Repository root used for Git/uv.lock environment collection.

    Returns:
        :class:`PoolRunOutcome` with run paths and the serialized manifest.

    Raises:
        Exception: Any measurement error is re-raised after ``manifest.json``
            is written with an ``error`` field and the partial
            ``results.jsonl`` is preserved.
    """
    started_at = datetime.now(UTC)
    started_perf = time.perf_counter()
    resolved = _coerce_config(config)
    environment = collect_environment(repo_root=repo_root)
    query_path = resolve_repo_path(resolved.queries_path)
    query_set = load_query_set(query_path)
    specs = tuple(queries) if queries is not None else select_queries(query_set, resolved.queries)
    if not specs:
        raise ConfigError("queries must contain at least one query")
    try:
        target_url = normalize_url(query_set.target_url)
        target_site = normalize_url(query_set.target_site)
    except ValueError as exc:
        raise ConfigError(f"invalid target_url/target_site in {query_path}: {exc}") from exc
    target_site_host = urlsplit(target_site).hostname
    if target_site_host is None:  # pragma: no cover - normalize_url guarantees a hostname
        raise ConfigError(f"invalid target_site in {query_path}: {query_set.target_site!r}")
    pricing = load_pricing(resolve_repo_path(resolved.pricing_path))

    review_path: Path | None = None
    review_file_sha256: str | None = None
    review_queue: dict[str, Any] | None = None
    review_info: dict[str, Any] | None = None
    if resolved.review_file is not None:
        review_path = resolve_repo_path(resolved.review_file)
        try:
            review_file_sha256 = sha256_file(review_path)
        except OSError as exc:
            raise ConfigError(f"cannot read review_file {review_path}: {exc}") from exc
        review_queue = load_review_queue(review_path)
        review_info = {
            "applied": False,
            "review_file": str(review_path),
            "review_file_sha256": review_file_sha256,
        }

    run_id = new_run_id(started_at)
    run_dir = Path(resolved.experiments_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    results_path = run_dir / RESULTS_FILENAME
    manifest_path = run_dir / MANIFEST_FILENAME
    report_path = run_dir / REPORT_FILENAME
    records: list[dict[str, Any]] = []
    tracker = UsageTracker()
    target_summary: dict[str, Any] | None = None
    budget_info: dict[str, Any] = {
        "budget_usd": resolved.budget_usd,
        "method": BUDGET_METHOD,
        "spent_before_answers_usd": None,
        "projected_answer_cost_usd": None,
        "projected_total_usd": None,
        "enforced": False,
        "skipped_reason": "not_reached",
    }

    def build_manifest(error: str | None) -> dict[str, Any]:
        usage_by_model = tracker.snapshot()
        pool_records = _records_of(records, "pool")
        optimized_records = _records_of(records, "optimized_document")
        evaluated_queries = [record["query"] for record in pool_records if not record["skipped"]]
        skipped_queries = [
            {"query": record["query"], "reason": record["skip_reason"]}
            for record in pool_records
            if record["skipped"]
        ]
        cache_path = resolve_cache_path(resolved)
        token_cost = cost_for_usage(usage_by_model, pricing)
        web_search_cost = _tracker_web_search_cost(tracker, pricing, resolved.model)
        total_cost = (
            None if token_cost is None or web_search_cost is None else token_cost + web_search_cost
        )
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "git_sha": environment["git_sha"],
            "dirty": bool(environment["dirty"]),
            "python_version": str(environment["python_version"]),
            "uv_lock_sha256": environment["uv_lock_sha256"],
            "model": resolved.model,
            "reported_models": sorted(usage_by_model),
            "temperature": resolved.temperature,
            "n": resolved.n,
            "max_tokens": resolved.max_tokens,
            "queries_path": resolved.queries_path,
            "query_count": len(specs),
            "queries": [spec.query for spec in specs],
            "evaluated_query_count": len(evaluated_queries),
            "evaluated_queries": evaluated_queries,
            "skipped_queries": skipped_queries,
            "target_url": target_url,
            "target_site": target_site,
            "target_article": target_summary,
            "dataset_revision": DATASET_REVISION,
            "optimizers": list(resolved.optimizers),
            "optimized_documents": [
                {
                    "optimizer": record["optimizer"],
                    "source_id": record["source_id"],
                    "original_chars": record["original_chars"],
                    "optimized_chars": record["optimized_chars"],
                    "original_sha256": record["original_sha256"],
                    "optimized_sha256": record["optimized_sha256"],
                    "changed": record["changed"],
                    "optimized_text_path": record["optimized_text_path"],
                }
                for record in optimized_records
            ],
            "config": resolved.to_dict(),
            "pool_limits": resolved.pool.to_dict(),
            "review": review_info,
            "metrics_settings": {
                "objective_mode": OBJECTIVE_MODE,
                "pos_index_base": POS_INDEX_BASE,
                "word_count_definition": WORD_COUNT_DEFINITION,
            },
            "cache": {
                "enabled": resolved.cache.enabled,
                "path": str(cache_path) if cache_path is not None else None,
                "web_search_cached": False,
            },
            "budget": dict(budget_info),
            "usage_total": aggregate_usage(usage_by_model),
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
            search_client: WebSearchClient = (
                web_search_client
                if web_search_client is not None
                else _create_web_search_client(resolved)
            )
            tracked_llm = create_llm_client(resolved, override=llm, tracker=tracker)
            page_fetcher = fetcher if fetcher is not None else _default_fetcher(resolved)

            target_article = page_fetcher(target_url)
            target_source = build_target_source(target_article, limits=resolved.pool)
            target_summary = {
                "url": target_source.url,
                "title": target_article.title,
                "h1": target_article.h1,
                "sha256": target_article.sha256,
                "updated_at": (
                    target_article.updated_at.isoformat()
                    if target_article.updated_at is not None
                    else None
                ),
                "fetched_at": target_article.fetched_at.isoformat(),
                "original_chars": target_source.original_chars,
                "stored_chars": target_source.stored_chars,
                "stored_sha256": target_source.sha256,
                "truncated": target_source.truncated,
            }
            target_record = {"type": "target_article", "step": 1, **target_summary}
            writer.write(target_record)
            records.append(target_record)

            pools: dict[str, QueryPool] = {}
            for spec in specs:
                search_started = time.perf_counter()
                search_before = tracker.snapshot()
                answer = search_client.answer(spec.query, model=resolved.model)
                reported_search_model = answer.model or resolved.model
                web_search_calls = answer.web_search_calls
                web_search_calls_source = answer.web_search_calls_source
                if web_search_calls is None and answer.search_queries:
                    web_search_calls = len(answer.search_queries)
                    web_search_calls_source = "search_queries_proxy"
                tracker.record(reported_search_model, answer.usage)
                tracker.record_web_search(
                    reported_search_model,
                    web_search_calls,
                    web_search_calls_source,
                )
                search_wall = time.perf_counter() - search_started
                search_delta = usage_delta(tracker.snapshot(), search_before)
                search_token_cost = cost_for_usage(search_delta, pricing)
                search_web_search_cost = web_search_call_cost(
                    web_search_calls, reported_search_model, pricing
                )
                search_cost = (
                    None
                    if search_token_cost is None or search_web_search_cost is None
                    else search_token_cost + search_web_search_cost
                )
                pool = build_query_pool(
                    query=spec.query,
                    query_source=spec.source,
                    citations=answer.citations,
                    target_source=target_source,
                    target_url=target_url,
                    target_site_host=target_site_host,
                    limits=resolved.pool,
                    fetcher=page_fetcher,
                )
                pools[spec.query] = pool
                pool_record = {
                    "type": "pool",
                    "step": 1,
                    "query": spec.query,
                    "source": spec.source,
                    "item_id": pool.item.item_id if pool.item is not None else None,
                    "citation_count": pool.citation_count,
                    "external_url_count": pool.external_url_count,
                    "competitor_count": len(pool.competitors),
                    "n_sources": len(pool.item.sources) if pool.item is not None else 0,
                    "sources": [pool.target.metadata()]
                    + [competitor.metadata() for competitor in pool.competitors],
                    "exclusions": [exclusion.to_dict() for exclusion in pool.exclusions],
                    "skipped": pool.item is None,
                    "skip_reason": pool.skip_reason,
                    "search_queries": list(answer.search_queries),
                    "web_search_calls": web_search_calls,
                    "web_search_calls_source": web_search_calls_source,
                    "usage": aggregate_usage(search_delta),
                    "web_search_cost_usd": search_web_search_cost,
                    "cost_usd": search_cost,
                    "wall_time_sec": search_wall,
                }
                writer.write(pool_record)
                records.append(pool_record)
                check_budget_after_call(tracker, pricing, resolved.budget_usd)

            evaluated_pools = [pool for pool in pools.values() if pool.item is not None]
            optimized_texts: dict[str, str] = {}
            if evaluated_pools:
                optimizers = create_optimizers(
                    resolved.optimizers,
                    llm=tracked_llm,
                    qi_geo=resolved.qi_geo,
                    diagnostics_dir=run_dir,
                )
                context = make_context(
                    model=resolved.model,
                    temperature=resolved.temperature,
                )
                base_document = optimization_document(target_source)
                optimized_dir = run_dir / OPTIMIZED_DIRNAME
                for optimizer_name in resolved.optimizers:
                    optimizer_started = time.perf_counter()
                    optimizer_before = tracker.snapshot()
                    optimized_document = optimizers[optimizer_name].optimize(base_document, context)
                    final_text = optimized_document.text
                    review_record: dict[str, Any] | None = None
                    if optimizer_name == QI_GEO_OPTIMIZER_NAME and review_path is not None:
                        assert review_queue is not None
                        diag_path = diagnostics_path(run_dir, base_document.source_id)
                        if not diag_path.is_file():
                            raise ReviewError(
                                f"qi_geo diagnostics {diag_path} not found; review_file "
                                "requires qi_geo.diagnostics: true"
                            )
                        diagnostics_document = load_diagnostics_document(diag_path)
                        review_result = apply_approved_edits(
                            diagnostics_document,
                            review_queue,
                            run_id=run_id,
                            base_text=base_document.text,
                            optimized_text=optimized_document.text,
                        )
                        review_record = build_review_record(
                            review_result,
                            review_file=str(review_path),
                            review_file_sha256=review_file_sha256 or "",
                        )
                        final_text = review_result.candidate_text
                        review_info = review_record
                        diag_data = dict(diagnostics_document.data)
                        diag_data["review_applied"] = review_record
                        write_json_atomic(diag_path, diag_data)
                    optimizer_wall = time.perf_counter() - optimizer_started
                    optimizer_delta = usage_delta(tracker.snapshot(), optimizer_before)
                    optimizer_cost = cost_for_usage(optimizer_delta, pricing)
                    optimized_dir.mkdir(parents=True, exist_ok=True)
                    text_path = optimized_dir / f"{optimizer_name}.txt"
                    text_path.write_text(final_text, encoding="utf-8")
                    optimized_record = {
                        "type": "optimized_document",
                        "step": 2,
                        "optimizer": optimizer_name,
                        "source_id": optimized_document.source_id,
                        "original_chars": len(base_document.text),
                        "optimized_chars": len(final_text),
                        "original_sha256": sha256_text(base_document.text),
                        "optimized_sha256": sha256_text(final_text),
                        "changed": final_text != base_document.text,
                        "optimized_text_path": str(text_path.relative_to(run_dir)),
                        "usage": aggregate_usage(optimizer_delta),
                        "cost_usd": optimizer_cost,
                        "wall_time_sec": optimizer_wall,
                    }
                    if review_record is not None:
                        optimized_record["review"] = review_record
                        optimized_record["optimizer_output_chars"] = len(optimized_document.text)
                        optimized_record["optimizer_output_sha256"] = sha256_text(
                            optimized_document.text
                        )
                    writer.write(optimized_record)
                    records.append(optimized_record)
                    optimized_texts[optimizer_name] = final_text
                    check_budget_after_call(tracker, pricing, resolved.budget_usd)

                answer_items: list[tuple[QueryPool, str, BenchItem]] = []
                for pool in evaluated_pools:
                    assert pool.item is not None
                    for optimizer_name in resolved.optimizers:
                        optimized_item = replace_target_source(
                            pool.item, optimized_texts[optimizer_name]
                        )
                        answer_items.append((pool, optimizer_name, optimized_item))

                spent_before_answers = _spent_cost(tracker, pricing)
                projected_answer_cost = project_answer_cost(
                    [item for _, _, item in answer_items],
                    model=resolved.model,
                    pricing=pricing,
                    max_tokens=resolved.max_tokens,
                    n=resolved.n,
                )
                budget_info["spent_before_answers_usd"] = spent_before_answers
                budget_info["projected_answer_cost_usd"] = projected_answer_cost
                if pricing.lookup(resolved.model) is None:
                    budget_info["skipped_reason"] = "no_pricing_for_model"
                elif spent_before_answers is None:
                    budget_info["skipped_reason"] = "no_pricing_for_reported_model"
                elif projected_answer_cost is None:  # pragma: no cover - checked above
                    budget_info["skipped_reason"] = "no_pricing_for_model"
                else:
                    projected_total = spent_before_answers + projected_answer_cost
                    budget_info["projected_total_usd"] = projected_total
                    budget_info["enforced"] = True
                    budget_info["skipped_reason"] = None
                    if projected_total > resolved.budget_usd:
                        raise BudgetExceededError(
                            f"projected cost {projected_total:.6f} USD "
                            f"(spent {spent_before_answers:.6f} + answers "
                            f"{projected_answer_cost:.6f}) exceeds budget_usd "
                            f"{resolved.budget_usd:.6f}"
                        )

                for pool, optimizer_name, item in answer_items:
                    answers_started = time.perf_counter()
                    answers_before = tracker.snapshot()
                    answers = generate_answers(
                        item,
                        llm=tracked_llm,
                        model=resolved.model,
                        n=resolved.n,
                        temperature=resolved.temperature,
                        max_tokens=resolved.max_tokens,
                    )
                    answers_wall = time.perf_counter() - answers_started
                    answers_delta = usage_delta(tracker.snapshot(), answers_before)
                    answers_cost = cost_for_usage(answers_delta, pricing)
                    metrics = evaluate_answers(item, answers)
                    result_record = {
                        "type": "result",
                        "step": 3,
                        "query": pool.query,
                        "source": pool.query_source,
                        "item_id": item.item_id,
                        "optimizer": optimizer_name,
                        "target_index": item.target_index,
                        "n_sources": len(item.sources),
                        "competitor_count": len(item.sources) - 1,
                        "metrics": metrics,
                        "answers": [
                            _serialize_answer(answer, len(item.sources)) for answer in answers
                        ],
                        "reported_models": sorted({answer.model for answer in answers}),
                        "usage": aggregate_usage(answers_delta),
                        "cost_usd": answers_cost,
                        "wall_time_sec": answers_wall,
                    }
                    writer.write(result_record)
                    records.append(result_record)
                    check_budget_after_call(tracker, pricing, resolved.budget_usd)

                evaluated_queries = [pool.query for pool in evaluated_pools]
                result_index = {
                    (record["query"], record["optimizer"]): record
                    for record in _records_of(records, "result")
                }
                for optimizer_name in resolved.optimizers:
                    for metric in NUMERIC_METRICS:
                        baseline_values = [
                            _metric_value(
                                result_index[(query, BASELINE_OPTIMIZER)]["metrics"], metric
                            )
                            for query in evaluated_queries
                            if (query, BASELINE_OPTIMIZER) in result_index
                        ]
                        optimized_values = [
                            _metric_value(result_index[(query, optimizer_name)]["metrics"], metric)
                            for query in evaluated_queries
                            if (query, optimizer_name) in result_index
                        ]
                        if baseline_values and len(baseline_values) == len(optimized_values):
                            values: dict[str, float | None] = {
                                "mean_gain": mean_gain(baseline_values, optimized_values),
                                "win_tie_rate": win_tie_rate(baseline_values, optimized_values),
                                "worst_case_performance": worst_case_performance(
                                    baseline_values, optimized_values
                                ),
                                "downside_risk": downside_risk(baseline_values, optimized_values),
                            }
                        else:
                            values = {
                                "mean_gain": None,
                                "win_tie_rate": None,
                                "worst_case_performance": None,
                                "downside_risk": None,
                            }
                        derived_record = {
                            "type": "derived_metrics",
                            "step": 4,
                            "baseline": BASELINE_OPTIMIZER,
                            "optimizer": optimizer_name,
                            "metric": metric,
                            "query_count": len(baseline_values),
                            "values": values,
                        }
                        writer.write(derived_record)
                        records.append(derived_record)
            else:
                evaluated_queries = []

            total_usage_map = tracker.snapshot()
            total_token_cost = cost_for_usage(total_usage_map, pricing)
            total_web_search_cost = _tracker_web_search_cost(tracker, pricing, resolved.model)
            total_summary_cost = (
                None
                if total_token_cost is None or total_web_search_cost is None
                else total_token_cost + total_web_search_cost
            )
            summary_record = {
                "type": "summary",
                "step": 5,
                "run_id": run_id,
                "query_count": len(specs),
                "evaluated_query_count": len(evaluated_queries),
                "skipped_query_count": len(specs) - len(evaluated_queries),
                "optimizers": list(resolved.optimizers),
                "usage_total": aggregate_usage(total_usage_map),
                "web_search_calls": tracker.web_search_calls(),
                "web_search_calls_source": tracker.web_search_calls_source(),
                "web_search_cost_usd": total_web_search_cost,
                "cost_usd": total_summary_cost,
                "wall_time_sec": time.perf_counter() - started_perf,
            }
            writer.write(summary_record)
            records.append(summary_record)
        manifest = build_manifest(error=None)
        report_path.write_text(build_report(manifest, records), encoding="utf-8")
    except BaseException as exc:
        write_json_atomic(manifest_path, build_manifest(error=format_error(exc)))
        raise

    write_json_atomic(manifest_path, manifest)
    return PoolRunOutcome(
        run_id=run_id,
        run_dir=run_dir,
        manifest_path=manifest_path,
        results_path=results_path,
        report_path=report_path,
        manifest=manifest,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the fixed-pool GEO comparison on the CBX article (issue #4)."
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"pool runner configuration YAML (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the configuration and queries without calling the API",
    )
    return parser


def _dry_run(config_path: str) -> int:
    config = load_config(config_path)
    query_set = load_query_set(resolve_repo_path(config.queries_path))
    specs = select_queries(query_set, config.queries)
    target_url = normalize_url(query_set.target_url)
    target_site = normalize_url(query_set.target_site)
    print(
        f"dry_run=true model={config.model} queries_path={config.queries_path} "
        f"queries={len(specs)} optimizers={','.join(config.optimizers)} n={config.n} "
        f"max_competitors={config.pool.max_competitors} max_chars={config.pool.max_chars} "
        f"qi_geo_max_gaps={config.qi_geo.config.max_gaps} "
        f"qi_geo_diagnostics={str(config.qi_geo.diagnostics).lower()} "
        f"review_file={config.review_file or '(none)'} "
        f"budget_usd={config.budget_usd:g} target_url={target_url} target_site={target_site}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/pool_runner.py --config ...``."""
    args = build_parser().parse_args(argv)
    try:
        if args.dry_run:
            return _dry_run(args.config)
        outcome = run_pool_benchmark(args.config)
    except Exception as exc:
        print(f"pool runner error: {format_error(exc)}", file=sys.stderr)
        return 1
    print(
        f"run_id={outcome.run_id} manifest={outcome.manifest_path} "
        f"results={outcome.results_path} report={outcome.report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
