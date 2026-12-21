"""QI-GEO H1 pilot: optimize the CBX article once and evaluate coverage.

This script implements ``docs/live-validation-protocol.md`` §9.5.1 (H1,
"query-free intent inference") for the CBX article (issue #11):

1. Fetch the target article with :func:`benchmarks.live.article.fetch_article`
   (full extracted body, 20,181 characters at the time of writing) and record
   ``Article.sha256``, ``updated_at`` and ``fetched_at``.
2. Build a query-free :class:`~qigeo.optimizers.Document` from the article and
   run :class:`~qigeo.optimizers.QiGeoOptimizer` stages 01-08 exactly once.
   Evaluation queries are loaded only to obtain the target URL and are never
   passed to the optimizer or included in its prompts.
3. Read the written diagnostics (``experiments/<run_id>/qi_geo/<source>.json``)
   for stages 01-07 (top ranked gaps, expansion terms, relations) and the
   stage 08 edits (applied/discarded reasons, diffs, ``review_required``).
4. Evaluate the configured query set (``configs/live-cbx-queries.yaml`` by
   default; ``--queries`` can switch e.g. to the H3 paraphrase set
   ``configs/live-cbx-paraphrases.yaml``) for three candidate conditions: the
   QI-GEO candidate set (top ``max_gaps`` gaps), the
   full heading baseline (article ``h2``-``h6`` headings plus JSON-LD FAQ
   questions), and a fair same-count heading baseline (the first ``len(gaps)``
   heading/FAQ candidates in document order). The pre-registered H1 verdict
   still compares QI-GEO against the full heading baseline (§9.5.1); the
   same-count comparison is reported alongside it (issue #15).

   - deterministic auxiliary metric: character bigram Jaccard between the
     query and candidate texts;
   - rubric-based LLM judgment with the same blind prompt for every condition
     (query source and the H1 hypothesis are not shown; ``covered`` and
     ``reason`` are returned as JSON; judge model and temperature are
     recorded);
   - gap validity judgment (grounded in the document/relations, no invented
     facts) for the top gaps.

5. Write ``manifest.json``, ``results.jsonl``, ``report.md`` and
   ``optimized_document.txt`` under ``<experiments_dir>/<run_id>/`` (ignored by
   Git; article text and diagnostics are never committed).

When the optional top-level ``review_file`` key points to a review YAML from
``benchmarks/live/qi_geo_review.py export`` (issue #32), the approved additions
are applied to the optimized document through
:func:`benchmarks.live.qi_geo_review.apply_approved_edits` before
``optimized_document.txt`` is written; the H1 coverage/validity evaluation
still uses the stage 01-07 gaps and is unchanged. Structural mismatches
(source_id, anchor, block hash/excerpt, base or optimized text) abort the run;
guardrail-blocked approvals are skipped and recorded in ``manifest.json`` /
``results.jsonl`` (``review``) and the diagnostics (``review_applied``).

The H1 thresholds are the pre-registered ones of §9.5.1: coverage >= 50% and at
least +20 percentage points over the heading baseline, plus validity >= 70%.
When any criterion fails the result is recorded as not supported; the
thresholds are constants and are not adjusted after seeing results. LLM
judgment is provisional; two independent human raters are still required.

Costs use :func:`benchmarks.metrics.cost.execution_cost` with
``configs/pricing.yaml``. Before any LLM call the script projects the whole
run conservatively (1 prompt character = 1 token, single attempt) and aborts
with :class:`~benchmarks.live._common.BudgetExceededError` when the projection
exceeds ``budget_usd``; observed cost is also checked after every billable
provider call. LLM calls go through :class:`~qigeo.llm.cache.CachedLLMClient`
so reruns reuse identical requests.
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
import os
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from benchmarks.live._common import (
    BudgetExceededError,
    ConfigError,
    JsonlWriter,
    TrackingLLMClient,
    UsageTracker,
    aggregate_usage,
    as_bool,
    as_int,
    as_number,
    as_optional_str,
    as_str,
    check_budget_after_call,
    cost_for_usage,
    estimate_call_cost,
    format_cost,
    format_error,
    format_optional_float,
    format_rate,
    mean,
    new_run_id,
    provider_name,
    reject_unknown,
    resolve_repo_path,
    section,
    sha256_text,
    usage_delta,
    write_json_atomic,
)
from benchmarks.live.article import Article, fetch_article
from benchmarks.live.pool import PoolLimits, build_target_source, optimization_document
from benchmarks.live.qi_geo_review import (
    apply_approved_edits,
    build_review_record,
    load_diagnostics_document,
    load_review_queue,
)
from benchmarks.live.queries import (
    SOURCE_GSC,
    SOURCE_PARAPHRASE,
    QuerySpec,
    load_query_set,
)
from benchmarks.metrics import load_pricing
from benchmarks.metrics.cost import PricingTable
from benchmarks.qi_geo_config import (
    QiGeoSection,
    QiGeoSectionError,
    parse_qi_geo_section,
)
from qigeo.llm import (
    CachedLLMClient,
    FakeLLMClient,
    LLMClient,
    LLMResponse,
    OpenAICompatibleClient,
)
from qigeo.llm.openai_client import DEFAULT_MAX_TOKENS_PARAM, SUPPORTED_MAX_TOKENS_PARAMS
from qigeo.manifest import collect_environment, sha256_file
from qigeo.optimizers import get_optimizer, make_context
from qigeo.optimizers.qi_geo import (
    QiGeoConfig,
    diagnostics_path,
)
from qigeo.optimizers.qi_geo._common import normalize_term, parse_json_response
from qigeo.optimizers.qi_geo.chunks import chunk_text
from qigeo.urls import normalize_url

DEFAULT_CONFIG_PATH = "configs/live-cbx-qi-geo-h1.yaml"
DEFAULT_QUERIES_PATH = "configs/live-cbx-queries.yaml"
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_PRICING_PATH = "configs/pricing.yaml"
DEFAULT_BUDGET_USD = 1.0
DEFAULT_TIMEOUT_SEC = 180.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_JUDGE_TEMPERATURE = 0.0
DEFAULT_JUDGE_MAX_TOKENS = 512
PROVIDER_OPENAI_COMPATIBLE = "openai_compatible"
PROVIDER_FAKE = "fake"
SUPPORTED_LLM_PROVIDERS = frozenset({PROVIDER_OPENAI_COMPATIBLE, PROVIDER_FAKE})

CONDITION_QI_GEO = "qi_geo"
CONDITION_HEADINGS = "headings"
CONDITION_HEADINGS_SAME_COUNT = "headings_same_count"
CONDITIONS: tuple[str, ...] = (
    CONDITION_QI_GEO,
    CONDITION_HEADINGS,
    CONDITION_HEADINGS_SAME_COUNT,
)

H1_MIN_COVERAGE = 0.5
H1_MIN_IMPROVEMENT_PT = 20.0
H1_MIN_VALIDITY = 0.7

MANIFEST_FILENAME = "manifest.json"
RESULTS_FILENAME = "results.jsonl"
REPORT_FILENAME = "report.md"
OPTIMIZED_DOCUMENT_FILENAME = "optimized_document.txt"

# Conservative projection constants (1 prompt character = 1 token).
PROMPT_OVERHEAD_CHARS = 2000
JUDGE_COVERAGE_OVERHEAD_CHARS = 3000
GAP_TEXT_BOUND_CHARS = 600
VALIDITY_OVERHEAD_CHARS = 3000

COST_NOTE = (
    "費用は configs/pricing.yaml のトークン単価のみで計算している。"
    "API の再試行やページ取得の通信費は含まない。"
)
BUDGET_METHOD = (
    "LLM 呼び出しの前に、QI-GEO の段階 02〜08 と H1 判定（クエリ × 2 条件 + 妥当性）の"
    "プロンプト文字数を 1 文字 = 1 トークンと上限側に見積もり、単価表から総費用を計算して"
    "budget_usd と比較する。実測費用もプロバイダ呼び出しごとに累積し、超えたら中止する。"
    "pricing に単価が無いモデルでは見積もりと判定を行わない。"
)
MANUAL_JUDGMENT = {
    "required_raters": 2,
    "status": "pending",
    "note": "§9.5.1 の人手 2 名による独立判定は issue #11 では実施していない。"
    "LLM 判定は暫定であり、人手判定との一致確認が必要。",
}

COVERAGE_RUBRIC = (
    "A search query is covered by a candidate topic when at least one candidate clearly "
    "addresses the same user intent, question, or concern as the query. Sharing a keyword "
    "alone is not enough, and the candidate does not need to use the query's exact wording. "
    "If the intent would require information that no candidate topic addresses, the query "
    "is not covered."
)
COVERAGE_SYSTEM_PROMPT = (
    "You judge whether candidate topics cover the intent of a search query. Apply the rubric "
    "strictly. Return only valid JSON as requested by the user."
)
VALIDITY_RUBRIC = (
    "A candidate gap is grounded when its concept, explanation, and rationale are supported "
    "by the supplied document or the listed supporting entities and blocks, and it does not "
    "assert facts, numbers, citations, or claims that are absent from the document. A "
    "plausible or useful suggestion that is not supported by the document is not grounded."
)
VALIDITY_SYSTEM_PROMPT = (
    "You judge whether a proposed informational gap is grounded in a document. Apply the "
    "rubric strictly. Return only valid JSON as requested by the user."
)

_TOP_LEVEL_KEYS = frozenset(
    {
        "model",
        "temperature",
        "qi_geo",
        "llm",
        "judge",
        "queries_path",
        "pricing_path",
        "experiments_dir",
        "cache",
        "budget_usd",
        "review_file",
    }
)
_LLM_KEYS = frozenset({"provider", "base_url", "timeout_sec", "max_attempts", "max_tokens_param"})
_JUDGE_KEYS = frozenset({"model", "temperature", "max_tokens"})
_CACHE_KEYS = frozenset({"enabled", "path"})

_WHITESPACE_RE = re.compile(r"\s+")

PageFetcher = Callable[[str], Article]


@dataclass(frozen=True)
class H1LLMConfig:
    """LLM client settings for QI-GEO optimization and LLM judging."""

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
class H1JudgeConfig:
    """Judge model settings recorded in the manifest and report."""

    model: str
    temperature: float
    max_tokens: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }


@dataclass(frozen=True)
class H1CacheConfig:
    """LLM JSONL cache settings (same shape as the other live runners)."""

    enabled: bool
    path: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "path": self.path}


@dataclass(frozen=True)
class H1Config:
    """Validated configuration for the H1 pilot."""

    model: str
    temperature: float
    qi_geo: QiGeoSection
    llm: H1LLMConfig
    judge: H1JudgeConfig
    queries_path: str
    pricing_path: str
    experiments_dir: str
    cache: H1CacheConfig
    budget_usd: float
    review_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the effective configuration as JSON-compatible data."""
        return {
            "model": self.model,
            "temperature": self.temperature,
            "qi_geo": self.qi_geo.to_dict(),
            "llm": self.llm.to_dict(),
            "judge": self.judge.to_dict(),
            "queries_path": self.queries_path,
            "pricing_path": self.pricing_path,
            "experiments_dir": self.experiments_dir,
            "cache": self.cache.to_dict(),
            "budget_usd": self.budget_usd,
            "review_file": self.review_file,
        }


