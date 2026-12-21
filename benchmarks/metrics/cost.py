"""Execution cost from token usage and a model pricing table (T4-7).

Pricing is defined in ``configs/pricing.yaml`` as USD per 1,000,000 tokens,
with an optional price for hosted ``web_search`` tool calls (USD per 1,000
calls, which is the unit OpenAI's pricing uses):

.. code-block:: yaml

    # Keys under `models` are exact model IDs passed to LLMClient.complete().
    web_search_per_1000_calls_usd: 10.0  # optional default for all models
    models:
      <model-id>:
        prompt_per_million: 0.15      # USD per 1M prompt tokens
        completion_per_million: 0.60  # USD per 1M completion tokens
        web_search_per_1000_calls_usd: 10.0  # optional per-model override

Models absent from the table are allowed only when they consumed no billable
tokens. :func:`execution_cost` applies these rules:

- Token cost is ``prompt_tokens * prompt_per_million / 1_000_000 +
  completion_tokens * completion_per_million / 1_000_000``. ``total_tokens``
  is not billed separately.
- When both ``prompt_tokens`` and ``completion_tokens`` are zero, token cost is
  ``0.0`` without a pricing lookup. ``FakeLLMClient`` reports zero usage for
  every call, so its cost is ``0.0`` even for a model with no entry.
- ``web_search_calls`` (keyword-only, default ``0`` for backward
  compatibility) adds ``web_search_calls * web_search_per_call_usd``. A model's
  own ``web_search_per_1000_calls_usd`` overrides the table default. ``None``
  means the call count is unknown. A positive count without a configured rate,
  or an unknown count, emits a :class:`UserWarning` and returns ``None``.
- When a model has nonzero billable tokens but no pricing entry,
  :func:`execution_cost` emits a :class:`UserWarning` and returns ``None``.
- Negative or non-finite token counts / prices raise :class:`ValueError`;
  malformed pricing files raise :class:`ValueError`.
"""

from __future__ import annotations

import math
import os
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from qigeo.llm.base import Usage

DEFAULT_PRICING_PATH = Path(__file__).resolve().parents[2] / "configs" / "pricing.yaml"
TOKENS_PER_MILLION = 1_000_000.0
WEB_SEARCH_CALLS_PER_THOUSAND = 1_000.0


@dataclass(frozen=True)
class ModelPricing:
    """USD prices for one model (per 1M tokens and optional web_search calls)."""

    prompt_per_million: float
    completion_per_million: float
    web_search_per_1000_calls_usd: float | None = None


def _validate_price(value: Any, field: str, *, model: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"pricing for {model!r}: {field} must be a number, got {value!r}")
    price = float(value)
    if not math.isfinite(price) or price < 0.0:
        raise ValueError(
            f"pricing for {model!r}: {field} must be a finite non-negative number, got {value!r}"
        )
    return price


def _parse_model_pricing(entry: Any, *, model: str, source: str | Path) -> ModelPricing:
    if not isinstance(entry, Mapping):
        raise ValueError(f"pricing entry for {model!r} in {source} must be a mapping")
    required = {"prompt_per_million", "completion_per_million"}
    allowed = required | {"web_search_per_1000_calls_usd"}
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise ValueError(
            f"pricing entry for {model!r} in {source} has unknown key(s): {', '.join(unknown)}"
        )
    missing = sorted(required - set(entry))
    if missing:
        raise ValueError(
            f"pricing entry for {model!r} in {source} is missing: {', '.join(missing)}"
        )
    web_search_rate: float | None = None
    if "web_search_per_1000_calls_usd" in entry:
        web_search_rate = _validate_price(
            entry["web_search_per_1000_calls_usd"],
            "web_search_per_1000_calls_usd",
            model=model,
        )
    return ModelPricing(
        prompt_per_million=_validate_price(
            entry["prompt_per_million"], "prompt_per_million", model=model
        ),
        completion_per_million=_validate_price(
            entry["completion_per_million"], "completion_per_million", model=model
        ),
        web_search_per_1000_calls_usd=web_search_rate,
    )


