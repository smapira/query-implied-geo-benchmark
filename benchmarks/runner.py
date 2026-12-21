"""End-to-end benchmark runner, manifest, and cost/time recording (E17).

Executes the Phase 6 pipeline (``documents/plan.md`` §10, steps 1-8) for the
configured GEO-Bench items and optimizers:

1. Load GEO-Bench with :func:`benchmarks.datasets.geobench.load_geobench`.
2. Generate baseline answers for each item's fixed source pool.
3. Optimize each item's target source (``sources[target_index].cleaned_text``)
   with each configured optimizer via :func:`qigeo.optimizers.make_document`.
4. Replace the target source text with the optimized text and generate answers
   for the optimized item.
5. Extract citations for every baseline and optimized answer.
6. Compute the objective metrics for the target source: ``citation_rate``,
   ``word_count_impression`` and ``pawc``.
7. Compare baseline and optimized metrics per item/optimizer and derive
   ``mean_gain`` / ``win_tie_rate`` / ``worst_case_performance`` /
   ``downside_risk`` across items per optimizer and metric.
8. Persist ``experiments/<run_id>/manifest.json`` and ``results.jsonl``.

Configuration
-------------

YAML schema (see ``configs/default.yaml`` for a commented template). Relative
paths are resolved against the current working directory; a missing relative
``pricing_path`` falls back to the repository root::

    dataset: {split, revision, limit, seed}
    llm: {provider: fake|openai_compatible, base_url, timeout_sec, max_attempts,
          max_tokens_param: auto|max_completion_tokens|max_tokens}
    model: <model-id>
    temperature: <number>
    n: <answer completions per prompt>
    max_tokens: <completion budget>
    optimizers: [<registry names>]
    qi_geo: {chunk_chars, chunk_overlap_chars, max_expansion_terms, max_gaps,
             max_edits, max_tokens_per_call, kg_vocabulary_path,
             preserve_numbers, preserve_citations, require_claim_check,
             diagnostics: true|false}
    metrics: {objective_mode, pos_index_base, word_count_definition}
    subjective: {enabled: false, scoring, max_items|null}
    cache: {enabled, path|null}
    pricing_path: configs/pricing.yaml
    experiments_dir: experiments
    budget_usd: null

``cache.path: null`` stores the LLM JSONL cache at
``<experiments_dir>/.cache/llm_cache.jsonl``. ``subjective.enabled: true``
wires the T4-5 G-Eval scorer into the pipeline for the target source
(``item.target_index``) of the first ``subjective.max_items`` items in run
order (``null`` scores every item). Each scored item makes 7 metrics x n
answers G-Eval calls per condition (baseline and optimized), so setting
``max_items`` keeps the optional subjective evaluation on a small subset.
Records for it are written with types ``subjective_baseline`` and
``subjective`` at step 6, and derived metrics with metric ``subjective`` at
step 7. ``budget_usd`` (optional, positive) stops the run after any LLM
operation whose cumulative recorded cost exceeds the limit; it is enforced
only when the pricing table prices every billable model.

The ``qi_geo:`` section is optional and uses the keys of
:class:`~qigeo.optimizers.qi_geo.config.QiGeoConfig` (protocol §9.3) plus
``diagnostics`` (default ``true``); unknown keys are rejected. When ``qi_geo``
is listed in ``optimizers``, the optimizer is built with
``get_optimizer("qi_geo", llm=client, config=..., diagnostics_dir=run_dir)``
and writes ``<experiments_dir>/<run_id>/qi_geo/<sanitized source_id>.json``.
``diagnostics: false`` passes ``diagnostics_dir=None`` and writes nothing.
Omitting ``qi_geo`` uses the defaults, and when ``qi_geo`` is not in
``optimizers`` every other optimizer keeps its existing behaviour.

Outputs and result records
--------------------------

Each run writes one directory ``<experiments_dir>/<run_id>/``:

- ``manifest.json``: environment and run conditions (see
  :mod:`qigeo.manifest`). On failure before completion, the manifest is still
  written with an ``error`` field and the partial usage/cost/time totals.
- ``results.jsonl``: one JSON object per line, flushed as the run progresses so
  partial results survive a mid-run failure. Each record carries ``type`` and
  the pipeline step number in ``step``:

  ===== ================ =====================================================
  step  type             contents
  ===== ================ =====================================================
  1     ``dataset``      dataset id/revision, split, limit/seed, item_count
  2     ``baseline_answers`` per item: answers, usage, cost_usd, wall_time_sec
  3     ``optimized_document`` per item/optimizer: original/optimized text,
                         source_id, changed, usage, cost_usd, wall_time_sec
  4     ``optimized_answers`` per item/optimizer: answers, usage, cost_usd,
                         wall_time_sec
  5     ``citations``    per item/optimizer: extracted citations and invalid
                         citations per sentence for baseline and optimized
  6     ``evaluation``   per item/optimizer: baseline and optimized metrics
  7     ``comparison``   per item/optimizer result record: baseline/optimized
                         metrics, ``delta``, usage, ``cost_usd``, wall_time_sec
  7     ``derived_metrics`` per optimizer/metric across items: mean_gain,
                         win_tie_rate, worst_case_performance, downside_risk
  8     ``summary``      final record: run totals (usage_total, cost_usd,
                         wall_time_sec, item_count, optimizers)
  ===== ================ =================================================

  When ``subjective.enabled`` is true, step 6 also writes
  ``subjective_baseline`` (once per scored item) and ``subjective`` (per
  scored item/optimizer) records, and step 7 additionally writes
  ``derived_metrics`` with ``metric: "subjective"`` for the overall G-Eval
  score.

  Step 8 (保存) is represented by the final ``summary`` record written after
  all result records are flushed, followed by the atomic ``manifest.json``
  write. The per-(item_id, optimizer) ``comparison`` record is the unit result
  record and repeats the baseline/optimized metric dictionaries to be
  self-contained.

Metric and cost rules
---------------------

- Answer generation uses the fixed pool unchanged (all sources; only the target
  source text is replaced after optimization). The evaluation query is never
  passed to optimizers.
- ``citation_rate`` is the fraction of answers citing the target source.
- ``word_count_impression`` and ``pawc`` are averaged over the item's answers
  at ``target_index``.
- Usage is tracked for every actual provider call made by the run. A request
  served by :class:`~qigeo.llm.cache.CachedLLMClient` does not call the
  provider and therefore adds neither usage nor cost. ``cost_usd`` sums
  :func:`benchmarks.metrics.cost.execution_cost` over models; ``FakeLLMClient``
  reports zero tokens, so ``cost_usd`` is ``0.0``. If any billable model has no
  pricing entry, that record's ``cost_usd`` is ``None`` with a warning.
"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Running as a script puts benchmarks/ first on sys.path, where it would
    # shadow the third-party ``datasets`` package. Replace it with the repo
    # root so ``benchmarks.*`` and ``qigeo`` imports resolve normally.
    _SCRIPT_DIR = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if Path(entry).resolve() != _SCRIPT_DIR]
    _REPO_ROOT = _SCRIPT_DIR.parent
    for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "src")):
        if _path not in sys.path:
            sys.path.insert(0, _path)

import argparse
import json
import math
import os
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, TextIO

import yaml

from benchmarks.datasets import geobench
from benchmarks.datasets.geobench import BenchItem, Source
from benchmarks.evaluators import answer_generator as answer_generator_module
from benchmarks.evaluators import citation as citation_module
from benchmarks.evaluators.answer_generator import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_N,
    DEFAULT_TEMPERATURE,
    GeneratedAnswer,
)
from benchmarks.evaluators.citation import SentenceCitation
from benchmarks.metrics import (
    citation_rate,
    downside_risk,
    execution_cost,
    load_pricing,
    mean_gain,
    pawc,
    win_tie_rate,
    word_count_impression,
    worst_case_performance,
)
from benchmarks.metrics.cost import PricingTable
from benchmarks.metrics.objective import ObjectiveMode, WordCountDefinition
from benchmarks.metrics.subjective import (
    average_subjective_score,
    subjective_impression,
)
from benchmarks.qi_geo_config import (
    QiGeoSection,
    QiGeoSectionError,
    create_optimizers,
    parse_qi_geo_section,
)
from qigeo.adapters.upstream_prompts import GEVAL_PROMPT_NAMES
from qigeo.llm import (
    CachedLLMClient,
    FakeLLMClient,
    LLMClient,
    LLMResponse,
    OpenAICompatibleClient,
    Usage,
)
from qigeo.llm.openai_client import (
    DEFAULT_MAX_TOKENS_PARAM,
    SUPPORTED_MAX_TOKENS_PARAMS,
)
from qigeo.manifest import (
    REPO_ROOT,
    RunManifest,
    collect_environment,
    write_manifest,
)
from qigeo.optimizers import list_optimizers, make_context, make_document

DEFAULT_CONFIG_PATH = "configs/default.yaml"
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_PRICING_PATH = "configs/pricing.yaml"
DEFAULT_TIMEOUT_SEC = 120.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_LLM_PROVIDER = "fake"
SUPPORTED_PROVIDERS = frozenset({"fake", "openai_compatible"})
SUPPORTED_OBJECTIVE_MODES = frozenset({"paper", "legacy_upstream"})
SUPPORTED_WORD_COUNT_DEFINITIONS = frozenset({"all_tokens", "length_ge_3"})
SUPPORTED_SCORING_MODES = frozenset({"parse", "logprob"})
NUMERIC_METRICS: tuple[str, ...] = ("citation_rate", "word_count_impression", "pawc")

_TOP_LEVEL_KEYS = frozenset(
    {
        "dataset",
        "llm",
        "model",
        "temperature",
        "n",
        "max_tokens",
        "optimizers",
        "qi_geo",
        "metrics",
        "subjective",
        "cache",
        "pricing_path",
        "experiments_dir",
        "budget_usd",
    }
)
_DATASET_KEYS = frozenset({"split", "revision", "limit", "seed"})
_LLM_KEYS = frozenset({"provider", "base_url", "timeout_sec", "max_attempts", "max_tokens_param"})
_METRICS_KEYS = frozenset({"objective_mode", "pos_index_base", "word_count_definition"})
_SUBJECTIVE_KEYS = frozenset({"enabled", "scoring", "max_items"})
_CACHE_KEYS = frozenset({"enabled", "path"})


class ConfigError(ValueError):
    """Raised when a runner configuration file is invalid or unsupported."""


class BudgetExceededError(RuntimeError):
    """Raised when the cumulative recorded cost exceeds ``budget_usd``."""


@dataclass(frozen=True)
class DatasetConfig:
    split: str
    revision: str
    limit: int | None
    seed: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "split": self.split,
            "revision": self.revision,
            "limit": self.limit,
            "seed": self.seed,
        }


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str | None
    timeout_sec: float
    max_attempts: int
    max_tokens_param: str = DEFAULT_MAX_TOKENS_PARAM

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "timeout_sec": self.timeout_sec,
            "max_attempts": self.max_attempts,
            "max_tokens_param": self.max_tokens_param,
        }


@dataclass(frozen=True)
class MetricsConfig:
    objective_mode: ObjectiveMode
    pos_index_base: int
    word_count_definition: WordCountDefinition

    def to_dict(self) -> dict[str, Any]:
        return {
            "objective_mode": self.objective_mode,
            "pos_index_base": self.pos_index_base,
            "word_count_definition": self.word_count_definition,
        }


@dataclass(frozen=True)
class SubjectiveConfig:
    enabled: bool
    scoring: str
    max_items: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "scoring": self.scoring, "max_items": self.max_items}


@dataclass(frozen=True)
class CacheConfig:
    enabled: bool
    path: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "path": self.path}


@dataclass(frozen=True)
class RunnerConfig:
    """Validated runner configuration parsed from YAML."""

    dataset: DatasetConfig
    model: str
    temperature: float
    n: int
    max_tokens: int
    optimizers: tuple[str, ...]
    qi_geo: QiGeoSection
    llm: LLMConfig
    metrics: MetricsConfig
    subjective: SubjectiveConfig
    cache: CacheConfig
    pricing_path: str
    experiments_dir: str
    budget_usd: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the effective configuration as JSON-compatible data."""
        return {
            "dataset": self.dataset.to_dict(),
            "llm": self.llm.to_dict(),
            "model": self.model,
            "temperature": self.temperature,
            "n": self.n,
            "max_tokens": self.max_tokens,
            "optimizers": list(self.optimizers),
            "qi_geo": self.qi_geo.to_dict(),
            "metrics": self.metrics.to_dict(),
            "subjective": self.subjective.to_dict(),
            "cache": self.cache.to_dict(),
            "pricing_path": self.pricing_path,
            "experiments_dir": self.experiments_dir,
            "budget_usd": self.budget_usd,
        }