@dataclass(frozen=True)
class Candidate:
    """One candidate topic shown to the coverage judge and bigram metric."""

    candidate_id: str
    kind: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"candidate_id": self.candidate_id, "kind": self.kind, "text": self.text}


@dataclass(frozen=True)
class GapCandidate:
    """One selected stage 07 gap with its supporting evidence."""

    rank: int
    concept: str
    explanation: str
    rationale: str
    anchor_id: str
    score: float
    confidence: float
    support_entities: tuple[str, ...]
    support_blocks: tuple[str, ...]
    relation_importance: float
    convergence: int
    matched_expansion_terms: tuple[str, ...] = ()

    @property
    def candidate_id(self) -> str:
        return f"gap-{self.rank}"

    @property
    def text(self) -> str:
        return f"{self.concept} | {self.explanation} | {self.rationale}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "rank": self.rank,
            "concept": self.concept,
            "explanation": self.explanation,
            "rationale": self.rationale,
            "anchor_id": self.anchor_id,
            "score": self.score,
            "confidence": self.confidence,
            "support_entities": list(self.support_entities),
            "support_blocks": list(self.support_blocks),
            "relation_importance": self.relation_importance,
            "convergence": self.convergence,
            "matched_expansion_terms": list(self.matched_expansion_terms),
        }


@dataclass(frozen=True)
class H1RunOutcome:
    """Paths and manifest of a completed H1 pilot run."""

    run_id: str
    run_dir: Path
    manifest_path: Path
    results_path: Path
    report_path: Path
    manifest: dict[str, Any]


# --- configuration ---------------------------------------------------------


