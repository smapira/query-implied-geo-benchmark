"""Shared helpers for QI-GEO LLM calls and JSON response parsing (issue #8)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from qigeo.adapters.code_fence import extract_code_fence
from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo.blocks import BlockKind


@dataclass(frozen=True)
class PromptBlock:
    """One anchored text portion shown to the LLM in a stage prompt."""

    anchor_id: str
    kind: BlockKind
    text: str


def call_llm_once(
    llm: LLMClient,
    *,
    prompt: str,
    system: str,
    context: OptimizationContext,
    max_tokens: int,
) -> tuple[str, str | None]:
    """Make one ``n=1`` completion call and return ``(text, error_detail)``.

    Exceptions raised by the client are captured so a failing chunk can be
    skipped and recorded instead of aborting the whole optimizer run. The
    returned error detail is ``None`` on success.
    """
    try:
        response = llm.complete(
            prompt=prompt,
            system=system,
            model=context.model,
            temperature=context.temperature,
            n=1,
            max_tokens=max_tokens,
        )
    except Exception as exc:  # noqa: BLE001 - per-chunk failures fall back safely
        return "", f"{type(exc).__name__}: {exc}"
    if not response.texts:
        return "", None
    return response.texts[0], None


def _strip_json_language_tag(text: str) -> str:
    first, separator, rest = text.partition("\n")
    if separator and first.strip().lower() in {"json", "jsonc"}:
        return rest.lstrip()
    stripped = text.lstrip()
    if stripped[:4].lower() == "json" and stripped[4:5] in {" ", "\t", "\r", "\n"}:
        return stripped[4:].lstrip()
    return text


def parse_json_response(raw: str) -> tuple[Any | None, str | None, str | None]:
    """Parse a JSON response, removing an optional code fence.

    Returns ``(payload, error_code, detail)`` where ``error_code`` is one of
    ``"empty_response"`` or ``"invalid_json"`` when parsing fails.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, "empty_response", None
    extracted = extract_code_fence(raw).strip()
    if not extracted:
        return None, "empty_response", None
    extracted = _strip_json_language_tag(extracted)
    if not extracted:
        return None, "empty_response", None
    try:
        payload = json.loads(extracted)
    except json.JSONDecodeError as exc:
        return None, "invalid_json", str(exc)
    return payload, None, None


__all__ = ["PromptBlock", "call_llm_once", "parse_json_response"]
