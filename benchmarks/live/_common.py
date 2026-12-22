"""Shared helpers for the live validation runners (issue #3, #4).

``benchmarks.live.runner`` (live citation measurement),
``benchmarks.live.pool_runner`` (fixed-pool GEO comparison) and
``benchmarks.live.page_report`` (any page URL) validate their inputs, write
JSONL results with a crash-safe manifest, track token usage per reported
model, and render Japanese Markdown reports. Keeping those mechanics here
gives the runners one rule for configuration validation, cost accounting,
LLM/web_search client construction, and output files.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import uuid
import warnings
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO

from benchmarks.metrics.cost import PricingTable, execution_cost, web_search_call_cost
from qigeo.llm.base import LLMClient, LLMResponse, Usage
from qigeo.llm.web_search import OpenAIWebSearchClient, WebSearchAnswer
from qigeo.manifest import REPO_ROOT


class ConfigError(ValueError):
    """Raised when a live runner configuration file is invalid or unsupported."""


class WebSearchClient(Protocol):
    """Client interface for live web search answers (``OpenAIWebSearchClient``)."""

    def answer(self, query: str, *, model: str) -> WebSearchAnswer: ...


def create_web_search_client(
    *,
    timeout_sec: float,
    max_attempts: int,
    client_class: Callable[..., WebSearchClient] = OpenAIWebSearchClient,
    force_search: bool = False,
) -> WebSearchClient:
    """Build the hosted ``web_search`` client used by the live runners.

    ``client_class`` is passed by the caller so that tests can replace the
    class in the calling module (``runner.OpenAIWebSearchClient``) and assert
    the timeout / retry settings without touching the network.
    """
    kwargs: dict[str, Any] = {"timeout": timeout_sec, "max_attempts": max_attempts}
    if force_search:
        # Passed only when requested so callers that build the client with
        # the original two arguments keep working unchanged.
        kwargs["force_search"] = True
    return client_class(**kwargs)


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
        self._web_search_calls: dict[str, int] = {}
        self._web_search_unknown = False
        self._web_search_sources: set[str] = set()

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

    def record_web_search(
        self,
        model: str,
        calls: int | None,
        source: str | None = None,
    ) -> None:
        """Record hosted ``web_search`` tool calls reported by *model*.

        ``calls=None`` marks the total as unknown (cost stays ``None`` until
        the caller resolves it, which does not happen mid-run).
        """
        if calls is None:
            self._web_search_unknown = True
            self._web_search_sources.add(source or "unknown")
            return
        if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
            raise ValueError(f"web_search_calls must be a non-negative integer or None: {calls!r}")
        self._web_search_calls[model] = self._web_search_calls.get(model, 0) + calls
        if source:
            self._web_search_sources.add(source)

    @property
    def web_search_calls_unknown(self) -> bool:
        return self._web_search_unknown

    def web_search_calls(self) -> int | None:
        """Total recorded sampled ``web_search`` calls, or ``None`` if unknown."""
        if self._web_search_unknown:
            return None
        return sum(self._web_search_calls.values())

    def web_search_calls_by_model(self) -> dict[str, int]:
        return dict(self._web_search_calls)

    def web_search_calls_source(self) -> str | None:
        if not self._web_search_sources:
            return None
        if len(self._web_search_sources) == 1:
            return next(iter(self._web_search_sources))
        return "mixed"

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


class BudgetGuardLLMClient:
    """Check observed provider cost after every actual LLM response.

    Only actual provider calls reach the guard: :class:`~qigeo.llm.cache.CachedLLMClient`
    is layered around this wrapper, so cache hits bypass the budget check, as
    they bypass the provider and the usage/cost accounting.

    Once the budget is exceeded the guard stays exceeded: later ``complete``
    calls raise :class:`BudgetExceededError` without calling the provider, so
    a caller that catches the error per call (the QI-GEO stages record a
    failing chunk instead of aborting the run) cannot spend more than the
    budget.
    """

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
        self._exceeded: BudgetExceededError | None = None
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
        if self._exceeded is not None:
            raise self._exceeded
        response = self._client.complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )
        try:
            check_budget_after_call(self._tracker, self._pricing, self._budget_usd)
        except BudgetExceededError as exc:
            self._exceeded = exc
            raise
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
    web_search_calls: int | None = 0,
    web_search_model: str | None = None,
) -> float | None:
    """Sum :func:`execution_cost` over models plus optional web_search calls.

    ``web_search_calls=0`` (the default) returns the token-only total for
    backward compatibility. ``None`` means the count is unknown and yields
    ``None`` with a warning. A positive count is attributed to
    *web_search_model* (or the sole model in *usage_by_model*).
    """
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
    if web_search_calls is not None and (
        isinstance(web_search_calls, bool) or not isinstance(web_search_calls, int)
    ):
        raise ValueError(f"web_search_calls must be an integer or None: {web_search_calls!r}")
    if web_search_calls == 0:
        return total
    if web_search_calls is None:
        if warn:
            warnings.warn("web_search_calls is unknown; cost is None", UserWarning, stacklevel=2)
        return None
    if web_search_calls < 0:
        raise ValueError(f"web_search_calls must be non-negative: {web_search_calls}")
    search_model = web_search_model
    if search_model is None:
        models = sorted(usage_by_model)
        if len(models) == 1:
            search_model = models[0]
        else:
            if warn:
                warnings.warn(
                    "web_search_model is required to price web_search calls for multiple models",
                    UserWarning,
                    stacklevel=2,
                )
            return None
    search_cost = web_search_call_cost(web_search_calls, search_model, pricing, warn=warn)
    if search_cost is None:
        return None
    return total + search_cost


def web_search_cost_for_tracker(
    tracker: UsageTracker,
    pricing: PricingTable,
    *,
    warn: bool = False,
) -> float | None:
    """Return the recorded ``web_search`` call cost of *tracker*.

    Zero recorded calls cost ``0.0``. An unknown call count or a model without
    a ``web_search`` rate yields ``None`` (with a warning when *warn* is true).
    """
    if tracker.web_search_calls_unknown:
        if warn:
            warnings.warn("web_search_calls is unknown; cost is None", UserWarning, stacklevel=2)
        return None
    total = 0.0
    for model, calls in sorted(tracker.web_search_calls_by_model().items()):
        if calls == 0:
            continue
        search_cost = web_search_call_cost(calls, model, pricing, warn=warn)
        if search_cost is None:
            return None
        total += search_cost
    return total


def cost_for_tracker(
    tracker: UsageTracker,
    pricing: PricingTable,
    *,
    warn: bool = False,
) -> float | None:
    """Return token cost plus recorded web_search call cost for *tracker*."""
    total = cost_for_usage(tracker.snapshot(), pricing, warn=warn)
    if total is None:
        return None
    search_total = web_search_cost_for_tracker(tracker, pricing, warn=warn)
    if search_total is None:
        return None
    return total + search_total


def check_budget_after_call(
    tracker: UsageTracker,
    pricing: PricingTable,
    budget_usd: float,
) -> None:
    """Raise :class:`BudgetExceededError` when observed cost exceeds *budget_usd*.

    A model without a pricing entry (or unknown web_search call count) yields
    ``None`` (unknown cost), so the check is skipped; callers record the skipped
    reason in the manifest.
    """
    spent = cost_for_tracker(tracker, pricing, warn=False)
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
    "BudgetGuardLLMClient",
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
    "cost_for_tracker",
    "cost_for_usage",
    "create_web_search_client",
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
    "web_search_cost_for_tracker",
    "write_json_atomic",
]