def parse_config(data: Any) -> H1Config:
    """Validate a parsed YAML mapping and return an :class:`H1Config`."""
    if not isinstance(data, Mapping):
        raise ConfigError("config must be a YAML mapping")
    reject_unknown(data, _TOP_LEVEL_KEYS, "config")

    model = as_str(data.get("model"), "model")
    temperature = as_number(data.get("temperature", 0.7), "temperature", minimum=0.0)

    llm_raw = section(data, "llm", _LLM_KEYS)
    llm_provider = as_str(llm_raw.get("provider", PROVIDER_OPENAI_COMPATIBLE), "llm.provider")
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
    llm = H1LLMConfig(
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

    judge_raw = section(data, "judge", _JUDGE_KEYS)
    judge = H1JudgeConfig(
        model=as_str(judge_raw.get("model", model), "judge.model"),
        temperature=as_number(
            judge_raw.get("temperature", DEFAULT_JUDGE_TEMPERATURE),
            "judge.temperature",
            minimum=0.0,
        ),
        max_tokens=as_int(
            judge_raw.get("max_tokens", DEFAULT_JUDGE_MAX_TOKENS),
            "judge.max_tokens",
            minimum=1,
        ),
    )

    cache_raw = section(data, "cache", _CACHE_KEYS)
    cache = H1CacheConfig(
        enabled=as_bool(cache_raw.get("enabled", True), "cache.enabled"),
        path=as_optional_str(cache_raw.get("path"), "cache.path"),
    )

    try:
        qi_geo = parse_qi_geo_section(data.get("qi_geo"))
    except QiGeoSectionError as exc:
        raise ConfigError(str(exc)) from exc
    if not qi_geo.diagnostics:
        raise ConfigError(
            "qi_geo.diagnostics must be true for the H1 runner: stage 01-07 diagnostics "
            "are the evaluated output"
        )

    return H1Config(
        model=model,
        temperature=temperature,
        qi_geo=qi_geo,
        llm=llm,
        judge=judge,
        queries_path=as_str(data.get("queries_path", DEFAULT_QUERIES_PATH), "queries_path"),
        pricing_path=as_str(data.get("pricing_path", DEFAULT_PRICING_PATH), "pricing_path"),
        experiments_dir=as_str(
            data.get("experiments_dir", DEFAULT_EXPERIMENTS_DIR), "experiments_dir"
        ),
        cache=cache,
        budget_usd=as_number(
            data.get("budget_usd", DEFAULT_BUDGET_USD),
            "budget_usd",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        review_file=as_optional_str(data.get("review_file"), "review_file"),
    )


def load_config(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> H1Config:
    """Load and validate an H1 pilot configuration YAML file."""
    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_config(raw)


def _coerce_config(
    config: H1Config | Mapping[str, Any] | str | os.PathLike[str],
) -> H1Config:
    if isinstance(config, H1Config):
        return config
    if isinstance(config, Mapping):
        return parse_config(config)
    return load_config(config)


def resolve_cache_path(config: H1Config) -> Path | None:
    """Return the LLM cache path for *config*, or ``None`` if disabled."""
    if not config.cache.enabled:
        return None
    if config.cache.path is not None:
        return Path(config.cache.path)
    return Path(config.experiments_dir) / ".cache" / "llm_cache.jsonl"


# --- LLM client and budget -------------------------------------------------


class _BudgetGuardLLMClient:
    """Check observed provider cost after every actual LLM response."""

    def __init__(
        self,
        client: LLMClient,
        tracker: UsageTracker,
        pricing: PricingTable,
        budget_usd: float,
    ) -> None:
        self._client = client
        self._tracker = tracker
        self._pricing = pricing
        self._budget_usd = budget_usd
        self.provider = provider_name(client)

    def complete(
        self,
        *,
        prompt: str,
        system: str | None = None,
        model: str,
        temperature: float,
        n: int,
        max_tokens: int,
    ) -> LLMResponse:
        response = self._client.complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )
        check_budget_after_call(self._tracker, self._pricing, self._budget_usd)
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def _create_provider_client(
    llm_config: H1LLMConfig, *, override: LLMClient | None = None
) -> LLMClient:
    if override is not None:
        return override
    if llm_config.provider == PROVIDER_FAKE:
        return FakeLLMClient()
    if llm_config.provider == PROVIDER_OPENAI_COMPATIBLE:
        return OpenAICompatibleClient(
            base_url=llm_config.base_url,
            timeout=llm_config.timeout_sec,
            max_attempts=llm_config.max_attempts,
            max_tokens_param=llm_config.max_tokens_param,
        )
    raise ConfigError(f"unsupported llm.provider {llm_config.provider!r}")


def create_llm_client(
    config: H1Config,
    *,
    override: LLMClient | None = None,
    tracker: UsageTracker | None = None,
    pricing: PricingTable | None = None,
) -> LLMClient:
    """Create the layered LLM client ``CachedLLMClient(BudgetGuard(Tracking(provider)))``.

    Only actual provider calls reach :class:`UsageTracker` (and therefore cost
    accounting); cache hits bypass both the provider and the budget guard.
    """
    client: LLMClient = _create_provider_client(config.llm, override=override)
    if tracker is not None:
        client = TrackingLLMClient(client, tracker)
        if pricing is not None:
            client = _BudgetGuardLLMClient(client, tracker, pricing, config.budget_usd)
    cache_path = resolve_cache_path(config)
    if cache_path is None:
        return client
    return CachedLLMClient(client, cache_path)


def project_run_cost(
    article_text: str,
    *,
    qi_geo: QiGeoConfig,
    model: str,
    judge_model: str,
    judge_max_tokens: int,
    query_count: int,
    heading_chars: int,
    pricing: PricingTable,
) -> float | None:
    """Return a conservative single-attempt USD projection for the whole H1 run.

    1 prompt character is treated as 1 token (an upper bound for Japanese text),
    prompts for later stages are bounded from the article length, and each
    maximum stage call count (2 per chunk, mapping/expansion, chunked gaps, edits
    plus claim checks) is included along with three coverage conditions per
    query (QI-GEO, all headings, same-count headings). Retries and cache misses
    beyond one attempt are not projected; :func:`check_budget_after_call`
    enforces the budget on observed usage after every provider call.
    """
    if pricing.lookup(model) is None or pricing.lookup(judge_model) is None:
        return None
    chars = len(article_text)
    chunks = (
        len(
            chunk_text(
                article_text,
                chunk_chars=qi_geo.chunk_chars,
                chunk_overlap_chars=qi_geo.chunk_overlap_chars,
            )
        )
        if article_text
        else 0
    )
    chunk_bound = min(qi_geo.chunk_chars, max(chars, 1))
    optimizer_prompt_chars = (
        2 * chunks * (chunk_bound + PROMPT_OVERHEAD_CHARS)
        + 2 * (2 * chars + PROMPT_OVERHEAD_CHARS)
        + chunks * (chunk_bound + 2 * chars + PROMPT_OVERHEAD_CHARS)
        + qi_geo.max_edits * (chars + PROMPT_OVERHEAD_CHARS)
        + qi_geo.max_edits * (2 * chars + PROMPT_OVERHEAD_CHARS)
    )
    optimizer_calls = 2 * chunks + 2 + chunks + 2 * qi_geo.max_edits
    gap_bound = qi_geo.max_gaps * GAP_TEXT_BOUND_CHARS
    coverage_prompt_chars = query_count * (
        (JUDGE_COVERAGE_OVERHEAD_CHARS + gap_bound)
        + 2 * (JUDGE_COVERAGE_OVERHEAD_CHARS + heading_chars)
    )
    validity_prompt_chars = qi_geo.max_gaps * (chars + VALIDITY_OVERHEAD_CHARS)
    judge_calls = 3 * query_count + qi_geo.max_gaps
    optimizer_estimate = estimate_call_cost(
        prompt_chars=optimizer_prompt_chars,
        completion_tokens=optimizer_calls * qi_geo.max_tokens_per_call,
        model=model,
        pricing=pricing,
    )
    judge_estimate = estimate_call_cost(
        prompt_chars=coverage_prompt_chars + validity_prompt_chars,
        completion_tokens=judge_calls * judge_max_tokens,
        model=judge_model,
        pricing=pricing,
    )
    if optimizer_estimate is None or judge_estimate is None:
        return None
    return optimizer_estimate + judge_estimate


# --- deterministic helpers -------------------------------------------------


def _normalize_text(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def char_bigrams(text: str) -> frozenset[str]:
    """Return normalized character bigrams of *text* (English/Japanese agnostic)."""
    normalized = _WHITESPACE_RE.sub("", unicodedata.normalize("NFKC", text).casefold())
    if not normalized:
        return frozenset()
    if len(normalized) == 1:
        return frozenset({normalized})
    return frozenset(normalized[index : index + 2] for index in range(len(normalized) - 1))


def bigram_jaccard(query: str, candidate_text: str) -> float:
    """Return the character bigram Jaccard similarity between two texts."""
    left = char_bigrams(query)
    right = char_bigrams(candidate_text)
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def max_bigram_jaccard(query: str, candidate_texts: Sequence[str]) -> float:
    """Return the best bigram Jaccard score across *candidate_texts*."""
    return max((bigram_jaccard(query, text) for text in candidate_texts), default=0.0)


def heading_candidates(article: Article) -> tuple[Candidate, ...]:
    """Build the heading baseline from article headings and FAQ questions."""
    candidates: list[Candidate] = []
    seen: set[str] = set()
    counters = {"heading": 0, "faq": 0}
    for kind, texts in (("heading", article.headings), ("faq", article.faq_questions)):
        for raw_text in texts:
            text = _normalize_text(raw_text)
            key = text.casefold()
            if not text or key in seen:
                continue
            seen.add(key)
            counters[kind] += 1
            candidates.append(
                Candidate(candidate_id=f"{kind}-{counters[kind]}", kind=kind, text=text)
            )
    return tuple(candidates)


def heading_candidates_same_count(
    baseline: Sequence[Candidate], count: int
) -> tuple[Candidate, ...]:
    """Return the first *count* baseline candidates in document order (issue #15).

    The heading baseline contains every heading/FAQ candidate (50 for the CBX
    article) while QI-GEO contributes at most ``max_gaps`` (5) gaps, so this
    deterministic subset gives an additional same-count comparison.
    """
    if count <= 0:
        return ()
    return tuple(baseline[:count])


def selected_gap_candidates(diagnostics: Mapping[str, Any]) -> tuple[GapCandidate, ...]:
    """Extract the selected top gaps from written stage 07 diagnostics."""
    ranking = diagnostics.get("ranking") or {}
    ranked = ranking.get("ranked_gaps") or []
    expansion = diagnostics.get("expansion") or {}
    expansion_terms = expansion.get("terms") or []
    terms_by_concept: dict[str, list[str]] = {}
    for term in expansion_terms:
        if not isinstance(term, Mapping):
            continue
        concept = term.get("concept")
        if not isinstance(concept, str) or not concept.strip():
            continue
        terms_by_concept.setdefault(normalize_term(concept), []).append(concept.strip())

    gaps: list[GapCandidate] = []
    for entry in ranked:
        if not isinstance(entry, Mapping) or entry.get("selected") is not True:
            continue
        gap = entry.get("gap") or {}
        if not isinstance(gap, Mapping):
            continue
        concept = str(gap.get("concept") or "").strip()
        explanation = str(gap.get("explanation") or "").strip()
        rationale = str(gap.get("rationale") or "").strip()
        anchor_id = str(gap.get("anchor_id") or "").strip()
        if not concept or not anchor_id:
            continue
        rank_value = entry.get("rank")
        rank = rank_value if isinstance(rank_value, int) and rank_value > 0 else len(gaps) + 1
        gaps.append(
            GapCandidate(
                rank=rank,
                concept=concept,
                explanation=explanation,
                rationale=rationale,
                anchor_id=anchor_id,
                score=float(entry.get("score") or 0.0),
                confidence=float(entry.get("confidence") or gap.get("confidence") or 0.0),
                support_entities=tuple(str(value) for value in entry.get("support_entities") or []),
                support_blocks=tuple(str(value) for value in entry.get("support_blocks") or []),
                relation_importance=float(entry.get("relation_importance") or 0.0),
                convergence=int(entry.get("convergence") or 0),
                matched_expansion_terms=tuple(terms_by_concept.get(normalize_term(concept), [])),
            )
        )
    gaps.sort(key=lambda gap: gap.rank)
    return tuple(gaps)


def summarize_edits(diagnostics: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize stage 08 attempts, discard reasons, and review flags."""
    edits = diagnostics.get("edits") or {}
    attempts = [attempt for attempt in edits.get("attempts") or [] if isinstance(attempt, Mapping)]
    applied = [attempt for attempt in attempts if attempt.get("status") == "applied"]
    discarded = [attempt for attempt in attempts if attempt.get("status") != "applied"]
    reasons = Counter(str(attempt.get("reason") or "unknown") for attempt in discarded)
    return {
        "attempt_count": len(attempts),
        "applied_count": len(applied),
        "discarded_count": len(discarded),
        "discard_reason_counts": dict(sorted(reasons.items())),
        "edited_anchor_ids": list(edits.get("edited_anchor_ids") or []),
        "review_required_anchor_ids": list(edits.get("review_required_anchor_ids") or []),
        "review_required_attempt_count": sum(
            1 for attempt in attempts if attempt.get("review_required") is True
        ),
        "has_valid_edits": bool(edits.get("has_valid_edits")),
    }


# --- judge prompts and evaluation -----------------------------------------


def build_coverage_prompt(query: str, candidate_texts: Sequence[str]) -> str:
    """Return the blind coverage-judge prompt (no source or hypothesis shown)."""
    lines = [
        "Rubric:",
        COVERAGE_RUBRIC,
        "",
        "Search query:",
        query,
        "",
        "Candidate topics:",
    ]
    if not candidate_texts:
        lines.append("- (none)")
    for index, text in enumerate(candidate_texts, start=1):
        lines.append(f"{index}. {text}")
    lines.extend(
        [
            "",
            "Return only a JSON object with this shape:",
            '{"covered": true, "reason": "short explanation"}',
        ]
    )
    return "\n".join(lines) + "\n"


def build_validity_prompt(gap: GapCandidate, document_text: str) -> str:
    """Return the groundedness-judge prompt for one selected gap."""
    lines = [
        "Rubric:",
        VALIDITY_RUBRIC,
        "",
        "Candidate gap:",
        f"Concept: {gap.concept}",
        f"Explanation: {gap.explanation}",
        f"Rationale: {gap.rationale}",
        f"Anchor block: {gap.anchor_id}",
        f"Supporting entities: {', '.join(gap.support_entities) or '(none)'}",
        f"Supporting blocks: {', '.join(gap.support_blocks) or '(none)'}",
        f"Matched expansion concepts: {', '.join(gap.matched_expansion_terms) or '(none)'}",
        "",
        "Document:",
        "--- BEGIN DOCUMENT ---",
        document_text,
        "--- END DOCUMENT ---",
        "",
        "Return only a JSON object with this shape:",
        '{"grounded": true, "reason": "short explanation"}',
    ]
    return "\n".join(lines) + "\n"


def _parse_judge_payload(
    raw_text: str, *, field: str
) -> tuple[bool | None, str | None, str | None]:
    payload, error_code, detail = parse_json_response(raw_text)
    if error_code is not None:
        return None, None, error_code if detail is None else f"{error_code}: {detail}"
    if not isinstance(payload, dict):
        return None, None, "invalid_payload: response must be a JSON object"
    value = payload.get(field)
    if not isinstance(value, bool):
        return None, None, f"invalid_payload: {field} must be a boolean"
    reason_value = payload.get("reason")
    reason = (
        reason_value.strip() if isinstance(reason_value, str) and reason_value.strip() else None
    )
    return value, reason, None


def _judge_verdict(
    client: LLMClient,
    *,
    prompt: str,
    system: str,
    field: str,
    config: H1Config,
) -> tuple[bool | None, str | None, int, str | None]:
    """Run one rubric judgment with one retry on invalid output.

    Returns ``(verdict, reason, attempts, error)``. Judge failures do not abort
    the run; the record keeps ``verdict=None`` and the error code.
    """
    attempts = 0
    last_error: str | None = None
    for _ in range(2):
        attempts += 1
        try:
            response = client.complete(
                prompt=prompt,
                system=system,
                model=config.judge.model,
                temperature=config.judge.temperature,
                n=1,
                max_tokens=config.judge.max_tokens,
            )
        except Exception as exc:  # noqa: BLE001 - judge failures are recorded, not fatal
            last_error = f"llm_error: {type(exc).__name__}: {exc}"
            continue
        raw_text = response.texts[0] if response.texts else ""
        verdict, reason, error = _parse_judge_payload(raw_text, field=field)
        if error is None:
            return verdict, reason, attempts, None
        last_error = error
    return None, None, attempts, last_error


def _judge_with_accounting(
    client: LLMClient,
    *,
    prompt: str,
    system: str,
    field: str,
    config: H1Config,
    tracker: UsageTracker,
    pricing: PricingTable,
) -> tuple[bool | None, str | None, int, str | None, dict[str, int], float | None]:
    before = tracker.snapshot()
    verdict, reason, attempts, error = _judge_verdict(
        client,
        prompt=prompt,
        system=system,
        field=field,
        config=config,
    )
    delta = usage_delta(tracker.snapshot(), before)
    return (
        verdict,
        reason,
        attempts,
        error,
        aggregate_usage(delta),
        cost_for_usage(delta, pricing),
    )


def evaluate_coverage(
    specs: Sequence[QuerySpec],
    candidates_by_condition: Mapping[str, tuple[Candidate, ...]],
    *,
    client: LLMClient,
    config: H1Config,
    tracker: UsageTracker,
    pricing: PricingTable,
) -> list[dict[str, Any]]:
    """Evaluate query-intent coverage for every query and each condition."""
    records: list[dict[str, Any]] = []
    for spec in specs:
        for condition in CONDITIONS:
            candidates = candidates_by_condition.get(condition, ())
            texts = [candidate.text for candidate in candidates]
            jaccard = round(max_bigram_jaccard(spec.query, texts), 6)
            if not texts:
                records.append(
                    {
                        "type": "coverage",
                        "query": spec.query,
                        "source": spec.source,
                        "condition": condition,
                        "covered": False,
                        "reason": None,
                        "error": "no_candidates",
                        "judge_attempts": 0,
                        "candidate_count": 0,
                        "jaccard_max": jaccard,
                        "usage": {
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                            "total_tokens": 0,
                        },
                        "cost_usd": 0.0,
                    }
                )
                continue
            prompt = build_coverage_prompt(spec.query, texts)
            verdict, reason, attempts, error, usage, cost = _judge_with_accounting(
                client,
                prompt=prompt,
                system=COVERAGE_SYSTEM_PROMPT,
                field="covered",
                config=config,
                tracker=tracker,
                pricing=pricing,
            )
            records.append(
                {
                    "type": "coverage",
                    "query": spec.query,
                    "source": spec.source,
                    "condition": condition,
                    "covered": verdict,
                    "reason": reason,
                    "error": error,
                    "judge_attempts": attempts,
                    "candidate_count": len(candidates),
                    "jaccard_max": jaccard,
                    "usage": usage,
                    "cost_usd": cost,
                }
            )
    return records


def evaluate_validity(
    gaps: Sequence[GapCandidate],
    document_text: str,
    *,
    client: LLMClient,
    config: H1Config,
    tracker: UsageTracker,
    pricing: PricingTable,
) -> list[dict[str, Any]]:
    """Evaluate groundedness of each selected gap with the rubric judge."""
    records: list[dict[str, Any]] = []
    for gap in gaps:
        prompt = build_validity_prompt(gap, document_text)
        verdict, reason, attempts, error, usage, cost = _judge_with_accounting(
            client,
            prompt=prompt,
            system=VALIDITY_SYSTEM_PROMPT,
            field="grounded",
            config=config,
            tracker=tracker,
            pricing=pricing,
        )
        records.append(
            {
                "type": "validity",
                "rank": gap.rank,
                "candidate_id": gap.candidate_id,
                "concept": gap.concept,
                "anchor_id": gap.anchor_id,
                "grounded": verdict,
                "reason": reason,
                "error": error,
                "judge_attempts": attempts,
                "usage": usage,
                "cost_usd": cost,
            }
        )
    return records


def _coverage_stats(
    records: Sequence[Mapping[str, Any]],
    condition: str,
    *,
    source: str | None = None,
) -> dict[str, Any]:
    subset = [
        record
        for record in records
        if record.get("type") == "coverage"
        and record.get("condition") == condition
        and (source is None or record.get("source") == source)
    ]
    total = len(subset)
    covered = sum(1 for record in subset if record.get("covered") is True)
    valid = sum(1 for record in subset if record.get("covered") is not None)
    return {
        "total": total,
        "covered": covered,
        "valid_judgments": valid,
        "judge_errors": total - valid,
        "rate": covered / total if total else None,
        "valid_rate": covered / valid if valid else None,
    }


def _validity_stats(records: Sequence[Mapping[str, Any]], expected_total: int) -> dict[str, Any]:
    subset = [record for record in records if record.get("type") == "validity"]
    total = max(expected_total, len(subset))
    grounded = sum(1 for record in subset if record.get("grounded") is True)
    valid = sum(1 for record in subset if record.get("grounded") is not None)
    return {
        "total": total,
        "graded": len(subset),
        "grounded": grounded,
        "valid_judgments": valid,
        "judge_errors": len(subset) - valid,
        "rate": grounded / total if total else None,
        "valid_rate": grounded / valid if valid else None,
    }


def _jaccard_stats(records: Sequence[Mapping[str, Any]], condition: str) -> dict[str, Any]:
    values = [
        float(record["jaccard_max"])
        for record in records
        if record.get("type") == "coverage"
        and record.get("condition") == condition
        and isinstance(record.get("jaccard_max"), (int, float))
    ]
    average = mean(values)
    return {
        "mean_max_jaccard": round(average, 6) if average is not None else None,
        "values": [round(value, 6) for value in values],
    }


def build_summary(
    records: Sequence[Mapping[str, Any]],
    *,
    specs: Sequence[QuerySpec],
    gap_count: int,
    expansion_term_count: int,
) -> dict[str, Any]:
    """Compute H1 metrics and the pre-registered support decision."""
    sources = sorted({spec.source for spec in specs})
    coverage = {condition: _coverage_stats(records, condition) for condition in CONDITIONS}
    by_source = {
        condition: {
            source: _coverage_stats(records, condition, source=source) for source in sources
        }
        for condition in CONDITIONS
    }
    qi_rate = coverage[CONDITION_QI_GEO]["rate"]
    heading_rate = coverage[CONDITION_HEADINGS]["rate"]
    same_count_rate = coverage[CONDITION_HEADINGS_SAME_COUNT]["rate"]
    improvement_pt: float | None = None
    if qi_rate is not None and heading_rate is not None:
        improvement_pt = (qi_rate - heading_rate) * 100.0
    same_count_diff_pt: float | None = None
    if qi_rate is not None and same_count_rate is not None:
        same_count_diff_pt = (qi_rate - same_count_rate) * 100.0
    validity = _validity_stats(records, gap_count)
    criteria = {
        "coverage_ge_50pct": qi_rate is not None and qi_rate >= H1_MIN_COVERAGE,
        "improvement_ge_20pt": improvement_pt is not None
        and improvement_pt >= H1_MIN_IMPROVEMENT_PT,
        "validity_ge_70pct": validity["rate"] is not None and validity["rate"] >= H1_MIN_VALIDITY,
    }
    supported = all(criteria.values())
    return {
        "conditions": list(CONDITIONS),
        "coverage": coverage,
        "coverage_by_source": by_source,
        "coverage_diff_pt": improvement_pt,
        "coverage_same_count_diff_pt": same_count_diff_pt,
        "validity": validity,
        "jaccard": {condition: _jaccard_stats(records, condition) for condition in CONDITIONS},
        "candidate_counts": {
            "qi_geo_gaps": gap_count,
            "expansion_terms": expansion_term_count,
        },
        "thresholds": {
            "min_coverage": H1_MIN_COVERAGE,
            "min_improvement_pt": H1_MIN_IMPROVEMENT_PT,
            "min_validity": H1_MIN_VALIDITY,
        },
        "criteria": criteria,
        "supported": supported,
        "verdict": "supported" if supported else "not_supported",
        "manual_judgment": dict(MANUAL_JUDGMENT),
    }


# --- runner ---------------------------------------------------------------


def _load_article(fetcher: PageFetcher | None, target_url: str) -> Article:
    if fetcher is not None:
        return fetcher(target_url)
    return fetch_article(target_url)


def run_h1(
    config: H1Config | Mapping[str, Any] | str | os.PathLike[str],
    *,
    llm: LLMClient | None = None,
    fetcher: PageFetcher | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> H1RunOutcome:
    """Run the H1 pilot: optimize the CBX article once, then evaluate coverage/validity."""
    started_at = datetime.now(UTC)
    started_perf = time.perf_counter()
    resolved = _coerce_config(config)
    environment = collect_environment(repo_root=repo_root)
    query_path = resolve_repo_path(resolved.queries_path)
    query_set = load_query_set(query_path)
    specs = query_set.queries
    if not specs:
        raise ConfigError("queries must contain at least one query")
    try:
        target_url = normalize_url(query_set.target_url)
        target_site = normalize_url(query_set.target_site)
    except ValueError as exc:
        raise ConfigError(f"invalid target_url/target_site in {query_path}: {exc}") from exc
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
    optimized_text_path = run_dir / OPTIMIZED_DOCUMENT_FILENAME

    tracker = UsageTracker()
    article_summary: dict[str, Any] | None = None
    optimizer_summary: dict[str, Any] | None = None
    candidates_summary: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    coverage: dict[str, Any] = {
        "qi_geo": _empty_coverage_stats(),
        "headings": _empty_coverage_stats(),
        "headings_same_count": _empty_coverage_stats(),
    }
    validity: dict[str, Any] | None = None
    budget_info: dict[str, Any] = {
        "budget_usd": resolved.budget_usd,
        "method": BUDGET_METHOD,
        "projected_cost_usd": None,
        "enforced": False,
        "skipped_reason": "not_reached",
        "observed_cost_usd_at_end": None,
    }
    phase_usage: dict[str, dict[str, int]] = {
        "optimizer": _zero_usage(),
        "judge": _zero_usage(),
    }
    phase_cost: dict[str, float | None] = {"optimizer": None, "judge": None}

    def build_manifest(error: str | None) -> dict[str, Any]:
        usage_by_model = tracker.snapshot()
        total_cost = cost_for_usage(usage_by_model, pricing)
        budget_info["observed_cost_usd_at_end"] = total_cost
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "git_sha": environment["git_sha"],
            "dirty": bool(environment["dirty"]),
            "python_version": str(environment["python_version"]),
            "uv_lock_sha256": environment["uv_lock_sha256"],
            "model": resolved.model,
            "temperature": resolved.temperature,
            "reported_models": sorted(usage_by_model),
            "queries_path": resolved.queries_path,
            "query_count": len(specs),
            "query_sources": dict(sorted(Counter(spec.source for spec in specs).items())),
            "target_url": target_url,
            "target_site": target_site,
            "target_article": article_summary,
            "qi_geo_config": resolved.qi_geo.to_dict(),
            "judge": resolved.judge.to_dict(),
            "config": resolved.to_dict(),
            "optimizer": optimizer_summary,
            "candidates": candidates_summary,
            "h1": summary,
            "review": review_info,
            "coverage": coverage,
            "validity": validity,
            "cache": {
                "enabled": resolved.cache.enabled,
                "path": str(resolve_cache_path(resolved))
                if resolve_cache_path(resolved) is not None
                else None,
            },
            "budget": dict(budget_info),
            "usage_by_phase": dict(phase_usage),
            "cost_by_phase_usd": dict(phase_cost),
            "usage_total": aggregate_usage(usage_by_model),
            "provider_calls": tracker.call_count,
            "cost_usd": total_cost,
            "wall_time_sec": time.perf_counter() - started_perf,
            "cost_note": COST_NOTE,
            "manual_judgment": dict(MANUAL_JUDGMENT),
            "limitations": _limitations(specs),
        }
        if error is not None:
            manifest["error"] = error
        return manifest

    try:
        with results_path.open("w", encoding="utf-8") as handle:
            writer = JsonlWriter(handle)
            client = create_llm_client(resolved, override=llm, tracker=tracker, pricing=pricing)

            # Phase 1: fetch the article and build the query-free document.
            article = _load_article(fetcher, target_url)
            article_summary = {
                "url": article.url,
                "title": article.title,
                "h1": article.h1,
                "sha256": article.sha256,
                "updated_at": article.updated_at.isoformat()
                if article.updated_at is not None
                else None,
                "fetched_at": article.fetched_at.isoformat(),
                "body_chars": len(article.body_text),
                "headings_count": len(article.headings),
                "faq_questions_count": len(article.faq_questions),
                "jsonld_types": list(article.jsonld_types),
            }
            writer.write({"type": "target_article", "step": 1, **article_summary})
            target_source = build_target_source(
                article, limits=PoolLimits(max_chars=max(len(article.body_text), 1))
            )
            document = optimization_document(target_source)
            baseline = heading_candidates(article)
            heading_chars = sum(len(candidate.text) for candidate in baseline)

            projected = project_run_cost(
                document.text,
                qi_geo=resolved.qi_geo.config,
                model=resolved.model,
                judge_model=resolved.judge.model,
                judge_max_tokens=resolved.judge.max_tokens,
                query_count=len(specs),
                heading_chars=heading_chars,
                pricing=pricing,
            )
            budget_info["projected_cost_usd"] = projected
            if projected is None:
                budget_info["skipped_reason"] = "no_pricing_for_model"
            elif projected > resolved.budget_usd:
                budget_info["enforced"] = True
                budget_info["skipped_reason"] = None
                raise BudgetExceededError(
                    f"projected cost {projected:.6f} USD exceeds budget_usd "
                    f"{resolved.budget_usd:.6f}"
                )
            else:
                budget_info["enforced"] = True
                budget_info["skipped_reason"] = None

            # Phase 2: QI-GEO optimization (queries are not passed).
            optimizer_started = time.perf_counter()
            optimizer_before = tracker.snapshot()
            optimizer_calls_before = tracker.call_count
            optimizer = get_optimizer(
                "qi_geo",
                llm=client,
                config=resolved.qi_geo.config,
                diagnostics_dir=run_dir,
            )
            context = make_context(model=resolved.model, temperature=resolved.temperature)
            optimized_document = optimizer.optimize(document, context)
            optimizer_wall = time.perf_counter() - optimizer_started
            optimizer_delta = usage_delta(tracker.snapshot(), optimizer_before)
            optimizer_cost = cost_for_usage(optimizer_delta, pricing)
            optimizer_provider_calls = tracker.call_count - optimizer_calls_before
            phase_usage["optimizer"] = aggregate_usage(optimizer_delta)
            phase_cost["optimizer"] = optimizer_cost
            diag_path = diagnostics_path(run_dir, document.source_id)
            final_text = optimized_document.text
            review_record: dict[str, Any] | None = None
            if review_path is not None:
                assert review_queue is not None
                if not diag_path.is_file():
                    raise ConfigError(
                        f"qi_geo diagnostics {diag_path} not found; review_file requires "
                        "qi_geo.diagnostics: true"
                    )
                diagnostics_document = load_diagnostics_document(diag_path)
                review_result = apply_approved_edits(
                    diagnostics_document,
                    review_queue,
                    run_id=run_id,
                    base_text=document.text,
                    optimized_text=optimized_document.text,
                )
                review_record = build_review_record(
                    review_result,
                    review_file=str(review_path),
                    review_file_sha256=review_file_sha256 or "",
                )
                final_text = review_result.candidate_text
                review_info = review_record
            optimized_text_path.write_text(final_text, encoding="utf-8")

            diagnostics = json.loads(diag_path.read_text(encoding="utf-8"))
            if review_record is not None:
                diag_data = dict(diagnostics)
                diag_data["review_applied"] = review_record
                write_json_atomic(diag_path, diag_data)
                diagnostics = diag_data
            gaps = selected_gap_candidates(diagnostics)
            expansion = diagnostics.get("expansion") or {}
            expansion_terms = expansion.get("terms") or []
            relations = diagnostics.get("relations") or {}
            edit_summary = summarize_edits(diagnostics)
            optimizer_summary = {
                "source_id": document.source_id,
                "diagnostics_path": str(diag_path.relative_to(run_dir)),
                "optimized_text_path": str(optimized_text_path.relative_to(run_dir)),
                "original_chars": len(document.text),
                "optimized_chars": len(final_text),
                "original_sha256": sha256_text(document.text),
                "optimized_sha256": sha256_text(final_text),
                "changed": final_text != document.text,
                "usage": aggregate_usage(optimizer_delta),
                "provider_calls": optimizer_provider_calls,
                "diagnostics_llm_usage": diagnostics.get("llm_usage"),
                "cost_usd": optimizer_cost,
                "wall_time_sec": optimizer_wall,
                "edits": edit_summary,
                "gaps_selected": len(gaps),
                "ranking_total_candidates": (diagnostics.get("ranking") or {}).get(
                    "total_candidates"
                ),
                "relations_count": len(relations.get("relations") or []),
                "entities_count": len(relations.get("entities") or []),
                "expansion_terms_count": len(expansion_terms),
                "extraction_fallback": diagnostics.get("extraction_fallback"),
            }
            if review_record is not None:
                optimizer_summary["optimizer_output_chars"] = len(optimized_document.text)
                optimizer_summary["optimizer_output_sha256"] = sha256_text(optimized_document.text)
                optimizer_summary["review"] = review_record
            optimizer_record = {"type": "optimizer", "step": 2, **optimizer_summary}
            writer.write(optimizer_record)
            candidates_summary = {
                "qi_geo": [gap.to_dict() for gap in gaps],
                "expansion_terms": [term for term in expansion_terms if isinstance(term, Mapping)],
                "baseline": [candidate.to_dict() for candidate in baseline],
                "baseline_same_count": [
                    candidate.to_dict()
                    for candidate in heading_candidates_same_count(baseline, len(gaps))
                ],
            }

            # Phase 3: H1 evaluation (queries are only used here).
            judge_started = time.perf_counter()
            judge_before = tracker.snapshot()
            judge_calls_before = tracker.call_count
            candidates_by_condition = {
                CONDITION_QI_GEO: tuple(
                    Candidate(
                        candidate_id=gap.candidate_id,
                        kind="gap",
                        text=gap.text,
                    )
                    for gap in gaps
                ),
                CONDITION_HEADINGS: baseline,
                CONDITION_HEADINGS_SAME_COUNT: heading_candidates_same_count(baseline, len(gaps)),
            }
            coverage_records = evaluate_coverage(
                specs,
                candidates_by_condition,
                client=client,
                config=resolved,
                tracker=tracker,
                pricing=pricing,
            )
            for record in coverage_records:
                writer.write(record)
            validity_records = evaluate_validity(
                gaps,
                article.body_text,
                client=client,
                config=resolved,
                tracker=tracker,
                pricing=pricing,
            )
            for record in validity_records:
                writer.write(record)
            judge_wall = time.perf_counter() - judge_started
            judge_delta = usage_delta(tracker.snapshot(), judge_before)
            phase_usage["judge"] = aggregate_usage(judge_delta)
            phase_cost["judge"] = cost_for_usage(judge_delta, pricing)
            all_records = [*coverage_records, *validity_records]
            summary = build_summary(
                all_records,
                specs=specs,
                gap_count=len(gaps),
                expansion_term_count=len(expansion_terms),
            )
            coverage = summary["coverage"]
            validity = summary["validity"]
            summary_record = {
                "type": "summary",
                "step": 3,
                "run_id": run_id,
                **summary,
                "judge_provider_calls": tracker.call_count - judge_calls_before,
                "judge_wall_time_sec": judge_wall,
            }
            writer.write(summary_record)

        manifest = build_manifest(error=None)
        report_path.write_text(build_report(manifest), encoding="utf-8")
    except BaseException as exc:
        write_json_atomic(manifest_path, build_manifest(error=format_error(exc)))
        raise

    write_json_atomic(manifest_path, manifest)
    return H1RunOutcome(
        run_id=run_id,
        run_dir=run_dir,
        manifest_path=manifest_path,
        results_path=results_path,
        report_path=report_path,
        manifest=manifest,
    )


def _zero_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _empty_coverage_stats() -> dict[str, Any]:
    return {
        "total": 0,
        "covered": 0,
        "valid_judgments": 0,
        "judge_errors": 0,
        "rate": None,
        "valid_rate": None,
    }


def _limitations(specs: Sequence[QuerySpec] = ()) -> list[str]:
    sources = Counter(spec.source for spec in specs)
    source_summary = (
        ", ".join(f"{source} {count}" for source, count in sorted(sources.items())) or "なし"
    )
    limitations = [
        "LLM 判定は 1 モデル・1 回の暫定判定であり、人手 2 名の独立判定（§9.5.1）は未実施。",
        "見出しベースラインは記事の既存見出し（h2〜h6）と JSON-LD FAQ 質問をすべて含む集合で、"
        "QI-GEO 側の候補は上位 max_gaps 件（既定 5 件）に限られる。そのため同じ件数（先頭"
        "max_gaps 件の見出し・FAQ）のベースラインも追加で報告する。拡張概念は候補集合に"
        "加えず、ギャップの根拠として記録する。",
    ]
    if SOURCE_GSC in sources:
        limitations.append(
            "評価設計の限界（循環性）: gsc 由来の実クエリは対象ページが既に獲得しているクエリで"
            "あり、既存見出しがカバーしやすい。ページが今カバーしていない意図を評価するには、"
            "類似ページや言い換えによる held-out クエリが必要（protocol §11.5 の提案）。"
        )
    if SOURCE_PARAPHRASE in sources:
        limitations.append(
            "言い換えクエリは主クエリと記事の見出し・本文だけから作成者が手作りしたセットで、"
            "表現の網羅性と作成者バイアスが残る（QI-GEO の出力は参照していない）。"
        )
    limitations.extend(
        [
            "QI-GEO のギャップ選定と LLM 判定は非決定的で、同一条件でも実行ごとに結果が変わる。"
            "1 回の実行で能力を断定しない。",
            "記事本文は空白正規化済みの 1 行テキストだが、段階 01 が文境界で最大 800 文字の段落"
            "ブロックに分割する（元の抽出テキストと SHA-256 は変更しない）。",
            "文字 bigram Jaccard は語順・同義語・言い換えを考慮しない補助指標。",
            f"評価クエリは {len(specs)} 本（{source_summary}）で、クエリの出所は判定プロンプトに"
            "含めない。",
            "費用は configs/pricing.yaml のトークン単価のみ。再試行と取得通信費は含まない。",
        ]
    )
    return limitations


# --- report ----------------------------------------------------------------


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|")


def _format_usage_cell(usage: Mapping[str, Any] | None) -> str:
    if not usage:
        return "0 / 0 / 0"
    return (
        f"{usage.get('prompt_tokens', 0)} / {usage.get('completion_tokens', 0)} / "
        f"{usage.get('total_tokens', 0)}"
    )


def _format_pt(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.1f}pt"


def _short_sha(value: Any) -> str:
    if isinstance(value, str) and value:
        return value[:12]
    return "(なし)"


def build_report(manifest: Mapping[str, Any]) -> str:
    """Render the Japanese H1 report from the manifest."""
    article = manifest.get("target_article") or {}
    optimizer = manifest.get("optimizer") or {}
    edits = optimizer.get("edits") or {}
    h1 = manifest.get("h1") or {}
    coverage = h1.get("coverage") or manifest.get("coverage") or {}
    by_source = h1.get("coverage_by_source") or {}
    validity = h1.get("validity") or manifest.get("validity") or {}
    jaccard = h1.get("jaccard") or {}
    thresholds = h1.get("thresholds") or {}
    criteria = h1.get("criteria") or {}
    budget = manifest.get("budget") or {}
    judge = manifest.get("judge") or {}
    candidates = manifest.get("candidates") or {}
    review = manifest.get("review")
    review_rows: list[str] = []
    if isinstance(review, Mapping):
        decisions = review.get("decision_counts") or {}
        review_rows.append(
            f"| 承認済み編集 (review_file) | `{review.get('review_file')}` "
            f"(sha256 `{_short_sha(review.get('review_file_sha256'))}…`)、適用 "
            f"{decisions.get('approve_applied', 0)} 件 / ガードレール拒否 "
            f"{decisions.get('approve_guardrail_blocked', 0)} 件 / 却下 "
            f"{decisions.get('reject', 0)} 件 / 未承認 {decisions.get('pending', 0)} 件 |"
        )
    lines = [
        "# QI-GEO H1 パイロットレポート（CBX 記事）",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| run_id | `{manifest.get('run_id')}` |",
        f"| 開始 (UTC) | {manifest.get('started_at')} |",
        f"| 終了 (UTC) | {manifest.get('finished_at')} |",
        f"| 対象ページ | {manifest.get('target_url')} |",
        f"| クエリセット | `{manifest.get('queries_path')}` |",
        f"| 本文 sha256 | `{article.get('sha256')}` |",
        f"| updated_at | {article.get('updated_at')} |",
        f"| 本文 chars | {article.get('body_chars')} |",
        f"| 既存見出し / FAQ 質問 | {article.get('headings_count')} / "
        f"{article.get('faq_questions_count')} |",
        f"| モデル（最適化） | `{manifest.get('model')}`（温度 {manifest.get('temperature')}） |",
        f"| 判定モデル | `{judge.get('model')}`（温度 {judge.get('temperature')}、"
        f"max_tokens {judge.get('max_tokens')}） |",
        f"| QI-GEO 候補（上位ギャップ） | {optimizer.get('gaps_selected')} 件 |",
        f"| 拡張概念 | {optimizer.get('expansion_terms_count')} 件 |",
        f"| 見出しベースライン候補 | {len(candidates.get('baseline') or [])} 件 |",
        f"| 見出しベースライン候補（同数） | "
        f"{len(candidates.get('baseline_same_count') or [])} 件 |",
        f"| 評価クエリ数 | {manifest.get('query_count')} （{manifest.get('query_sources')}） |",
        f"| provider 呼び出し | {manifest.get('provider_calls')} 回 |",
        f"| usage 合計 (prompt / completion / total) | "
        f"{_format_usage_cell(manifest.get('usage_total'))} |",
        f"| 費用 (USD) | {format_cost(manifest.get('cost_usd'))} |",
        f"| 予算 | 上限 {budget.get('budget_usd')} USD（見積 "
        f"{format_optional_float(budget.get('projected_cost_usd'), 6)} USD、"
        f"enforced={budget.get('enforced')}） |",
        f"| 実行時間 (秒) | {float(manifest.get('wall_time_sec') or 0.0):.3f} |",
        "",
        f"> {COST_NOTE}",
        "",
        "## 最適化（クエリなしで 1 回）",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| source_id | `{optimizer.get('source_id')}` |",
        f"| 元 chars / 最適化後 chars | {optimizer.get('original_chars')} / "
        f"{optimizer.get('optimized_chars')} |",
        f"| 変更 | {'はい' if optimizer.get('changed') else 'いいえ'} |",
        f"| 診断 | `{optimizer.get('diagnostics_path')}` |",
        f"| 最適化文書 | `{optimizer.get('optimized_text_path')}` |",
        f"| 診断の段階呼び出し (call_count) / usage | "
        f"{(optimizer.get('diagnostics_llm_usage') or {}).get('call_count')} / "
        f"{_format_usage_cell(optimizer.get('diagnostics_llm_usage'))} |",
        f"| provider 呼び出し / usage | {optimizer.get('provider_calls')} / "
        f"{_format_usage_cell(optimizer.get('usage'))} |",
        f"| 最適化費用 (USD) | {format_cost(optimizer.get('cost_usd'))} |",
        f"| 編集試行 / 採用 / 破棄 | {edits.get('attempt_count')} / "
        f"{edits.get('applied_count')} / {edits.get('discarded_count')} |",
        f"| 破棄理由 | {edits.get('discard_reason_counts') or '{}'} |",
        f"| review_required アンカー | {edits.get('review_required_anchor_ids') or []} |",
        f"| review_required 試行数 | {edits.get('review_required_attempt_count', 0)} |",
        *review_rows,
        "",
        "## H1 判定",
        "",
        f"**判定: {'支持 (supported)' if h1.get('supported') else '不支持 (not_supported)'}**",
        "",
        "| 基準 | 値 | 判定 | 閾値 |",
        "|---|---|---|---|",
        f"| カバレッジ（QI-GEO） | {_format_rate_ratio(coverage.get(CONDITION_QI_GEO))} | "
        f"{'ok' if criteria.get('coverage_ge_50pct') else 'NG'} | "
        f">= {thresholds.get('min_coverage')} |",
        f"| 見出しベースラインとの差 | {_format_pt(h1.get('coverage_diff_pt'))} | "
        f"{'ok' if criteria.get('improvement_ge_20pt') else 'NG'} | "
        f">= +{thresholds.get('min_improvement_pt')}pt |",
        f"| ギャップ妥当性 | {_format_rate_ratio(validity)} | "
        f"{'ok' if criteria.get('validity_ge_70pct') else 'NG'} | "
        f">= {thresholds.get('min_validity')} |",
        "",
        f"> 同数ベースライン（見出し・FAQ の先頭 max_gaps 件）との差: "
        f"{_format_pt(h1.get('coverage_same_count_diff_pt'))}。事前登録の判定は全見出し比較を"
        "用い、同数比較は公平性の参考値として併記する（issue #15）。",
        "",
        "### カバレッジ（条件別）",
        "",
        "| 条件 | カバー | 割合 | 有効判定 | 判定不能 | bigram Jaccard 平均 |",
        "|---|---|---|---|---|---|",
    ]
    for condition in CONDITIONS:
        stats = coverage.get(condition) or {}
        jac = jaccard.get(condition) or {}
        lines.append(
            f"| `{condition}` | {stats.get('covered')}/{stats.get('total')} | "
            f"{format_optional_float(_ratio(stats), 4)} | "
            f"{stats.get('valid_judgments')} | {stats.get('judge_errors')} | "
            f"{format_optional_float(jac.get('mean_max_jaccard'), 4)} |"
        )
    lines.extend(
        [
            "",
            "### source 別カバレッジ",
            "",
            "| 条件 | source | カバー | 割合 | 有効判定 | 判定不能 |",
            "|---|---|---|---|---|---|",
        ]
    )
    has_rows = False
    for condition in CONDITIONS:
        for source, stats in sorted((by_source.get(condition) or {}).items()):
            has_rows = True
            lines.append(
                f"| `{condition}` | {source} | {stats.get('covered')}/{stats.get('total')} | "
                f"{format_optional_float(_ratio(stats), 4)} | "
                f"{stats.get('valid_judgments')} | {stats.get('judge_errors')} |"
            )
    if not has_rows:
        lines.append("| (なし) | - | - | - | - | - |")
    lines.extend(
        [
            "",
            "### ギャップ妥当性",
            "",
            "| grounded | 割合 | 有効判定 | 判定不能 |",
            "|---|---|---|---|",
            f"| {validity.get('grounded')}/{validity.get('total')} | "
            f"{format_optional_float(_ratio(validity), 4)} | "
            f"{validity.get('valid_judgments')} | {validity.get('judge_errors')} |",
            "",
            "## 注意と限界",
            "",
        ]
    )
    for limitation in manifest.get("limitations") or []:
        lines.append(f"- {limitation}")
    manual = manifest.get("manual_judgment") or {}
    lines.extend(
        [
            f"- 人手判定: {manual.get('status')}（必要評価者数 {manual.get('required_raters')}）。"
            f"{manual.get('note')}",
            "",
        ]
    )
    return "\n".join(lines)


def _ratio(stats: Mapping[str, Any]) -> float | None:
    value = stats.get("rate")
    return float(value) if isinstance(value, (int, float)) else None


def _format_rate_ratio(stats: Mapping[str, Any] | None) -> str:
    if not stats:
        return "n/a"
    total = stats.get("total")
    count = stats.get("covered", stats.get("grounded"))
    rate = stats.get("rate")
    if not isinstance(total, int) or not isinstance(count, int) or total == 0:
        return "0/0 (n/a)"
    return format_rate(count, total) if isinstance(rate, (int, float)) else f"{count}/{total}"


# --- CLI -------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the QI-GEO H1 pilot on the CBX article (issue #11)."
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"H1 pilot configuration YAML (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument(
        "--queries",
        default=None,
        help=(
            "override queries_path from the configuration, e.g. "
            "configs/live-cbx-paraphrases.yaml for the H3 paraphrase set"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the configuration and query set without calling the API",
    )
    return parser


def _effective_config(config_path: str, queries_path: str | None) -> H1Config:
    """Load the configuration and apply the optional ``--queries`` override."""
    config = load_config(config_path)
    if queries_path:
        config = replace(config, queries_path=queries_path)
    return config


def _dry_run(config: H1Config) -> int:
    query_set = load_query_set(resolve_repo_path(config.queries_path))
    target_url = normalize_url(query_set.target_url)
    target_site = normalize_url(query_set.target_site)
    print(
        f"dry_run=true model={config.model} judge_model={config.judge.model} "
        f"judge_temperature={config.judge.temperature:g} "
        f"queries_path={config.queries_path} queries={len(query_set.queries)} "
        f"qi_geo_max_gaps={config.qi_geo.config.max_gaps} "
        f"qi_geo_max_edits={config.qi_geo.config.max_edits} "
        f"qi_geo_diagnostics={str(config.qi_geo.diagnostics).lower()} "
        f"review_file={config.review_file or '(none)'} "
        f"budget_usd={config.budget_usd:g} target_url={target_url} target_site={target_site}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/qi_geo_h1.py --config ...``."""
    args = build_parser().parse_args(argv)
    try:
        config = _effective_config(args.config, args.queries)
        if args.dry_run:
            return _dry_run(config)
        outcome = run_h1(config)
    except Exception as exc:
        print(f"h1 runner error: {format_error(exc)}", file=sys.stderr)
        return 1
    print(
        f"run_id={outcome.run_id} manifest={outcome.manifest_path} "
        f"results={outcome.results_path} report={outcome.report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