@dataclass(frozen=True)
class PricingTable:
    """Mapping from exact model ID to :class:`ModelPricing` plus a default rate."""

    models: Mapping[str, ModelPricing]
    web_search_per_1000_calls_usd: float | None = None

    def lookup(self, model: str) -> ModelPricing | None:
        return self.models.get(model)

    def web_search_per_call_usd(self, model: str) -> float | None:
        """Return USD per ``web_search`` tool call for *model*, or ``None``.

        A model entry's ``web_search_per_1000_calls_usd`` overrides the table
        default. Models without a token pricing entry still use the table
        default because the hosted tool price does not depend on token rates.
        """
        entry = self.models.get(model)
        rate = (
            entry.web_search_per_1000_calls_usd
            if entry is not None and entry.web_search_per_1000_calls_usd is not None
            else self.web_search_per_1000_calls_usd
        )
        if rate is None:
            return None
        return rate / WEB_SEARCH_CALLS_PER_THOUSAND


def load_pricing(path: str | os.PathLike[str] | None = None) -> PricingTable:
    """Load a pricing YAML file into a :class:`PricingTable`.

    Args:
        path: Pricing YAML path. Defaults to ``configs/pricing.yaml`` in this
            repository.

    Returns:
        A :class:`PricingTable` (empty ``models`` when the file has no entries).

    Raises:
        OSError: If *path* cannot be read.
        ValueError: If the YAML is malformed or an entry is invalid.
    """
    pricing_path = Path(path) if path is not None else DEFAULT_PRICING_PATH
    try:
        data = yaml.safe_load(pricing_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid pricing YAML in {pricing_path}: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise ValueError(f"pricing file {pricing_path} must contain a mapping")
    allowed_top = {"models", "web_search_per_1000_calls_usd"}
    unknown_top = sorted(set(data) - allowed_top)
    if unknown_top:
        raise ValueError(
            f"pricing file {pricing_path} has unknown top-level key(s): {', '.join(unknown_top)}"
        )
    default_web_search_rate: float | None = None
    if "web_search_per_1000_calls_usd" in data:
        default_web_search_rate = _validate_price(
            data["web_search_per_1000_calls_usd"],
            "web_search_per_1000_calls_usd",
            model="(top-level)",
        )
    raw_models = data.get("models", {})
    if raw_models is None:
        raw_models = {}
    if not isinstance(raw_models, Mapping):
        raise ValueError(f"pricing file {pricing_path}: 'models' must be a mapping")
    models: dict[str, ModelPricing] = {}
    for model, entry in raw_models.items():
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f"pricing file {pricing_path}: model keys must be non-empty strings")
        models[model] = _parse_model_pricing(entry, model=model, source=pricing_path)
    return PricingTable(models=models, web_search_per_1000_calls_usd=default_web_search_rate)


def _coerce_pricing(
    pricing: PricingTable | Mapping[str, Any] | None,
) -> PricingTable:
    if pricing is None:
        return load_pricing()
    if isinstance(pricing, PricingTable):
        return pricing
    if not isinstance(pricing, Mapping):
        raise TypeError("pricing must be a PricingTable, a mapping, or None")
    models: dict[str, ModelPricing] = {}
    for model, entry in pricing.items():
        if not isinstance(model, str) or not model.strip():
            raise ValueError("pricing model keys must be non-empty strings")
        if isinstance(entry, ModelPricing):
            _validate_price(entry.prompt_per_million, "prompt_per_million", model=model)
            _validate_price(entry.completion_per_million, "completion_per_million", model=model)
            if entry.web_search_per_1000_calls_usd is not None:
                _validate_price(
                    entry.web_search_per_1000_calls_usd,
                    "web_search_per_1000_calls_usd",
                    model=model,
                )
            models[model] = entry
        else:
            models[model] = _parse_model_pricing(entry, model=model, source="pricing mapping")
    return PricingTable(models=models)


def _usage_tokens(usage: Any) -> tuple[int, int]:
    if isinstance(usage, Mapping):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
    else:
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
    tokens: list[int] = []
    for name, value in (
        ("prompt_tokens", prompt_tokens),
        ("completion_tokens", completion_tokens),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"usage.{name} must be an integer, got {value!r}")
        if value < 0:
            raise ValueError(f"usage.{name} must be non-negative, got {value}")
        tokens.append(value)
    return tokens[0], tokens[1]


def _validate_web_search_calls(calls: Any) -> int | None:
    if calls is None:
        return None
    if isinstance(calls, bool) or not isinstance(calls, int):
        raise ValueError(f"web_search_calls must be an integer or None, got {calls!r}")
    if calls < 0:
        raise ValueError(f"web_search_calls must be non-negative, got {calls}")
    return calls


def _validate_model(model: Any) -> str:
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"model must be a non-empty string, got {model!r}")
    return model


