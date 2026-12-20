"""Stage 03 Relation Extraction for QI-GEO (issue #8).

The paper (§IV.B) uses a relation extraction model that converts the resolved
document into subject-relation-object triplets and links the extracted
entities and relations to knowledge graph identifiers in a later stage. Here
stage 03 asks the LLM once per chunk for entities and subject-predicate-object
relations with an evidence block anchor, using the coreference-resolved block
texts from stage 02. No prompt or schema is specified in the paper, so the
fixed prompt and JSON contract are self-authored and contain only document
content and instructions.

Chunks are cut from the coreference-resolved document text (the ordered
concatenation of resolved block texts) with ``chunk_chars`` and
``chunk_overlap_chars``, so each prompt stays bounded and chunk offsets are
relative to the resolved text. Each chunk owns the suffix after its overlap
prefix; only that owned portion is requested from the LLM.

Following protocol §9.2, empty output, invalid JSON, invalid payloads, and LLM
exceptions skip that chunk and record an error code; other chunks still
contribute entities and relations.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import PromptBlock, call_llm_once, parse_json_response
from qigeo.optimizers.qi_geo.blocks import BlockKind
from qigeo.optimizers.qi_geo.chunks import (
    Chunk,
    ChunkProcessingRecord,
    chunk_text,
    slice_spans_to_chunks,
)
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.coref import ResolvedBlock

RELATION_SYSTEM_PROMPT = (
    "You extract entities and subject-predicate-object relations from a document. "
    "Return only valid JSON as requested by the user. Use only information stated in the "
    "provided blocks and do not add outside facts."
)


@dataclass(frozen=True)
class Entity:
    """One entity extracted from a chunk."""

    name: str
    entity_type: str | None
    anchor_id: str | None
    chunk_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.entity_type,
            "anchor_id": self.anchor_id,
            "chunk_index": self.chunk_index,
        }


@dataclass(frozen=True)
class Relation:
    """One subject-predicate-object relation with its evidence anchor."""

    subject: str
    predicate: str
    object: str
    anchor_id: str | None
    chunk_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object,
            "anchor_id": self.anchor_id,
            "chunk_index": self.chunk_index,
        }


@dataclass(frozen=True)
class RelationExtractionResult:
    """Result of stage 03: chunks, per-chunk outcomes, entities, relations.

    Chunk offsets refer to the coreference-resolved text assembled from the
    resolved block texts, not to the original document.
    """

    chunks: tuple[Chunk, ...]
    chunk_records: tuple[ChunkProcessingRecord, ...]
    entities: tuple[Entity, ...]
    relations: tuple[Relation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "chunk_records": [record.to_dict() for record in self.chunk_records],
            "entities": [entity.to_dict() for entity in self.entities],
            "relations": [relation.to_dict() for relation in self.relations],
        }


def build_relation_prompt(
    chunk: Chunk,
    blocks: Sequence[PromptBlock],
    *,
    total_chunks: int,
    context_text: str = "",
) -> str:
    """Return the stage 03 prompt for *chunk* and its block *blocks*."""
    lines = [
        "Extract entities and subject-predicate-object relations from the document blocks below.",
        "Use only information stated in the blocks. Each relation must cite the anchor_id "
        "of the block that supports it.",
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
            "Return only a JSON object with this shape:",
            '{"entities": [{"name": "...", "type": "...", "anchor_id": "b0001"}],',
            ' "relations": [{"subject": "...", "predicate": "...", "object": "...",',
            '                "anchor_id": "b0001"}]}',
        ]
    )
    return "\n".join(lines) + "\n"


def _anchor_from_entry(entry: dict[str, Any]) -> str | None:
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


def _parse_relations_payload(
    payload: Any,
) -> tuple[
    tuple[list[tuple[str, str | None, str | None]], list[tuple[str, str, str, str | None]]] | None,
    str | None,
    str | None,
]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "relation response must be a JSON object"
    raw_entities = payload.get("entities", [])
    raw_relations = payload.get("relations", [])
    if raw_entities is None:
        raw_entities = []
    if raw_relations is None:
        raw_relations = []
    if not isinstance(raw_entities, list) or not isinstance(raw_relations, list):
        return None, "invalid_payload", "'entities' and 'relations' must be arrays"

    entities: list[tuple[str, str | None, str | None]] = []
    for entry in raw_entities:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name", entry.get("entity"))
        if not isinstance(name, str) or not name.strip():
            continue
        raw_type = entry.get("type", entry.get("entity_type"))
        entity_type = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else None
        entities.append((name.strip(), entity_type, _anchor_from_entry(entry)))

    relations: list[tuple[str, str, str, str | None]] = []
    for entry in raw_relations:
        if not isinstance(entry, dict):
            continue
        subject = entry.get("subject")
        predicate = entry.get("predicate")
        obj = entry.get("object")
        if not (
            isinstance(subject, str)
            and subject.strip()
            and isinstance(predicate, str)
            and predicate.strip()
            and isinstance(obj, str)
            and obj.strip()
        ):
            continue
        relations.append(
            (subject.strip(), predicate.strip(), obj.strip(), _anchor_from_entry(entry))
        )

    if not entities and not relations:
        return None, "empty_payload", "response contained no usable entities or relations"
    return (entities, relations), None, None


def extract_relations(
    resolved_blocks: Sequence[ResolvedBlock],
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> RelationExtractionResult:
    """Run stage 03 relation extraction over *resolved_blocks* chunk by chunk."""
    block_list = list(resolved_blocks)
    resolved_text = "".join(block.resolved_text for block in block_list)
    chunk_list = list(
        chunk_text(
            resolved_text,
            chunk_chars=config.chunk_chars,
            chunk_overlap_chars=config.chunk_overlap_chars,
        )
    )
    spans: list[tuple[str, int, int, str]] = []
    kind_by_anchor: dict[str, BlockKind] = {}
    offset = 0
    for block in block_list:
        end = offset + len(block.resolved_text)
        spans.append((block.anchor_id, offset, end, block.resolved_text))
        kind_by_anchor[block.anchor_id] = block.kind
        offset = end
    chunk_slices = slice_spans_to_chunks(chunk_list, spans)

    entities: list[Entity] = []
    relations: list[Relation] = []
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
        prompt = build_relation_prompt(
            chunk,
            prompt_blocks,
            total_chunks=total_chunks,
            context_text=chunk.text[: chunk.overlap_chars],
        )
        raw_text, call_error = call_llm_once(
            llm,
            prompt=prompt,
            system=RELATION_SYSTEM_PROMPT,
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

        parsed, payload_error, payload_detail = _parse_relations_payload(payload)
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

        entities_payload, relations_payload = parsed
        for name, entity_type, anchor_id in entities_payload:
            entities.append(
                Entity(
                    name=name,
                    entity_type=entity_type,
                    anchor_id=anchor_id,
                    chunk_index=chunk.index,
                )
            )
        for subject, predicate, obj, anchor_id in relations_payload:
            relations.append(
                Relation(
                    subject=subject,
                    predicate=predicate,
                    object=obj,
                    anchor_id=anchor_id,
                    chunk_index=chunk.index,
                )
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

    return RelationExtractionResult(
        chunks=tuple(chunk_list),
        chunk_records=tuple(records),
        entities=tuple(entities),
        relations=tuple(relations),
    )


__all__ = [
    "RELATION_SYSTEM_PROMPT",
    "Entity",
    "Relation",
    "RelationExtractionResult",
    "build_relation_prompt",
    "extract_relations",
]
