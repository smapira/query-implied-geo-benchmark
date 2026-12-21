"""Stage 03 Relation Extraction for QI-GEO (issue #8, #16).

The paper (§IV.B) uses a relation extraction model that converts the resolved
document into subject-relation-object triplets and links the extracted
entities and relations to knowledge graph identifiers in a later stage. Here
stage 03 asks the LLM once per chunk for entities and subject-predicate-object
relations with an evidence block anchor, using the coreference-resolved block
texts from stage 02. No prompt or schema is specified in the paper, so the
fixed prompt and JSON contract are self-authored and contain only document
content and instructions.

Output design (issue #16): the LLM returns compact arrays instead of repeated
entity-name objects, so an 8,000-character Japanese chunk fits
``max_tokens_per_call: 1024``::

    {"entities": [["name", "type", "b0001"]],
     "relations": [["E1", "predicate", "E2", "b0001"]]}

``E1``/``E2`` reference the 1-based entity array position. The prompt asks for
at most :data:`MAX_RELATION_ENTITIES_PER_CHUNK` entities and
:data:`MAX_RELATION_TRIPLES_PER_CHUNK` relations, with bounded name/type/
predicate lengths; the worst-case serialized length is documented by
:func:`estimate_relation_output_chars`. The caps are prompt instructions plus
a documented bound, not hard rejections. The legacy object schema is no
longer accepted.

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

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import (
    PromptBlock,
    call_llm_once,
    parse_json_response,
    prompt_blocks_for_slices,
)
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

# Bounds behind the stage 03 output-token design (issue #16). The prompt asks
# for at most these counts and string lengths; the worst-case serialized
# response is checked by estimate_relation_output_chars().
MAX_RELATION_ENTITIES_PER_CHUNK = 10
MAX_RELATION_TRIPLES_PER_CHUNK = 14
MAX_RELATION_ENTITY_CHARS = 24
MAX_RELATION_TYPE_CHARS = 12
MAX_RELATION_PREDICATE_CHARS = 20
_ENTITY_ID_RE = re.compile(r"[Ee](\d+)")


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


def estimate_relation_output_chars(
    entity_count: int = MAX_RELATION_ENTITIES_PER_CHUNK,
    relation_count: int = MAX_RELATION_TRIPLES_PER_CHUNK,
    *,
    entity_chars: int = MAX_RELATION_ENTITY_CHARS,
    type_chars: int = MAX_RELATION_TYPE_CHARS,
    predicate_chars: int = MAX_RELATION_PREDICATE_CHARS,
) -> int:
    """Return the worst-case JSON length of a compact stage 03 response.

    The default arguments give the documented bound for one 8,000-character
    chunk, which fits ``max_tokens_per_call: 1024`` under
    :func:`~qigeo.optimizers.qi_geo._common.estimate_token_count` even when
    every name/type/predicate is Japanese (1 character = 1 token).
    """
    entity_total = max(0, entity_count)
    payload = {
        "entities": [["e" * entity_chars, "t" * type_chars, "b0001"] for _ in range(entity_total)],
        "relations": [
            [
                f"E{(index % entity_total) + 1}" if entity_total else "E1",
                "p" * predicate_chars,
                f"E{((index + 1) % entity_total) + 1}" if entity_total else "E2",
                "b0001",
            ]
            for index in range(max(0, relation_count))
        ],
    }
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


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
        f"Return at most {MAX_RELATION_ENTITIES_PER_CHUNK} entities and at most "
        f"{MAX_RELATION_TRIPLES_PER_CHUNK} relations.",
        f"Keep each entity name under {MAX_RELATION_ENTITY_CHARS} characters, each entity "
        f"type under {MAX_RELATION_TYPE_CHARS} characters, and each predicate under "
        f"{MAX_RELATION_PREDICATE_CHARS} characters.",
        "Refer to entities by 1-based id E1, E2, ... in entity order; use those ids as "
        "relation subjects and objects.",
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
            "Return only a JSON object with this compact shape:",
            '{"entities": [["name", "type", "b0001"]],',
            ' "relations": [["E1", "predicate", "E2", "b0001"]]}',
        ]
    )
    return "\n".join(lines) + "\n"


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _resolve_entity_ref(value: str, entity_names: Sequence[str]) -> str | None:
    match = _ENTITY_ID_RE.fullmatch(value.strip())
    if match is None:
        return value.strip() or None
    index = int(match.group(1)) - 1
    if 0 <= index < len(entity_names):
        return entity_names[index]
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
        if not isinstance(entry, (list, tuple)) or not entry:
            continue
        name = entry[0]
        if not isinstance(name, str) or not name.strip():
            continue
        entity_type = _optional_text(entry[1]) if len(entry) > 1 else None
        anchor_id = _optional_text(entry[2]) if len(entry) > 2 else None
        entities.append((name.strip(), entity_type, anchor_id))

    entity_names = [name for name, _entity_type, _anchor in entities]
    relations: list[tuple[str, str, str, str | None]] = []
    for entry in raw_relations:
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        raw_subject, raw_predicate, raw_object = entry[0], entry[1], entry[2]
        if not all(
            isinstance(value, str) and value.strip()
            for value in (raw_subject, raw_predicate, raw_object)
        ):
            continue
        subject = _resolve_entity_ref(raw_subject, entity_names)
        obj = _resolve_entity_ref(raw_object, entity_names)
        if subject is None or obj is None:
            continue
        anchor_id = _optional_text(entry[3]) if len(entry) > 3 else None
        relations.append((subject, raw_predicate.strip(), obj, anchor_id))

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
        prompt_blocks = prompt_blocks_for_slices(slices, kind_by_anchor)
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
    "MAX_RELATION_ENTITY_CHARS",
    "MAX_RELATION_ENTITIES_PER_CHUNK",
    "MAX_RELATION_PREDICATE_CHARS",
    "MAX_RELATION_TRIPLES_PER_CHUNK",
    "MAX_RELATION_TYPE_CHARS",
    "RELATION_SYSTEM_PROMPT",
    "Entity",
    "Relation",
    "RelationExtractionResult",
    "build_relation_prompt",
    "estimate_relation_output_chars",
    "extract_relations",
]
