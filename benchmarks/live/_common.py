"""Shared helpers for the live validation runners (issue #3, #4).

Both ``benchmarks.live.runner`` (live citation measurement) and
``benchmarks.live.pool_runner`` (fixed-pool GEO comparison) validate YAML
configurations, write JSONL results with a crash-safe manifest, track token
usage per reported model, and render Japanese Markdown reports. Keeping those
mechanics here gives both runners one rule for configuration validation, cost
accounting, and output files.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import uuid
import warnings
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO

from benchmarks.metrics.cost import PricingTable, execution_cost
from qigeo.llm.base import LLMClient, LLMResponse, Usage
from qigeo.llm.web_search import WebSearchAnswer
from qigeo.manifest import REPO_ROOT


class ConfigError(ValueError):
    """Raised when a live runner configuration file is invalid or unsupported."""


class WebSearchClient(Protocol):
    """Client interface for live web search answers (``OpenAIWebSearchClient``)."""

    def answer(self, query: str, *, model: str) -> WebSearchAnswer: ...


def reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], context: str) -> None:
    """Raise :class:`ConfigError` when *mapping* has keys outside *allowed*."""
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ConfigError(f"unknown key(s) in {context}: {', '.join(unknown)}")


def section(
    data: Mapping[str, Any],
    key: str,
    allowed: frozenset[str],
) -> Mapping[str, Any]:
    """Return an optional nested mapping section, rejecting unknown keys."""
    raw = data.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{key} must be a mapping")
    reject_unknown(raw, allowed, key)
    return raw


def as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be a boolean, got {value!r}")
    return value


def as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def as_number(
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


def as_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be a non-empty string, got {value!r}")
    return value


def as_optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return as_str(value, name)


def resolve_repo_path(value: str) -> Path:
    """Resolve *value* against the current directory, then the repository root."""
    path = Path(value)
    if path.is_absolute() or path.exists():
        return path
    candidate = REPO_ROOT / path
    if candidate.exists():
        return candidate
    return path


class BudgetExceededError(RuntimeError):
    """Raised when a live run is projected or observed to exceed its budget."""


class UsageTracker:
    """Accumulate token usage per reported model and count tracked provider calls.

    :meth:`record` is called once per response from an actual provider call
    when the client is wrapped as ``CachedLLMClient(TrackingLLMClient(provider))``
    (cache hits bypass the wrapper), so :attr:`call_count` counts recorded
    provider responses. Callers that also record non-LLM usage through
    :meth:`record` (the pool runner records web search answers) include those
    records in the count.
    """

    def __init__(self) -> None:
        self._usage: dict[str, list[int]] = {}
        self._call_count = 0

    @property
    def call_count(self) -> int:
        """Number of recorded provider responses so far."""
        return self._call_count

    def record(self, model: str, usage: Usage) -> None:
        self._call_count += 1
        totals = self._usage.setdefault(model, [0, 0, 0])
        totals[0] += usage.prompt_tokens
        totals[1] += usage.completion_tokens
        totals[2] += usage.total_tokens

    def snapshot(self) -> dict[str, tuple[int, int, int]]:
        return {model: (values[0], values[1], values[2]) for model, values in self._usage.items()}


class TrackingLLMClient:
    """Record usage from every response returned by the wrapped client.

    Only actual provider calls are recorded: :class:`~qigeo.llm.cache.CachedLLMClient`
    is layered around this wrapper, so cache hits bypass both the provider and
    the usage/cost accounting.
    """

    def __init__(self, client: LLMClient, tracker: UsageTracker) -> None:
        self._client = client
        self._tracker = tracker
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
        self._tracker.record(response.model, response.usage)
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def provider_name(client: object) -> str:
    provider = getattr(client, "provider", None)
    if isinstance(provider, str) and provider:
        return provider
    return type(client).__name__


def usage_delta(
    after: Mapping[str, tuple[int, int, int]],
    before: Mapping[str, tuple[int, int, int]],
) -> dict[str, tuple[int, int, int]]:
    """Return ``after - before`` per model (missing models count as zero)."""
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


def aggregate_usage(usage_by_model: Mapping[str, tuple[int, int, int]]) -> dict[str, int]:
    return {
        "prompt_tokens": sum(values[0] for values in usage_by_model.values()),
        "completion_tokens": sum(values[1] for values in usage_by_model.values()),
        "total_tokens": sum(values[2] for values in usage_by_model.values()),
    }


def estimate_call_cost(
    *,
    prompt_chars: int,
    completion_tokens: int,
    model: str,
    pricing: PricingTable,
) -> float | None:
    """Conservative USD estimate for one call (1 prompt character = 1 token)."""
    entry = pricing.lookup(model)
    if entry is None:
        return None
    return (
        prompt_chars * entry.prompt_per_million / 1_000_000
        + completion_tokens * entry.completion_per_million / 1_000_000
    )


def cost_for_usage(
    usage_by_model: Mapping[str, tuple[int, int, int]],
    pricing: PricingTable,
    *,
    warn: bool = True,
) -> float | None:
    """Sum :func:`execution_cost` over models; any unpriced model yields ``None``."""
    total = 0.0
    for model in sorted(usage_by_model):
        prompt_tokens, completion_tokens, total_tokens = usage_by_model[model]
        usage = Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
        if warn:
            cost = execution_cost(usage, model, pricing)
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                cost = execution_cost(usage, model, pricing)
        if cost is None:
            return None
        total += cost
    return total


def check_budget_after_call(
    tracker: UsageTracker,
    pricing: PricingTable,
    budget_usd: float,
) -> None:
    """Raise :class:`BudgetExceededError` when observed cost exceeds *budget_usd*.

    A model without a pricing entry yields ``None`` (unknown cost), so the check
    is skipped for that model; callers record the skipped reason in the manifest.
    """
    spent = cost_for_usage(tracker.snapshot(), pricing, warn=False)
    if spent is not None and spent > budget_usd:
        raise BudgetExceededError(
            f"observed cost_usd {spent:.6f} exceeds budget_usd {budget_usd:.6f}"
        )


class JsonlWriter:
    """Write one JSON object per line and flush after every record."""

    def __init__(self, handle: TextIO) -> None:
        self._handle = handle
        self.record_count = 0

    def write(self, record: Mapping[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
        self._handle.write(line + "\n")
        self._handle.flush()
        self.record_count += 1


def write_json_atomic(path: Path, data: Mapping[str, Any]) -> Path:
    """Write *data* atomically as pretty-printed JSON (like ``write_manifest``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def new_run_id(started_at: datetime) -> str:
    stamp = started_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def format_error(exc: BaseException) -> str:
    message = str(exc)
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def format_rate(count: int, total: int) -> str:
    if total == 0:
        return "0/0 (n/a)"
    return f"{count}/{total} ({100.0 * count / total:.1f}%)"


def format_optional_float(value: float | None, digits: int) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def format_cost(value: float | None) -> str:
    if value is None:
        return "null（単価未登録）"
    return f"{value:.6f}"


__all__ = [
    "BudgetExceededError",
    "ConfigError",
    "JsonlWriter",
    "TrackingLLMClient",
    "UsageTracker",
    "WebSearchClient",
    "aggregate_usage",
    "as_bool",
    "as_int",
    "as_number",
    "as_optional_str",
    "as_str",
    "check_budget_after_call",
    "cost_for_usage",
    "estimate_call_cost",
    "format_cost",
    "format_error",
    "format_optional_float",
    "format_rate",
    "mean",
    "new_run_id",
    "provider_name",
    "reject_unknown",
    "resolve_repo_path",
    "section",
    "sha256_text",
    "usage_delta",
    "write_json_atomic",
]