@dataclass(frozen=True)
class RunOutcome:
    """Paths and manifest of a completed run."""

    run_id: str
    run_dir: Path
    manifest_path: Path
    results_path: Path
    manifest: RunManifest


def _reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], context: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ConfigError(f"unknown key(s) in {context}: {', '.join(unknown)}")


def _section(
    data: Mapping[str, Any],
    key: str,
    allowed: frozenset[str],
) -> Mapping[str, Any]:
    raw = data.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{key} must be a mapping")
    _reject_unknown(raw, allowed, key)
    return raw


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be a boolean, got {value!r}")
    return value


def _as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _as_optional_int(value: Any, name: str, *, minimum: int | None = None) -> int | None:
    if value is None:
        return None
    return _as_int(value, name, minimum=minimum)


def _as_number(
    value: Any,
    name: str,
    *,
    minimum: float | None = None,
    exclusive_minimum: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"{name} must be finite, got {value!r}")
    if minimum is not None:
        if exclusive_minimum and number <= minimum:
            raise ConfigError(f"{name} must be > {minimum:g}, got {number:g}")
        if not exclusive_minimum and number < minimum:
            raise ConfigError(f"{name} must be >= {minimum:g}, got {number:g}")
    return number


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be a non-empty string, got {value!r}")
    return value


