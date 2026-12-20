"""Shared helpers for QI-GEO LLM calls and JSON response parsing (issues #8-#9)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.adapters.code_fence import extract_code_fence
from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo.blocks import BlockKind
from qigeo.optimizers.qi_geo.chunks import ChunkBlockSlice


@dataclass(frozen=True)
class PromptBlock:
    """One anchored text portion shown to the LLM in a stage prompt."""

    anchor_id: str
    kind: BlockKind
    text: str


@dataclass(frozen=True)
class StageCallRecord:
    """Outcome of one document-level stage call unit (stages 04-06).

    ``unit_index`` is 0 for the single document-level calls of stages 04 and
    05, and the chunk index for stage 06 when its input is split into chunks.
    ``start`` and ``end`` are character offsets when the unit is a chunk and
    ``None`` otherwise.
    """

    unit_index: int
    status: str
    error: str | None = None
    detail: str | None = None
    start: int | None = None
    end: int | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_index": self.unit_index,
            "status": self.status,
            "error": self.error,
            "detail": self.detail,
            "start": self.start,
            "end": self.end,
        }


def anchor_from_entry(entry: dict[str, Any]) -> str | None:
    """Return the first non-empty anchor id from a JSON entry, if any."""
    anchor_id = entry.get("anchor_id")
    if isinstance(anchor_id, str) and anchor_id.strip():
        return anchor_id.strip()
    for key in ("evidence_anchors", "anchors", "anchor_ids"):
        values = entry.get(key)
        if isinstance(values, list):
            for value in values:
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return None


def normalize_term(value: str) -> str:
    """Normalize a term for exact coverage and deduplication checks."""
    return " ".join(value.casefold().split())


def prompt_blocks_for_slices(
    slices: Sequence[ChunkBlockSlice],
    kind_by_anchor: Mapping[str, BlockKind],
) -> tuple[PromptBlock, ...]:
    """Convert chunk slices into prompt blocks using their block kinds."""
    return tuple(
        PromptBlock(
            anchor_id=block_slice.anchor_id,
            kind=kind_by_anchor[block_slice.anchor_id],
            text=block_slice.text,
        )
        for block_slice in slices
    )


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


__all__ = [
    "PromptBlock",
    "StageCallRecord",
    "anchor_from_entry",
    "call_llm_once",
    "normalize_term",
    "parse_json_response",
    "prompt_blocks_for_slices",
]
