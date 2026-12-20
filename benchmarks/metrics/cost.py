"""Execution cost from token usage and a model pricing table (T4-7).

Pricing is defined in ``configs/pricing.yaml`` as USD per 1,000,000 tokens:

.. code-block:: yaml

    # Keys under `models` are exact model IDs passed to LLMClient.complete().
    models:
      <model-id>:
        prompt_per_million: 0.15      # USD per 1M prompt tokens
        completion_per_million: 0.60  # USD per 1M completion tokens

Models absent from the table are allowed only when they consumed no billable
tokens. :func:`execution_cost` applies these rules:

- Cost is ``prompt_tokens * prompt_per_million / 1_000_000 +
  completion_tokens * completion_per_million / 1_000_000``. ``total_tokens``
  is not billed separately.
- When both ``prompt_tokens`` and ``completion_tokens`` are zero, the cost is
  ``0.0`` without a pricing lookup. ``FakeLLMClient`` reports zero usage for
  every call, so its cost is ``0.0`` even for a model with no entry.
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


@dataclass(frozen=True)
class ModelPricing:
    """USD price per 1,000,000 tokens for one model."""

    prompt_per_million: float
    completion_per_million: float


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
    allowed = {"prompt_per_million", "completion_per_million"}
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise ValueError(
            f"pricing entry for {model!r} in {source} has unknown key(s): {', '.join(unknown)}"
        )
    missing = sorted(allowed - set(entry))
    if missing:
        raise ValueError(
            f"pricing entry for {model!r} in {source} is missing: {', '.join(missing)}"
        )
    return ModelPricing(
        prompt_per_million=_validate_price(
            entry["prompt_per_million"], "prompt_per_million", model=model
        ),
        completion_per_million=_validate_price(
            entry["completion_per_million"], "completion_per_million", model=model
        ),
    )


@dataclass(frozen=True)
class PricingTable:
    """Mapping from exact model ID to :class:`ModelPricing`."""

    models: Mapping[str, ModelPricing]

    def lookup(self, model: str) -> ModelPricing | None:
        return self.models.get(model)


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
    unknown_top = sorted(set(data) - {"models"})
    if unknown_top:
        raise ValueError(
            f"pricing file {pricing_path} has unknown top-level key(s): {', '.join(unknown_top)}"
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
    return PricingTable(models=models)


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


def execution_cost(
    usage: Usage,
    model: str,
    pricing: PricingTable | Mapping[str, Any] | None = None,
) -> float | None:
    """Return the USD execution cost of *usage* for *model*.

    Args:
        usage: Token usage with ``prompt_tokens`` and ``completion_tokens``
            (for example :class:`qigeo.llm.base.Usage`). Negative or
            non-integer counts raise :class:`ValueError`.
        model: Exact model identifier used for the request.
        pricing: :class:`PricingTable`, a mapping from model ID to
            :class:`ModelPricing`/price mapping, or ``None`` to load the
            default ``configs/pricing.yaml``.

    Returns:
        USD cost as a float, ``0.0`` when both prompt and completion token
        counts are zero, or ``None`` (with a :class:`UserWarning`) when the
        model has nonzero tokens but no pricing entry.

    Raises:
        ValueError: If usage counts or prices are invalid.
        TypeError: If *pricing* has an unsupported type.
    """
    prompt_tokens, completion_tokens = _usage_tokens(usage)
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"model must be a non-empty string, got {model!r}")
    if prompt_tokens == 0 and completion_tokens == 0:
        return 0.0
    table = _coerce_pricing(pricing)
    entry = table.lookup(model)
    if entry is None:
        warnings.warn(
            f"no pricing entry for model {model!r}; execution_cost is None "
            f"(prompt_tokens={prompt_tokens}, completion_tokens={completion_tokens})",
            UserWarning,
            stacklevel=2,
        )
        return None
    return (
        prompt_tokens * entry.prompt_per_million / TOKENS_PER_MILLION
        + completion_tokens * entry.completion_per_million / TOKENS_PER_MILLION
    )


__all__ = [
    "DEFAULT_PRICING_PATH",
    "TOKENS_PER_MILLION",
    "ModelPricing",
    "PricingTable",
    "execution_cost",
    "load_pricing",
]
