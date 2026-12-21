"""Stage 02 Coreference Resolution for QI-GEO (issue #8, #15).

The paper (§IV.B) applies coreference resolution to the whole document so
pronouns and referring expressions are replaced with their corresponding
entities before relation extraction. This implementation follows
``docs/live-validation-protocol.md`` §9.2 instead: the document is split into
``chunk_chars`` windows with ``chunk_overlap_chars`` overlap and one LLM call
is made per chunk. The paper provides no prompt or output schema; the prompt
and JSON contract here are self-authored (fixed instructions plus block text
only, never an evaluation query).

Output design (issue #15): the LLM returns only short mention→entity
directives, never a full copy of the resolved text::

    {"mentions": [{"mention": "She", "entity": "Alice"}]}

The replacements are applied deterministically to the chunk's owned block
slices (see :func:`apply_mention_resolutions`): longest mention first, in a
single regex pass (so a replacement never feeds another), and ASCII word
mentions only at word boundaries. This keeps the response bounded even for a
text with ``chunk_chars: 8000`` Japanese characters: the prompt asks for at
most :data:`MAX_COREF_MENTIONS_PER_CHUNK` (8) pairs with mentions up to
:data:`MAX_COREF_MENTION_CHARS` (24) and entities up to
:data:`MAX_COREF_ENTITY_CHARS` (48) characters, so the worst-case JSON is
:func:`estimate_coref_output_chars` = 806 characters — below the default
``max_tokens_per_call: 1024`` even under a conservative 1 character = 1 token
bound. Longer entity names are still accepted by the parser; the cap is a
prompt instruction plus a documented bound, not a hard rejection.

Backward compatibility: responses that still carry ``blocks`` entries with
``resolved_text`` are accepted (a legacy full-text echo overrides the owned
slice for that anchor); mentions are recorded in diagnostics in both shapes.

Each chunk owns the suffix after its overlap with the preceding chunk (the
overlap prefix is passed as read-only context). A block that crosses a chunk
boundary is resolved in slices and its resolved pieces are concatenated in
order, so the prompt for each chunk stays bounded by ``chunk_chars`` even when
the source has a single very long block.

Failure handling follows protocol §9.2: empty output, invalid JSON, invalid
payloads, and LLM exceptions mark that chunk as skipped with an error code in
:class:`~qigeo.optimizers.qi_geo.chunks.ChunkProcessingRecord`; the affected
slices keep their original text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import PromptBlock, call_llm_once, parse_json_response
from qigeo.optimizers.qi_geo.blocks import Block, BlockKind
from qigeo.optimizers.qi_geo.chunks import (
    Chunk,
    ChunkProcessingRecord,
    chunk_text,
    slice_spans_to_chunks,
)
from qigeo.optimizers.qi_geo.config import QiGeoConfig

COREF_SYSTEM_PROMPT = (
    "You resolve coreferences in a document. Return only valid JSON as requested by the user. "
    "Do not add commentary, facts, or entities that are not supported by the document."
)

# Bounds behind the stage 02 output-token design (issue #15). The prompt asks
# for at most MAX_COREF_MENTIONS_PER_CHUNK short mention→entity pairs; the
# worst-case serialized response is checked by estimate_coref_output_chars().
MAX_COREF_MENTIONS_PER_CHUNK = 8
MAX_COREF_MENTION_CHARS = 24
MAX_COREF_ENTITY_CHARS = 48
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class MentionResolution:
    """One mention-to-entity mapping returned by stage 02."""

    mention: str
    entity: str
    chunk_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "mention": self.mention,
            "entity": self.entity,
            "chunk_index": self.chunk_index,
        }


@dataclass(frozen=True)
class ResolvedBlock:
    """A stage 01 block with stage 02 coreference-resolved text.

    Offsets always refer to the original source document; ``resolved_text`` is
    the possibly edited block text produced by stage 02.
    """

    anchor_id: str
    start: int
    end: int
    kind: BlockKind
    original_text: str
    resolved_text: str

    @property
    def text(self) -> str:
        """Resolved block text (convenience alias of :attr:`resolved_text`)."""
        return self.resolved_text

    @property
    def changed(self) -> bool:
        """Whether coreference resolution changed the block text."""
        return self.resolved_text != self.original_text

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_id": self.anchor_id,
            "start": self.start,
            "end": self.end,
            "kind": self.kind.value,
            "original_text": self.original_text,
            "resolved_text": self.resolved_text,
            "changed": self.changed,
        }


@dataclass(frozen=True)
class CoreferenceResult:
    """Result of stage 02: chunks, per-chunk outcomes, blocks, and mentions."""

    chunks: tuple[Chunk, ...]
    chunk_records: tuple[ChunkProcessingRecord, ...]
    resolved_blocks: tuple[ResolvedBlock, ...]
    mentions: tuple[MentionResolution, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "chunk_records": [record.to_dict() for record in self.chunk_records],
            "resolved_blocks": [block.to_dict() for block in self.resolved_blocks],
            "mentions": [mention.to_dict() for mention in self.mentions],
        }


def estimate_coref_output_chars(
    mention_count: int = MAX_COREF_MENTIONS_PER_CHUNK,
    *,
    mention_chars: int = MAX_COREF_MENTION_CHARS,
    entity_chars: int = MAX_COREF_ENTITY_CHARS,
) -> int:
    """Return the worst-case JSON length of a stage 02 mention response.

    The default arguments give 806 characters, which fits the default
    ``max_tokens_per_call: 1024`` even under the conservative 1 character =
    1 token assumption used for Japanese text.
    """
    payload = {
        "mentions": [
            {"mention": "m" * mention_chars, "entity": "e" * entity_chars}
            for _ in range(max(0, mention_count))
        ]
    }
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def apply_mention_resolutions(text: str, mentions: Sequence[tuple[str, str]]) -> str:
    """Deterministically replace *mentions* with their entities in *text*.

    All pairs are applied in one regex pass ordered longest mention first, so
    one replacement cannot be rewritten by another. Mentions made only of
    ASCII word characters match on word boundaries; other mentions match as
    plain substrings.
    """
    if not text or not mentions:
        return text
    mapping: dict[str, str] = {}
    for mention, entity in mentions:
        if mention and mention not in mapping:
            mapping[mention] = entity
    if not mapping:
        return text
    ordered = sorted(mapping, key=lambda item: (-len(item), item))
    alternatives: list[str] = []
    for mention in ordered:
        escaped = re.escape(mention)
        if _ASCII_WORD_RE.fullmatch(mention):
            escaped = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
        alternatives.append(f"(?:{escaped})")
    pattern = re.compile("|".join(alternatives))
    return pattern.sub(lambda match: mapping[match.group(0)], text)


def build_coref_prompt(
    chunk: Chunk,
    blocks: Sequence[PromptBlock],
    *,
    total_chunks: int,
    context_text: str = "",
) -> str:
    """Return the stage 02 prompt for *chunk* and its block *blocks*."""
    lines = [
        "Resolve coreferences in the document blocks below.",
        "Replace pronouns and other referring expressions with the entities they refer to.",
        "Keep every block's wording otherwise unchanged. Do not invent facts or entities.",
        "",
        f"Chunk {chunk.index + 1} of {total_chunks} "
        f"(characters {chunk.start}-{chunk.end}; overlap {chunk.overlap_chars}).",
        "",
    ]
    if context_text:
        lines.extend(
            [
                "Context from the preceding characters (do not repeat or return it):",
                context_text,
                "",
            ]
        )
    for block in blocks:
        lines.append(f"--- BEGIN BLOCK {block.anchor_id} ({block.kind.value}) ---")
        lines.append(block.text)
        lines.append(f"--- END BLOCK {block.anchor_id} ---")
    lines.extend(
        [
            "",
            "Do not return the document text. List only the mention-to-entity replacements:",
            "Return only a JSON object with this shape:",
            '{"mentions": [{"mention": "...", "entity": "..."}]}',
            f"Return at most {MAX_COREF_MENTIONS_PER_CHUNK} distinct pairs. Keep each mention "
            f"under {MAX_COREF_MENTION_CHARS} characters and each entity under "
            f"{MAX_COREF_ENTITY_CHARS} characters. Return an empty list when nothing needs "
            "resolving.",
        ]
    )
    return "\n".join(lines) + "\n"


def _parse_coref_payload(
    payload: Any,
) -> tuple[tuple[dict[str, str], list[tuple[str, str]]] | None, str | None, str | None]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "coreference response must be a JSON object"
    raw_blocks = payload.get("blocks", [])
    raw_mentions = payload.get("mentions", [])
    if raw_blocks is None:
        raw_blocks = []
    if raw_mentions is None:
        raw_mentions = []
    if not isinstance(raw_blocks, list) or not isinstance(raw_mentions, list):
        return None, "invalid_payload", "'blocks' and 'mentions' must be arrays"

    resolved_blocks: dict[str, str] = {}
    for entry in raw_blocks:
        if not isinstance(entry, dict):
            continue
        anchor_id = entry.get("anchor_id")
        resolved_text = entry.get("resolved_text", entry.get("text", entry.get("resolved")))
        if (
            isinstance(anchor_id, str)
            and anchor_id.strip()
            and isinstance(resolved_text, str)
            and resolved_text.strip()
        ):
            resolved_blocks[anchor_id.strip()] = resolved_text

    mentions: list[tuple[str, str]] = []
    for entry in raw_mentions:
        if not isinstance(entry, dict):
            continue
        mention = entry.get("mention")
        entity = entry.get("entity", entry.get("resolved_entity"))
        if (
            isinstance(mention, str)
            and mention.strip()
            and isinstance(entity, str)
            and entity.strip()
        ):
            mentions.append((mention.strip(), entity.strip()))

    if not resolved_blocks and not mentions:
        return None, "empty_payload", "response contained no usable blocks or mentions"
    return (resolved_blocks, mentions), None, None


def resolve_coreferences(
    blocks: Sequence[Block],
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
    document_text: str | None = None,
    chunks: Sequence[Chunk] | None = None,
) -> CoreferenceResult:
    """Run stage 02 coreference resolution over *blocks* chunk by chunk."""
    block_list = list(blocks)
    if document_text is None:
        document_text = "".join(block.text for block in block_list)
    if chunks is None:
        chunks = chunk_text(
            document_text,
            chunk_chars=config.chunk_chars,
            chunk_overlap_chars=config.chunk_overlap_chars,
        )
    chunk_list = list(chunks)
    kind_by_anchor = {block.anchor_id: block.kind for block in block_list}
    spans = [(block.anchor_id, block.start, block.end, block.text) for block in block_list]
    chunk_slices = slice_spans_to_chunks(chunk_list, spans)

    chunk_resolutions: dict[int, dict[str, str]] = {}
    mentions: list[MentionResolution] = []
    seen_mentions: set[tuple[str, str]] = set()
    records: list[ChunkProcessingRecord] = []
    total_chunks = len(chunk_list)

    for chunk, slices in zip(chunk_list, chunk_slices, strict=True):
        prompt_blocks = [
            PromptBlock(
                anchor_id=block_slice.anchor_id,
                kind=kind_by_anchor[block_slice.anchor_id],
                text=block_slice.text,
            )
            for block_slice in slices
        ]
        prompt = build_coref_prompt(
            chunk,
            prompt_blocks,
            total_chunks=total_chunks,
            context_text=chunk.text[: chunk.overlap_chars],
        )
        raw_text, call_error = call_llm_once(
            llm,
            prompt=prompt,
            system=COREF_SYSTEM_PROMPT,
            context=context,
            max_tokens=config.max_tokens_per_call,
        )
        if call_error is not None:
            records.append(
                ChunkProcessingRecord(
                    chunk_index=chunk.index,
                    start=chunk.start,
                    end=chunk.end,
                    overlap_chars=chunk.overlap_chars,
                    status="skipped",
                    error="llm_error",
                    detail=call_error,
                )
            )
            continue

        payload, error_code, detail = parse_json_response(raw_text)
        if error_code is not None:
            records.append(
                ChunkProcessingRecord(
                    chunk_index=chunk.index,
                    start=chunk.start,
                    end=chunk.end,
                    overlap_chars=chunk.overlap_chars,
                    status="skipped",
                    error=error_code,
                    detail=detail,
                )
            )
            continue

        parsed, payload_error, payload_detail = _parse_coref_payload(payload)
        if payload_error is not None or parsed is None:
            records.append(
                ChunkProcessingRecord(
                    chunk_index=chunk.index,
                    start=chunk.start,
                    end=chunk.end,
                    overlap_chars=chunk.overlap_chars,
                    status="skipped",
                    error=payload_error or "invalid_payload",
                    detail=payload_detail,
                )
            )
            continue

        blocks_payload, mentions_payload = parsed
        known_anchors = {block_slice.anchor_id for block_slice in slices}
        blocks_payload = {
            anchor_id: resolved_text
            for anchor_id, resolved_text in blocks_payload.items()
            if anchor_id in known_anchors
        }
        if not blocks_payload and not mentions_payload:
            records.append(
                ChunkProcessingRecord(
                    chunk_index=chunk.index,
                    start=chunk.start,
                    end=chunk.end,
                    overlap_chars=chunk.overlap_chars,
                    status="skipped",
                    error="empty_payload",
                    detail="response contained no usable blocks or mentions for this chunk",
                )
            )
            continue
        if blocks_payload:
            chunk_resolutions[chunk.index] = blocks_payload
        else:
            chunk_resolutions[chunk.index] = {
                block_slice.anchor_id: apply_mention_resolutions(block_slice.text, mentions_payload)
                for block_slice in slices
            }
        for mention, entity in mentions_payload:
            key = (mention, entity)
            if key in seen_mentions:
                continue
            seen_mentions.add(key)
            mentions.append(
                MentionResolution(mention=mention, entity=entity, chunk_index=chunk.index)
            )
        records.append(
            ChunkProcessingRecord(
                chunk_index=chunk.index,
                start=chunk.start,
                end=chunk.end,
                overlap_chars=chunk.overlap_chars,
                status="ok",
            )
        )

    slices_by_anchor: dict[str, list[tuple[int, str]]] = {}
    for chunk, slices in zip(chunk_list, chunk_slices, strict=True):
        for block_slice in slices:
            slices_by_anchor.setdefault(block_slice.anchor_id, []).append(
                (chunk.index, block_slice.text)
            )

    resolved_blocks: list[ResolvedBlock] = []
    for block in block_list:
        pieces = [
            chunk_resolutions.get(chunk_index, {}).get(block.anchor_id, slice_text)
            for chunk_index, slice_text in slices_by_anchor.get(block.anchor_id, [])
        ]
        resolved_text = "".join(pieces) if pieces else block.text
        resolved_blocks.append(
            ResolvedBlock(
                anchor_id=block.anchor_id,
                start=block.start,
                end=block.end,
                kind=block.kind,
                original_text=block.text,
                resolved_text=resolved_text,
            )
        )
    return CoreferenceResult(
        chunks=tuple(chunk_list),
        chunk_records=tuple(records),
        resolved_blocks=tuple(resolved_blocks),
        mentions=tuple(mentions),
    )


__all__ = [
    "COREF_SYSTEM_PROMPT",
    "MAX_COREF_ENTITY_CHARS",
    "MAX_COREF_MENTION_CHARS",
    "MAX_COREF_MENTIONS_PER_CHUNK",
    "CoreferenceResult",
    "MentionResolution",
    "ResolvedBlock",
    "apply_mention_resolutions",
    "build_coref_prompt",
    "estimate_coref_output_chars",
    "resolve_coreferences",
]