def _as_optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _as_str(value, name)


def _parse_optimizers(data: Mapping[str, Any]) -> tuple[str, ...]:
    raw = data.get("optimizers", ["identity"])
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfigError("optimizers must be a list of optimizer names")
    names: list[str] = []
    for entry in raw:
        name = _as_str(entry, "optimizers[]")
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
    return tuple(names)


def parse_config(data: Any) -> RunnerConfig:
    """Validate a parsed YAML mapping and return a :class:`RunnerConfig`."""
    if not isinstance(data, Mapping):
        raise ConfigError("config must be a YAML mapping")
    _reject_unknown(data, _TOP_LEVEL_KEYS, "config")

    dataset_raw = _section(data, "dataset", _DATASET_KEYS)
    dataset = DatasetConfig(
        split=_as_str(dataset_raw.get("split", geobench.DEFAULT_SPLIT), "dataset.split"),
        revision=_as_str(
            dataset_raw.get("revision", geobench.DEFAULT_REVISION), "dataset.revision"
        ),
        limit=_as_optional_int(dataset_raw.get("limit"), "dataset.limit", minimum=0),
        seed=_as_optional_int(dataset_raw.get("seed"), "dataset.seed"),
    )

    llm_raw = _section(data, "llm", _LLM_KEYS)
    provider = _as_str(llm_raw.get("provider", DEFAULT_LLM_PROVIDER), "llm.provider")
    if provider not in SUPPORTED_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_PROVIDERS))
        raise ConfigError(f"llm.provider must be one of ({supported}), got {provider!r}")
    max_tokens_param = _as_str(
        llm_raw.get("max_tokens_param", DEFAULT_MAX_TOKENS_PARAM), "llm.max_tokens_param"
    )
    if max_tokens_param not in SUPPORTED_MAX_TOKENS_PARAMS:
        supported = ", ".join(sorted(SUPPORTED_MAX_TOKENS_PARAMS))
        raise ConfigError(
            f"llm.max_tokens_param must be one of ({supported}), got {max_tokens_param!r}"
        )
    llm = LLMConfig(
        provider=provider,
        base_url=_as_optional_str(llm_raw.get("base_url"), "llm.base_url"),
        timeout_sec=_as_number(
            llm_raw.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            "llm.timeout_sec",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        max_attempts=_as_int(
            llm_raw.get("max_attempts", DEFAULT_MAX_ATTEMPTS), "llm.max_attempts", minimum=1
        ),
        max_tokens_param=max_tokens_param,
    )

    metrics_raw = _section(data, "metrics", _METRICS_KEYS)
    objective_mode = _as_str(metrics_raw.get("objective_mode", "paper"), "metrics.objective_mode")
    if objective_mode not in SUPPORTED_OBJECTIVE_MODES:
        raise ConfigError(
            "metrics.objective_mode must be one of "
            f"({', '.join(sorted(SUPPORTED_OBJECTIVE_MODES))}), got {objective_mode!r}"
        )
    pos_index_base = _as_int(metrics_raw.get("pos_index_base", 0), "metrics.pos_index_base")
    if pos_index_base not in (0, 1):
        raise ConfigError(f"metrics.pos_index_base must be 0 or 1, got {pos_index_base}")
    word_count_definition = _as_str(
        metrics_raw.get("word_count_definition", "all_tokens"),
        "metrics.word_count_definition",
    )
    if word_count_definition not in SUPPORTED_WORD_COUNT_DEFINITIONS:
        raise ConfigError(
            "metrics.word_count_definition must be one of "
            f"({', '.join(sorted(SUPPORTED_WORD_COUNT_DEFINITIONS))}), "
            f"got {word_count_definition!r}"
        )
    metrics = MetricsConfig(
        objective_mode=objective_mode,  # type: ignore[arg-type]
        pos_index_base=pos_index_base,
        word_count_definition=word_count_definition,  # type: ignore[arg-type]
    )

    subjective_raw = _section(data, "subjective", _SUBJECTIVE_KEYS)
    subjective_enabled = _as_bool(subjective_raw.get("enabled", False), "subjective.enabled")
    subjective_scoring = _as_str(subjective_raw.get("scoring", "parse"), "subjective.scoring")
    if subjective_scoring not in SUPPORTED_SCORING_MODES:
        raise ConfigError(
            "subjective.scoring must be one of "
            f"({', '.join(sorted(SUPPORTED_SCORING_MODES))}), got {subjective_scoring!r}"
        )
    subjective_max_items = _as_optional_int(
        subjective_raw.get("max_items"), "subjective.max_items", minimum=1
    )
    subjective = SubjectiveConfig(
        enabled=subjective_enabled,
        scoring=subjective_scoring,
        max_items=subjective_max_items,
    )

    cache_raw = _section(data, "cache", _CACHE_KEYS)
    cache = CacheConfig(
        enabled=_as_bool(cache_raw.get("enabled", True), "cache.enabled"),
        path=_as_optional_str(cache_raw.get("path"), "cache.path"),
    )

    try:
        qi_geo = parse_qi_geo_section(data.get("qi_geo"))
    except QiGeoSectionError as exc:
        raise ConfigError(str(exc)) from exc

    model = _as_str(data.get("model"), "model")
    temperature = _as_number(
        data.get("temperature", DEFAULT_TEMPERATURE), "temperature", minimum=0.0
    )
    n = _as_int(data.get("n", DEFAULT_N), "n", minimum=1)
    max_tokens = _as_int(data.get("max_tokens", DEFAULT_MAX_TOKENS), "max_tokens", minimum=1)
    optimizers = _parse_optimizers(data)
    raw_budget = data.get("budget_usd")
    budget_usd = (
        None
        if raw_budget is None
        else _as_number(raw_budget, "budget_usd", minimum=0.0, exclusive_minimum=True)
    )

    return RunnerConfig(
        dataset=dataset,
        model=model,
        temperature=temperature,
        n=n,
        max_tokens=max_tokens,
        optimizers=optimizers,
        qi_geo=qi_geo,
        llm=llm,
        metrics=metrics,
        subjective=subjective,
        cache=cache,
        pricing_path=_as_str(data.get("pricing_path", DEFAULT_PRICING_PATH), "pricing_path"),
        experiments_dir=_as_str(
            data.get("experiments_dir", DEFAULT_EXPERIMENTS_DIR), "experiments_dir"
        ),
        budget_usd=budget_usd,
    )


def apply_overrides(
    config: RunnerConfig,
    *,
    limit: int | None = None,
    experiments_dir: str | None = None,
) -> RunnerConfig:
    """Return *config* with optional CLI overrides applied and validated."""
    if limit is not None:
        validated_limit = _as_int(limit, "dataset.limit", minimum=0)
        config = replace(config, dataset=replace(config.dataset, limit=validated_limit))
    if experiments_dir is not None:
        config = replace(
            config,
            experiments_dir=_as_str(experiments_dir, "experiments_dir"),
        )
    return config


def load_config(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> RunnerConfig:
    """Load and validate a runner configuration YAML file."""
    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_config(raw)


def _coerce_config(
    config: RunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
) -> RunnerConfig:
    if isinstance(config, RunnerConfig):
        return config
    if isinstance(config, Mapping):
        return parse_config(config)
    return load_config(config)


def load_geobench(
    *,
    split: str = geobench.DEFAULT_SPLIT,
    revision: str = geobench.DEFAULT_REVISION,
    limit: int | None = None,
    seed: int | None = None,
) -> list[BenchItem]:
    """Load GEO-Bench items through the dataset module.

    Keeping this thin seam on the runner module allows tests to inject
    synthetic items by monkeypatching either ``benchmarks.runner.load_geobench``
    or ``benchmarks.datasets.geobench.load_geobench``.
    """
    return geobench.load_geobench(
        split=split,
        revision=revision,
        limit=limit,
        seed=seed,
    )


def generate_answers(
    item: BenchItem,
    *,
    llm: LLMClient,
    model: str,
    n: int = DEFAULT_N,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> list[GeneratedAnswer]:
    """Generate answers through ``benchmarks.evaluators.answer_generator``.

    Exposing this seam on the runner module lets tests monkeypatch either
    ``benchmarks.runner.generate_answers`` or
    ``benchmarks.evaluators.answer_generator.generate_answers``.
    """
    return answer_generator_module.generate_answers(
        item,
        llm=llm,
        model=model,
        n=n,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def extract_citations(
    text: str,
    *,
    n_sources: int | None = None,
) -> tuple[SentenceCitation, ...]:
    """Extract citations through ``benchmarks.evaluators.citation``."""
    return citation_module.extract_citations(text, n_sources=n_sources)


def _resolve_pricing_path(config: RunnerConfig) -> Path:
    path = Path(config.pricing_path)
    if path.is_absolute() or path.exists():
        return path
    repo_candidate = REPO_ROOT / path
    if repo_candidate.exists():
        return repo_candidate
    return path


def resolve_cache_path(config: RunnerConfig) -> Path | None:
    """Return the LLM cache path for *config*, or ``None`` if disabled."""
    if not config.cache.enabled:
        return None
    if config.cache.path is not None:
        return Path(config.cache.path)
    return Path(config.experiments_dir) / ".cache" / "llm_cache.jsonl"


def create_llm_client(
    config: RunnerConfig,
    *,
    override: LLMClient | None = None,
    tracker: _UsageTracker | None = None,
) -> LLMClient:
    """Create the configured LLM client, usage tracker, and disk cache.

    The layering is ``CachedLLMClient(_TrackingLLMClient(provider))``, so only
    actual provider calls are recorded by *tracker*; cache hits bypass both the
    provider and its usage/cost accounting. ``override`` replaces the
    provider-created client (used by tests) while still honoring the cache
    setting. ``provider: openai_compatible`` uses :class:`OpenAICompatibleClient`
    and requires ``OPENAI_API_KEY``.
    """
    if override is not None:
        client: LLMClient = override
    elif config.llm.provider == "fake":
        client = FakeLLMClient()
    elif config.llm.provider == "openai_compatible":
        client = OpenAICompatibleClient(
            base_url=config.llm.base_url,
            timeout=config.llm.timeout_sec,
            max_attempts=config.llm.max_attempts,
            max_tokens_param=config.llm.max_tokens_param,
        )
    else:  # pragma: no cover - parse_config validates provider
        raise ConfigError(f"unsupported llm.provider {config.llm.provider!r}")
    if tracker is not None:
        client = _TrackingLLMClient(client, tracker)
    cache_path = resolve_cache_path(config)
    if cache_path is None:
        return client
    return CachedLLMClient(client, cache_path)


class _UsageTracker:
    """Accumulate token usage per model across all tracked responses."""

    def __init__(self) -> None:
        self._usage: dict[str, list[int]] = {}

    def record(self, response: LLMResponse) -> None:
        totals = self._usage.setdefault(response.model, [0, 0, 0])
        totals[0] += response.usage.prompt_tokens
        totals[1] += response.usage.completion_tokens
        totals[2] += response.usage.total_tokens

    def snapshot(self) -> dict[str, tuple[int, int, int]]:
        return {model: (values[0], values[1], values[2]) for model, values in self._usage.items()}


class _TrackingLLMClient:
    """Record usage from every response returned by the wrapped client."""

    def __init__(self, client: LLMClient, tracker: _UsageTracker) -> None:
        self._client = client
        self._tracker = tracker
        self.provider = _provider_name(client)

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
        self._tracker.record(response)
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def _provider_name(client: object) -> str:
    provider = getattr(client, "provider", None)
    if isinstance(provider, str) and provider:
        return provider
    return type(client).__name__


def _usage_delta(
    after: Mapping[str, tuple[int, int, int]],
    before: Mapping[str, tuple[int, int, int]],
) -> dict[str, tuple[int, int, int]]:
    delta: dict[str, tuple[int, int, int]] = {}
    for model in sorted(set(after) | set(before)):
        later = after.get(model, (0, 0, 0))
        earlier = before.get(model, (0, 0, 0))
        delta[model] = (
            later[0] - earlier[0],
            later[1] - earlier[1],
            later[2] - earlier[2],
        )
    return delta


def _aggregate_usage(usage_by_model: Mapping[str, tuple[int, int, int]]) -> dict[str, int]:
    return {
        "prompt_tokens": sum(values[0] for values in usage_by_model.values()),
        "completion_tokens": sum(values[1] for values in usage_by_model.values()),
        "total_tokens": sum(values[2] for values in usage_by_model.values()),
    }


def _cost_for_usage(
    usage_by_model: Mapping[str, tuple[int, int, int]],
    pricing: PricingTable,
) -> float | None:
    total = 0.0
    for model in sorted(usage_by_model):
        prompt_tokens, completion_tokens, total_tokens = usage_by_model[model]
        cost = execution_cost(
            Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            ),
            model,
            pricing,
        )
        if cost is None:
            return None
        total += cost
    return total


def _combine_costs(costs: Sequence[float | None]) -> float | None:
    if any(cost is None for cost in costs):
        return None
    return sum(cost for cost in costs if cost is not None)


def _check_budget(
    tracker: _UsageTracker,
    pricing: PricingTable,
    budget_usd: float | None,
) -> None:
    """Raise :class:`BudgetExceededError` when cumulative cost exceeds the limit.

    A ``None`` budget disables the check. An unknown cost (a billable model
    without a pricing entry) is left to the warning emitted by
    :func:`_cost_for_usage` and does not trigger the budget guard.
    """
    if budget_usd is None:
        return
    cost = _cost_for_usage(tracker.snapshot(), pricing)
    if cost is not None and cost > budget_usd:
        raise BudgetExceededError(
            f"cumulative recorded cost {cost:.6f} USD exceeded budget_usd={budget_usd:.6f}"
        )


def _replace_target_source(item: BenchItem, optimized_text: str) -> BenchItem:
    """Return *item* with only the target source's ``cleaned_text`` replaced."""
    target = item.sources[item.target_index]
    replacement = Source(
        url=target.url,
        raw_text=target.raw_text,
        cleaned_text=optimized_text,
    )
    sources = (
        item.sources[: item.target_index] + (replacement,) + item.sources[item.target_index + 1 :]
    )
    return replace(item, sources=sources)


def _serialize_answer(answer: GeneratedAnswer) -> dict[str, Any]:
    return {
        "answer_index": answer.answer_index,
        "text": answer.text,
        "model": answer.model,
        "provider": answer.provider,
    }


def _serialize_citations(
    answers: Sequence[GeneratedAnswer],
    n_sources: int,
) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for answer in answers:
        sentences = extract_citations(answer.text, n_sources=n_sources)
        serialized.append(
            {
                "answer_index": answer.answer_index,
                "sentences": [
                    {
                        "index": sentence.index,
                        "citations": list(sentence.citations),
                        "invalid_citations": list(sentence.invalid_citations),
                    }
                    for sentence in sentences
                ],
            }
        )
    return serialized


def _evaluate_answers(
    item: BenchItem,
    answers: Sequence[GeneratedAnswer],
    config: RunnerConfig,
) -> dict[str, Any]:
    """Compute target-source metrics for one item's answers."""
    n_sources = len(item.sources)
    rate_result = citation_rate(
        answers,
        target_index=item.target_index,
        n_sources=n_sources,
    )
    word_count_values: list[float] = []
    pawc_values: list[float] = []
    for answer in answers:
        word_count_scores = word_count_impression(
            answer.text,
            n_sources=n_sources,
            mode=config.metrics.objective_mode,
            word_count_definition=config.metrics.word_count_definition,
        )
        pawc_scores = pawc(
            answer.text,
            n_sources=n_sources,
            mode=config.metrics.objective_mode,
            pos_index_base=config.metrics.pos_index_base,
            word_count_definition=config.metrics.word_count_definition,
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


def _comparison_deltas(
    baseline: Mapping[str, Any],
    optimized: Mapping[str, Any],
) -> dict[str, float]:
    return {
        metric: _metric_value(optimized, metric) - _metric_value(baseline, metric)
        for metric in NUMERIC_METRICS
    }


def _subjective_scores_for_answers(
    item: BenchItem,
    answers: Sequence[GeneratedAnswer],
    *,
    llm: LLMClient,
    model: str,
    scoring: str,
) -> dict[str, Any]:
    """Score *answers* on the seven G-Eval metrics for the target source.

    Returns per-answer scores, per-metric means over non-``None`` scores, and
    the overall mean of per-answer averages (``score``). Failed scores stay
    ``None`` and are excluded from the means.
    """
    metric_names = list(GEVAL_PROMPT_NAMES)
    per_metric_values: dict[str, list[float]] = {metric: [] for metric in metric_names}
    answer_scores: list[dict[str, Any]] = []
    for answer in answers:
        scores = subjective_impression(
            item,
            answer.text,
            source_index=item.target_index,
            llm=llm,
            model=model,
            scoring=scoring,  # type: ignore[arg-type]
        )
        mean = average_subjective_score(scores)
        for metric in metric_names:
            value = scores.get(metric)
            if value is not None:
                per_metric_values[metric].append(value)
        answer_scores.append(
            {
                "answer_index": answer.answer_index,
                "metrics": {metric: scores.get(metric) for metric in metric_names},
                "mean": mean,
            }
        )
    metric_means: dict[str, float | None] = {
        metric: (sum(values) / len(values) if values else None)
        for metric, values in per_metric_values.items()
    }
    valid_means = [entry["mean"] for entry in answer_scores if entry["mean"] is not None]
    score = sum(valid_means) / len(valid_means) if valid_means else None
    return {
        "source_index": item.target_index,
        "answer_count": len(answers),
        "scored_answer_count": len(valid_means),
        "answer_scores": answer_scores,
        "metric_means": metric_means,
        "score": score,
    }


def _subjective_delta(
    baseline: Mapping[str, Any],
    optimized: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the optimized minus baseline G-Eval difference."""
    baseline_score = baseline.get("score")
    optimized_score = optimized.get("score")
    score_delta = (
        float(optimized_score) - float(baseline_score)
        if baseline_score is not None and optimized_score is not None
        else None
    )
    baseline_means = baseline.get("metric_means", {})
    optimized_means = optimized.get("metric_means", {})
    metric_deltas: dict[str, float | None] = {}
    for metric in GEVAL_PROMPT_NAMES:
        baseline_value = baseline_means.get(metric)
        optimized_value = optimized_means.get(metric)
        metric_deltas[metric] = (
            float(optimized_value) - float(baseline_value)
            if baseline_value is not None and optimized_value is not None
            else None
        )
    return {"score": score_delta, "metric_means": metric_deltas}


def _measure_subjective(
    item: BenchItem,
    answers: Sequence[GeneratedAnswer],
    *,
    llm: LLMClient,
    model: str,
    scoring: str,
    tracker: _UsageTracker,
    pricing: PricingTable,
) -> tuple[dict[str, Any], dict[str, int], float | None, float]:
    """Score *answers*, returning scores, usage, cost and wall time."""
    started = time.perf_counter()
    before = tracker.snapshot()
    scores = _subjective_scores_for_answers(
        item,
        answers,
        llm=llm,
        model=model,
        scoring=scoring,
    )
    wall = time.perf_counter() - started
    usage_map = _usage_delta(tracker.snapshot(), before)
    return scores, _aggregate_usage(usage_map), _cost_for_usage(usage_map, pricing), wall


class _ResultWriter:
    """Write one JSON object per line and flush after every record."""

    def __init__(self, handle: TextIO) -> None:
        self._handle = handle
        self.record_count = 0

    def write(self, record: Mapping[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
        self._handle.write(line + "\n")
        self._handle.flush()
        self.record_count += 1


def _new_run_id(started_at: datetime) -> str:
    stamp = started_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _format_error(exc: BaseException) -> str:
    message = str(exc)
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def run_benchmark(
    config: RunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
    *,
    llm: LLMClient | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> RunOutcome:
    """Run the full benchmark pipeline and write manifest/results files.

    Args:
        config: :class:`RunnerConfig` or path to a runner YAML file.
        llm: Optional LLM client used instead of the provider-selected client.
            The cache configured in *config* still wraps it.
        repo_root: Repository root used for Git/uv.lock environment collection.
            Defaults to this repository.

    Returns:
        :class:`RunOutcome` with run paths and the serialized manifest.

    Raises:
        Exception: Any pipeline error is re-raised after ``manifest.json`` is
            written with an ``error`` field and partial ``results.jsonl`` is
            preserved.
    """
    started_at = datetime.now(UTC)
    started_perf = time.perf_counter()
    resolved_config = _coerce_config(config)
    environment = collect_environment(repo_root=repo_root)
    pricing = load_pricing(_resolve_pricing_path(resolved_config))

    run_id = _new_run_id(started_at)
    run_dir = Path(resolved_config.experiments_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    results_path = run_dir / "results.jsonl"
    manifest_path = run_dir / "manifest.json"
    tracker = _UsageTracker()

    def build_manifest(error: str | None) -> RunManifest:
        usage_by_model = tracker.snapshot()
        return RunManifest(
            run_id=run_id,
            started_at=started_at.isoformat(),
            finished_at=datetime.now(UTC).isoformat(),
            git_sha=environment["git_sha"],
            dirty=bool(environment["dirty"]),
            python_version=str(environment["python_version"]),
            uv_lock_sha256=environment["uv_lock_sha256"],
            upstream_commit=str(environment["upstream_commit"]),
            dataset_id=geobench.DATASET_ID,
            dataset_revision=resolved_config.dataset.revision,
            config=resolved_config.to_dict(),
            model=resolved_config.model,
            temperature=resolved_config.temperature,
            n=resolved_config.n,
            seed=resolved_config.dataset.seed,
            usage_total=_aggregate_usage(usage_by_model),
            cost_usd=_cost_for_usage(usage_by_model, pricing),
            wall_time_sec=time.perf_counter() - started_perf,
            error=error,
        )

    try:
        with results_path.open("w", encoding="utf-8") as handle:
            writer = _ResultWriter(handle)
            tracked_llm = create_llm_client(resolved_config, override=llm, tracker=tracker)

            # Step 1: load the GEO-Bench items.
            items = load_geobench(
                split=resolved_config.dataset.split,
                revision=resolved_config.dataset.revision,
                limit=resolved_config.dataset.limit,
                seed=resolved_config.dataset.seed,
            )
            writer.write(
                {
                    "type": "dataset",
                    "step": 1,
                    "dataset_id": geobench.DATASET_ID,
                    "dataset_revision": resolved_config.dataset.revision,
                    "split": resolved_config.dataset.split,
                    "limit": resolved_config.dataset.limit,
                    "seed": resolved_config.dataset.seed,
                    "item_count": len(items),
                    "subjective_enabled": resolved_config.subjective.enabled,
                    "subjective_max_items": resolved_config.subjective.max_items,
                }
            )

            optimizers = create_optimizers(
                resolved_config.optimizers,
                llm=tracked_llm,
                qi_geo=resolved_config.qi_geo,
                diagnostics_dir=run_dir,
            )
            context = make_context(
                model=resolved_config.model,
                temperature=resolved_config.temperature,
                seed=resolved_config.dataset.seed,
            )
            metric_pairs: dict[str, dict[str, list[tuple[float, float]]]] = {
                name: {metric: [] for metric in NUMERIC_METRICS}
                for name in resolved_config.optimizers
            }
            subjective_pairs: dict[str, list[tuple[float, float]]] = {
                name: [] for name in resolved_config.optimizers
            }
            subjective_item_count = 0

            for item_index, item in enumerate(items):
                n_sources = len(item.sources)
                target_index = item.target_index
                subjective_for_item = resolved_config.subjective.enabled and (
                    resolved_config.subjective.max_items is None
                    or item_index < resolved_config.subjective.max_items
                )
                baseline_subjective: dict[str, Any] | None = None
                baseline_subjective_summary: dict[str, Any] | None = None

                # Step 2: baseline answers with the unoptimized target document.
                baseline_started = time.perf_counter()
                baseline_before = tracker.snapshot()
                baseline_answers = generate_answers(
                    item,
                    llm=tracked_llm,
                    model=resolved_config.model,
                    n=resolved_config.n,
                    temperature=resolved_config.temperature,
                    max_tokens=resolved_config.max_tokens,
                )
                baseline_wall = time.perf_counter() - baseline_started
                baseline_usage_map = _usage_delta(tracker.snapshot(), baseline_before)
                baseline_usage = _aggregate_usage(baseline_usage_map)
                baseline_cost = _cost_for_usage(baseline_usage_map, pricing)
                writer.write(
                    {
                        "type": "baseline_answers",
                        "step": 2,
                        "item_id": item.item_id,
                        "target_index": target_index,
                        "n_sources": n_sources,
                        "answers": [_serialize_answer(answer) for answer in baseline_answers],
                        "usage": baseline_usage,
                        "cost_usd": baseline_cost,
                        "wall_time_sec": baseline_wall,
                    }
                )
                _check_budget(tracker, pricing, resolved_config.budget_usd)
                baseline_metrics = _evaluate_answers(item, baseline_answers, resolved_config)
                baseline_citations = _serialize_citations(baseline_answers, n_sources)

                if subjective_for_item:
                    subjective_item_count += 1
                    (
                        baseline_subjective,
                        baseline_subj_usage,
                        baseline_subj_cost,
                        baseline_subj_wall,
                    ) = _measure_subjective(
                        item,
                        baseline_answers,
                        llm=tracked_llm,
                        model=resolved_config.model,
                        scoring=resolved_config.subjective.scoring,
                        tracker=tracker,
                        pricing=pricing,
                    )
                    _check_budget(tracker, pricing, resolved_config.budget_usd)
                    writer.write(
                        {
                            "type": "subjective_baseline",
                            "step": 6,
                            "item_id": item.item_id,
                            "target_index": target_index,
                            "source_index": target_index,
                            "scores": baseline_subjective,
                            "usage": baseline_subj_usage,
                            "cost_usd": baseline_subj_cost,
                            "wall_time_sec": baseline_subj_wall,
                        }
                    )
                    baseline_subjective_summary = {
                        "score": baseline_subjective["score"],
                        "metric_means": baseline_subjective["metric_means"],
                        "answer_count": baseline_subjective["answer_count"],
                        "scored_answer_count": baseline_subjective["scored_answer_count"],
                    }

                for optimizer_name in resolved_config.optimizers:
                    optimizer = optimizers[optimizer_name]
                    optimizer_started = time.perf_counter()
                    optimizer_before = tracker.snapshot()

                    # Step 3: optimize the target source document.
                    optimize_started = time.perf_counter()
                    document = make_document(item, target_index)
                    optimized_document = optimizer.optimize(document, context)
                    optimize_wall = time.perf_counter() - optimize_started
                    optimize_usage_map = _usage_delta(tracker.snapshot(), optimizer_before)
                    optimize_usage = _aggregate_usage(optimize_usage_map)
                    optimize_cost = _cost_for_usage(optimize_usage_map, pricing)
                    writer.write(
                        {
                            "type": "optimized_document",
                            "step": 3,
                            "item_id": item.item_id,
                            "optimizer": optimizer_name,
                            "target_index": target_index,
                            "source_id": optimized_document.source_id,
                            "original_text": document.text,
                            "optimized_text": optimized_document.text,
                            "changed": optimized_document.text != document.text,
                            "usage": optimize_usage,
                            "cost_usd": optimize_cost,
                            "wall_time_sec": optimize_wall,
                        }
                    )
                    _check_budget(tracker, pricing, resolved_config.budget_usd)

                    # Step 4: generate answers for the optimized item.
                    optimized_item = _replace_target_source(item, optimized_document.text)
                    answers_started = time.perf_counter()
                    answers_before = tracker.snapshot()
                    optimized_answers = generate_answers(
                        optimized_item,
                        llm=tracked_llm,
                        model=resolved_config.model,
                        n=resolved_config.n,
                        temperature=resolved_config.temperature,
                        max_tokens=resolved_config.max_tokens,
                    )
                    answers_wall = time.perf_counter() - answers_started
                    answers_usage_map = _usage_delta(tracker.snapshot(), answers_before)
                    answers_usage = _aggregate_usage(answers_usage_map)
                    answers_cost = _cost_for_usage(answers_usage_map, pricing)
                    writer.write(
                        {
                            "type": "optimized_answers",
                            "step": 4,
                            "item_id": item.item_id,
                            "optimizer": optimizer_name,
                            "target_index": target_index,
                            "answers": [_serialize_answer(answer) for answer in optimized_answers],
                            "usage": answers_usage,
                            "cost_usd": answers_cost,
                            "wall_time_sec": answers_wall,
                        }
                    )
                    _check_budget(tracker, pricing, resolved_config.budget_usd)

                    # Step 5: citation extraction for baseline and optimized answers.
                    optimized_citations = _serialize_citations(optimized_answers, n_sources)
                    writer.write(
                        {
                            "type": "citations",
                            "step": 5,
                            "item_id": item.item_id,
                            "optimizer": optimizer_name,
                            "target_index": target_index,
                            "baseline": baseline_citations,
                            "optimized": optimized_citations,
                        }
                    )

                    # Step 6: evaluate target-document metrics.
                    optimized_metrics = _evaluate_answers(item, optimized_answers, resolved_config)
                    writer.write(
                        {
                            "type": "evaluation",
                            "step": 6,
                            "item_id": item.item_id,
                            "optimizer": optimizer_name,
                            "target_index": target_index,
                            "baseline": baseline_metrics,
                            "optimized": optimized_metrics,
                        }
                    )

                    segment_costs: list[float | None] = [optimize_cost, answers_cost]
                    if subjective_for_item and baseline_subjective is not None:
                        assert baseline_subjective_summary is not None
                        (
                            optimized_subjective,
                            optimized_subj_usage,
                            optimized_subj_cost,
                            optimized_subj_wall,
                        ) = _measure_subjective(
                            item,
                            optimized_answers,
                            llm=tracked_llm,
                            model=resolved_config.model,
                            scoring=resolved_config.subjective.scoring,
                            tracker=tracker,
                            pricing=pricing,
                        )
                        _check_budget(tracker, pricing, resolved_config.budget_usd)
                        delta = _subjective_delta(baseline_subjective, optimized_subjective)
                        writer.write(
                            {
                                "type": "subjective",
                                "step": 6,
                                "item_id": item.item_id,
                                "optimizer": optimizer_name,
                                "target_index": target_index,
                                "source_index": target_index,
                                "baseline": baseline_subjective_summary,
                                "optimized": optimized_subjective,
                                "delta": delta,
                                "usage": optimized_subj_usage,
                                "cost_usd": optimized_subj_cost,
                                "wall_time_sec": optimized_subj_wall,
                            }
                        )
                        segment_costs.append(optimized_subj_cost)
                        if (
                            baseline_subjective["score"] is not None
                            and optimized_subjective["score"] is not None
                        ):
                            subjective_pairs[optimizer_name].append(
                                (
                                    float(baseline_subjective["score"]),
                                    float(optimized_subjective["score"]),
                                )
                            )

                    # Step 7: per-item comparison and unit result record.
                    segment_usage_map = _usage_delta(tracker.snapshot(), optimizer_before)
                    segment_usage = _aggregate_usage(segment_usage_map)
                    segment_cost = _combine_costs(segment_costs)
                    segment_wall = time.perf_counter() - optimizer_started
                    writer.write(
                        {
                            "type": "comparison",
                            "step": 7,
                            "item_id": item.item_id,
                            "optimizer": optimizer_name,
                            "target_index": target_index,
                            "baseline": baseline_metrics,
                            "optimized": optimized_metrics,
                            "delta": _comparison_deltas(baseline_metrics, optimized_metrics),
                            "usage": segment_usage,
                            "cost_usd": segment_cost,
                            "wall_time_sec": segment_wall,
                            "baseline_usage": baseline_usage,
                            "baseline_cost_usd": baseline_cost,
                            "baseline_wall_time_sec": baseline_wall,
                        }
                    )
                    for metric in NUMERIC_METRICS:
                        metric_pairs[optimizer_name][metric].append(
                            (
                                _metric_value(baseline_metrics, metric),
                                _metric_value(optimized_metrics, metric),
                            )
                        )

            # Step 7 (run level): derived metrics across items per optimizer.
            for optimizer_name in resolved_config.optimizers:
                for metric in NUMERIC_METRICS:
                    pairs = metric_pairs[optimizer_name][metric]
                    if pairs:
                        baseline_values = [baseline for baseline, _ in pairs]
                        optimized_values = [optimized for _, optimized in pairs]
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
                    writer.write(
                        {
                            "type": "derived_metrics",
                            "step": 7,
                            "optimizer": optimizer_name,
                            "metric": metric,
                            "item_count": len(pairs),
                            "values": values,
                        }
                    )

            if resolved_config.subjective.enabled:
                for optimizer_name in resolved_config.optimizers:
                    pairs = subjective_pairs[optimizer_name]
                    if pairs:
                        baseline_values = [baseline for baseline, _ in pairs]
                        optimized_values = [optimized for _, optimized in pairs]
                        subjective_values: dict[str, float | None] = {
                            "mean_gain": mean_gain(baseline_values, optimized_values),
                            "win_tie_rate": win_tie_rate(baseline_values, optimized_values),
                            "worst_case_performance": worst_case_performance(
                                baseline_values, optimized_values
                            ),
                            "downside_risk": downside_risk(baseline_values, optimized_values),
                        }
                    else:
                        subjective_values = {
                            "mean_gain": None,
                            "win_tie_rate": None,
                            "worst_case_performance": None,
                            "downside_risk": None,
                        }
                    writer.write(
                        {
                            "type": "derived_metrics",
                            "step": 7,
                            "optimizer": optimizer_name,
                            "metric": "subjective",
                            "item_count": len(pairs),
                            "values": subjective_values,
                        }
                    )

            # Step 8: final summary record; manifest is written after closing.
            total_usage_map = tracker.snapshot()
            total_usage = _aggregate_usage(total_usage_map)
            total_cost = _cost_for_usage(total_usage_map, pricing)
            total_wall = time.perf_counter() - started_perf
            writer.write(
                {
                    "type": "summary",
                    "step": 8,
                    "run_id": run_id,
                    "dataset_id": geobench.DATASET_ID,
                    "dataset_revision": resolved_config.dataset.revision,
                    "item_count": len(items),
                    "optimizers": list(resolved_config.optimizers),
                    "subjective_enabled": resolved_config.subjective.enabled,
                    "subjective_item_count": subjective_item_count,
                    "usage_total": total_usage,
                    "cost_usd": total_cost,
                    "wall_time_sec": total_wall,
                }
            )
    except BaseException as exc:
        manifest = build_manifest(error=_format_error(exc))
        write_manifest(manifest_path, manifest)
        raise

    manifest = build_manifest(error=None)
    write_manifest(manifest_path, manifest)
    return RunOutcome(
        run_id=run_id,
        run_dir=run_dir,
        manifest_path=manifest_path,
        results_path=results_path,
        manifest=manifest,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the QI-GEO benchmark pipeline (Phase 6 steps 1-8)."
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"runner configuration YAML (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the configuration without running the pipeline",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="override dataset.limit for this run (small-scale validation)",
    )
    parser.add_argument(
        "--experiments-dir",
        default=None,
        help="override experiments_dir for this run",
    )
    return parser


def _dry_run(
    config_path: str,
    *,
    limit: int | None = None,
    experiments_dir: str | None = None,
) -> int:
    config = apply_overrides(
        load_config(config_path),
        limit=limit,
        experiments_dir=experiments_dir,
    )
    budget = "null" if config.budget_usd is None else f"{config.budget_usd:g}"
    print(
        f"dry_run=true model={config.model} optimizers={','.join(config.optimizers)} "
        f"n={config.n} max_tokens={config.max_tokens} "
        f"dataset_limit={config.dataset.limit} dataset_seed={config.dataset.seed} "
        f"subjective_enabled={str(config.subjective.enabled).lower()} "
        f"subjective_max_items={config.subjective.max_items} "
        f"budget_usd={budget} "
        f"qi_geo_max_gaps={config.qi_geo.config.max_gaps} "
        f"qi_geo_diagnostics={str(config.qi_geo.diagnostics).lower()} "
        f"experiments_dir={config.experiments_dir}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/runner.py --config ...``."""
    args = build_parser().parse_args(argv)
    try:
        if args.dry_run:
            return _dry_run(
                args.config,
                limit=args.limit,
                experiments_dir=args.experiments_dir,
            )
        config = apply_overrides(
            load_config(args.config),
            limit=args.limit,
            experiments_dir=args.experiments_dir,
        )
        outcome = run_benchmark(config)
    except Exception as exc:
        print(f"runner error: {_format_error(exc)}", file=sys.stderr)
        return 1
    print(
        f"run_id={outcome.run_id} manifest={outcome.manifest_path} results={outcome.results_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
