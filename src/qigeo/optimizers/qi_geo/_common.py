"""Shared helpers for QI-GEO LLM calls and JSON response parsing (issues #8-#10)."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.adapters.code_fence import extract_code_fence
from qigeo.llm.base import LLMClient, LLMResponse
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


def estimate_token_count(text: str) -> int:
    """Return a conservative token estimate for *text*.

    Non-ASCII characters (e.g. Japanese) are counted as one token each and
    ASCII characters as one token per three characters (rounded up). This is
    intentionally pessimistic for JSON output checks: if
    ``estimate_token_count(response) <= max_tokens_per_call`` the response fits
    under the documented output limit with margin.
    """
    non_ascii = sum(1 for char in text if ord(char) > 127)
    ascii_chars = len(text) - non_ascii
    return non_ascii + math.ceil(ascii_chars / 3)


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


@dataclass(frozen=True)
class LLMCallTotals:
    """Aggregated LLM call count and token usage for one optimizer run."""

    call_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "call_count": self.call_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


class LLMCallTracker:
    """Wrap an :class:`LLMClient` and count calls and token usage per run.

    Every ``complete`` invocation increments the call counter before the
    underlying client is entered, so failed calls are still counted. Usage is
    summed from returned :class:`~qigeo.llm.base.LLMResponse` objects. The
    wrapper implements the same ``complete`` signature as ``LLMClient`` and is
    passed to stage functions in place of the configured client.
    """

    def __init__(self, llm: LLMClient | None = None) -> None:
        self._llm = llm
        self._call_count = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_tokens = 0

    @property
    def provider(self) -> str:
        """Provider name of the wrapped client, if it exposes one."""
        if self._llm is None:
            return "none"
        return getattr(self._llm, "provider", type(self._llm).__name__)

    @property
    def totals(self) -> LLMCallTotals:
        """Counts accumulated so far in this run."""
        return LLMCallTotals(
            call_count=self._call_count,
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            total_tokens=self._total_tokens,
        )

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
        if self._llm is None:
            raise RuntimeError("LLMCallTracker has no configured LLM client")
        self._call_count += 1
        response = self._llm.complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )
        usage = response.usage
        self._prompt_tokens += usage.prompt_tokens
        self._completion_tokens += usage.completion_tokens
        self._total_tokens += usage.total_tokens
        return response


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
    "LLMCallTotals",
    "LLMCallTracker",
    "PromptBlock",
    "StageCallRecord",
    "anchor_from_entry",
    "call_llm_once",
    "estimate_token_count",
    "normalize_term",
    "parse_json_response",
    "prompt_blocks_for_slices",
]
