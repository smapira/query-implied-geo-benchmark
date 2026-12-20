"""Character-window chunking and per-chunk stage records for QI-GEO.

Stages 02 and 03 process the document in overlapping character windows of at
most ``chunk_chars`` characters. The paper applies coreference resolution to
the whole document and then extracts relations with a relation extraction
model (§IV.B); no chunking is described. Following
``docs/live-validation-protocol.md`` §9.2, this implementation chunks the
input to bound each LLM call to ``chunk_chars`` characters with
``chunk_overlap_chars`` of shared context between neighboring chunks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Chunk:
    """One character window of the source document."""

    index: int
    start: int
    end: int
    text: str
    overlap_chars: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "overlap_chars": self.overlap_chars,
        }


@dataclass(frozen=True)
class ChunkBlockSlice:
    """The portion of one anchored span owned by a single chunk."""

    anchor_id: str
    chunk_index: int
    start: int
    end: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_id": self.anchor_id,
            "chunk_index": self.chunk_index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }


@dataclass(frozen=True)
class ChunkProcessingRecord:
    """Per-chunk outcome of a stage that calls the LLM once per chunk."""

    chunk_index: int
    start: int
    end: int
    overlap_chars: int
    status: str
    error: str | None = None
    detail: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_index": self.chunk_index,
            "start": self.start,
            "end": self.end,
            "overlap_chars": self.overlap_chars,
            "status": self.status,
            "error": self.error,
            "detail": self.detail,
        }


def chunk_text(
    text: str,
    *,
    chunk_chars: int,
    chunk_overlap_chars: int,
) -> tuple[Chunk, ...]:
    """Split *text* into overlapping character windows.

    Raises:
        ValueError: If ``chunk_chars`` is not positive or if
            ``chunk_overlap_chars`` is negative or not smaller than
            ``chunk_chars``.
    """
    if chunk_chars <= 0:
        raise ValueError(f"chunk_chars must be >= 1, got {chunk_chars}")
    if chunk_overlap_chars < 0 or chunk_overlap_chars >= chunk_chars:
        raise ValueError(
            "chunk_overlap_chars must be >= 0 and < chunk_chars, "
            f"got {chunk_overlap_chars} with chunk_chars={chunk_chars}"
        )
    if text == "":
        return ()

    total = len(text)
    step = chunk_chars - chunk_overlap_chars
    chunks: list[Chunk] = []
    start = 0
    previous_end = 0
    index = 0
    while start < total:
        end = min(start + chunk_chars, total)
        overlap = 0 if index == 0 else max(0, previous_end - start)
        chunks.append(
            Chunk(
                index=index,
                start=start,
                end=end,
                text=text[start:end],
                overlap_chars=overlap,
            )
        )
        if end >= total:
            break
        previous_end = end
        start += step
        index += 1
    return tuple(chunks)


def slice_spans_to_chunks(
    chunks: Sequence[Chunk],
    spans: Sequence[tuple[str, int, int, str]],
) -> tuple[tuple[ChunkBlockSlice, ...], ...]:
    """Slice anchored ``(anchor_id, start, end, text)`` spans into owned ranges.

    Each chunk owns the suffix after its overlap with the preceding chunk, so
    the returned slices partition every span exactly once and never repeat the
    overlap context. The overlap prefix of a chunk can be passed to the LLM as
    read-only context without asking for a resolution for it.
    """
    per_chunk: list[tuple[ChunkBlockSlice, ...]] = []
    for chunk in chunks:
        owned_start = chunk.start + chunk.overlap_chars
        owned_end = chunk.end
        slices: list[ChunkBlockSlice] = []
        if owned_end > owned_start:
            for anchor_id, span_start, span_end, span_text in spans:
                start = max(span_start, owned_start)
                end = min(span_end, owned_end)
                if start >= end:
                    continue
                local_start = start - span_start
                local_end = local_start + (end - start)
                slices.append(
                    ChunkBlockSlice(
                        anchor_id=anchor_id,
                        chunk_index=chunk.index,
                        start=start,
                        end=end,
                        text=span_text[local_start:local_end],
                    )
                )
        per_chunk.append(tuple(slices))
    return tuple(per_chunk)


__all__ = [
    "Chunk",
    "ChunkBlockSlice",
    "ChunkProcessingRecord",
    "chunk_text",
    "slice_spans_to_chunks",
]