def web_search_call_cost(
    calls: int | None,
    model: str,
    pricing: PricingTable | Mapping[str, Any] | None = None,
    *,
    warn: bool = True,
) -> float | None:
    """Return the USD cost of *calls* hosted ``web_search`` tool calls.

    ``None`` means the call count is unknown and yields ``None`` (with a
    :class:`UserWarning` when *warn* is true). Zero calls cost ``0.0`` without
    requiring a configured rate. A positive count without a configured
    ``web_search_per_1000_calls_usd`` (model override or table default) yields
    ``None`` with a warning.
    """
    validated_calls = _validate_web_search_calls(calls)
    validated_model = _validate_model(model)
    if validated_calls is None:
        if warn:
            warnings.warn(
                f"web_search_calls is unknown for model {validated_model!r}; "
                "execution_cost is None",
                UserWarning,
                stacklevel=2,
            )
        return None
    if validated_calls == 0:
        return 0.0
    table = _coerce_pricing(pricing)
    rate = table.web_search_per_call_usd(validated_model)
    if rate is None:
        if warn:
            warnings.warn(
                f"no web_search per-call price for model {validated_model!r} "
                f"(web_search_calls={validated_calls}); execution_cost is None",
                UserWarning,
                stacklevel=2,
            )
        return None
    return validated_calls * rate


def execution_cost(
    usage: Usage,
    model: str,
    pricing: PricingTable | Mapping[str, Any] | None = None,
    *,
    web_search_calls: int | None = 0,
) -> float | None:
    """Return the USD execution cost of *usage* plus hosted web_search calls.

    Args:
        usage: Token usage with ``prompt_tokens`` and ``completion_tokens``
            (for example :class:`qigeo.llm.base.Usage`). Negative or
            non-integer counts raise :class:`ValueError`.
        model: Exact model identifier used for the request.
        pricing: :class:`PricingTable`, a mapping from model ID to
            :class:`ModelPricing`/price mapping, or ``None`` to load the
            default ``configs/pricing.yaml``.
        web_search_calls: Number of hosted ``web_search`` tool calls. ``0``
            (the default, preserving token-only callers) adds nothing.
            ``None`` means the count is unknown and yields ``None`` with a
            warning. A positive count requires a configured
            ``web_search_per_1000_calls_usd``.

    Returns:
        USD cost as a float, ``0.0`` when both token usage and web search
        calls are zero, or ``None`` (with a :class:`UserWarning`) when the
        model/call pricing is unavailable or the call count is unknown.

    Raises:
        ValueError: If usage counts, call counts, or prices are invalid.
        TypeError: If *pricing* has an unsupported type.
    """
    prompt_tokens, completion_tokens = _usage_tokens(usage)
    validated_model = _validate_model(model)
    validated_calls = _validate_web_search_calls(web_search_calls)
    if validated_calls is None:
        warnings.warn(
            f"web_search_calls is unknown for model {validated_model!r}; execution_cost is None",
            UserWarning,
            stacklevel=2,
        )
        return None
    if prompt_tokens == 0 and completion_tokens == 0 and validated_calls == 0:
        return 0.0
    table = _coerce_pricing(pricing)
    total = 0.0
    if prompt_tokens != 0 or completion_tokens != 0:
        entry = table.lookup(validated_model)
        if entry is None:
            warnings.warn(
                f"no pricing entry for model {validated_model!r}; execution_cost is None "
                f"(prompt_tokens={prompt_tokens}, completion_tokens={completion_tokens})",
                UserWarning,
                stacklevel=2,
            )
            return None
        total += (
            prompt_tokens * entry.prompt_per_million / TOKENS_PER_MILLION
            + completion_tokens * entry.completion_per_million / TOKENS_PER_MILLION
        )
    if validated_calls > 0:
        rate = table.web_search_per_call_usd(validated_model)
        if rate is None:
            warnings.warn(
                f"no web_search per-call price for model {validated_model!r} "
                f"(web_search_calls={validated_calls}); execution_cost is None",
                UserWarning,
                stacklevel=2,
            )
            return None
        total += validated_calls * rate
    return total


__all__ = [
    "DEFAULT_PRICING_PATH",
    "TOKENS_PER_MILLION",
    "WEB_SEARCH_CALLS_PER_THOUSAND",
    "ModelPricing",
    "PricingTable",
    "execution_cost",
    "load_pricing",
    "web_search_call_cost",
]
