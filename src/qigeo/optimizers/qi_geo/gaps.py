"""Stage 06 Information Gap Detection for QI-GEO (issue #9, #15).

The paper (§IV.C-D) treats expansion concepts absent from the coverage map as
candidate informational gaps and later ranks them by convergence and source
importance. This implementation follows ``docs/live-validation-protocol.md``
§9.2: it makes a document-level LLM call (split by ``chunk_chars`` windows of
the resolved block text only when needed) and asks for anchored gap candidates
with an explanation, rationale, and confidence. Ranking is stage 07 (#10), so
candidates are returned in stable discovery order without scoring.

The prompt is self-authored (the paper gives none) and includes anchored block
texts for the current chunk plus document-level entity, relation, expansion
term, and covered-concept context; it contains only document-derived content
and fixed instructions, never an evaluation query. Each gap must cite an
anchor of a block supplied in the current call; entries with missing/unknown
anchors or incomplete fields are dropped. To keep the response inside
``max_tokens_per_call`` (1024), the prompt asks for at most ``max_gaps`` gaps
per call and one short sentence each for explanation and rationale (issue
#15); the JSON schema itself is unchanged.

Deterministic coverage filtering: any candidate whose normalized concept
:func:`normalize_term` matches a key from
:func:`~qigeo.optimizers.qi_geo.expansion.covered_term_keys` of the stage 05
coverage map is excluded and recorded in ``excluded_covered_concepts``. The
check also applies to composite concepts (issue #38): the concept is split on
separators such as ``の``, ``・``, ``／``, ``、``, and brackets into parts of
two or more characters (each part trimmed; internal spaces are kept so labels
like ``synthetic sample`` still match), and when every part is
already covered the gap adds no new concept, so it is excluded as well. This
drops e.g. ``CBXの毒性試験`` when ``CBX`` and ``毒性試験`` are both in the
coverage map, while ``CBXの生合成経路`` stays because ``生合成経路`` is not
covered. Two rejected alternatives are recorded in protocol §11.1.3: rejecting
a gap because every supporting entity is covered drops genuine gaps (``CBXの…``
mentions only covered entities), and a text-overlap check against the article
text does not separate covered gaps from new ones on the recorded diagnostics.
Duplicate concepts across calls are kept once (first discovery). Confidence
values must be finite numbers and are clamped to ``[0.0, 1.0]``.

Failure handling follows protocol §9.2: empty output, invalid JSON, invalid
payloads, and LLM exceptions skip that call unit with a recorded
:class:`StageCallRecord`; other units still contribute and optimize leaves the
document unedited when no gaps are found.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import (
    PromptBlock,
    StageCallRecord,
    anchor_from_entry,
    call_llm_once,
    normalize_term,
    parse_json_response,
    prompt_blocks_for_slices,
)
from qigeo.optimizers.qi_geo.blocks import BlockKind
from qigeo.optimizers.qi_geo.chunks import (
    Chunk,
    chunk_text,
    slice_spans_to_chunks,
)
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.coref import ResolvedBlock
from qigeo.optimizers.qi_geo.expansion import (
    ExpansionTerm,
    GraphExpansionResult,
    covered_concept_labels,
    covered_term_keys,
)
from qigeo.optimizers.qi_geo.relations import Entity, Relation, RelationExtractionResult

GAP_SYSTEM_PROMPT = (
    "You identify informational gaps in a document. Return only valid JSON as requested "
    "by the user. Every gap must cite an existing block anchor, include an explanation, "
    "rationale, and confidence, and must not restate concepts that are already covered."
)

_CONCEPT_PART_SEPARATORS_RE = re.compile(r"[の・／/、,，:：;；（）()「」『』【】\[\]]+")
MIN_COMPOSITE_PART_CHARS = 2


def composite_concept_parts(concept: str) -> tuple[str, ...]:
    """Split *concept* into normalized parts used for the composite coverage check."""
    normalized = normalize_term(concept)
    return tuple(
        part
        for part in (piece.strip() for piece in _CONCEPT_PART_SEPARATORS_RE.split(normalized))
        if len(part) >= MIN_COMPOSITE_PART_CHARS
    )


def is_covered_composite_concept(concept: str, covered_keys: frozenset[str]) -> bool:
    """Return True when every part of a composite concept is already covered."""
    parts = composite_concept_parts(concept)
    if len(parts) < 2:
        return False
    return all(part in covered_keys for part in parts)


@dataclass(frozen=True)
class InformationGap:
    """One anchored informational gap candidate from stage 06."""

    concept: str
    explanation: str
    rationale: str
    confidence: float
    anchor_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept": self.concept,
            "explanation": self.explanation,
            "rationale": self.rationale,
            "confidence": self.confidence,
            "anchor_id": self.anchor_id,
        }


@dataclass(frozen=True)
class InformationGapResult:
    """Result of stage 06: anchored candidates, coverage exclusions, call records."""

    gaps: tuple[InformationGap, ...]
    excluded_covered_concepts: tuple[str, ...]
    call_records: tuple[StageCallRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "gaps": [gap.to_dict() for gap in self.gaps],
            "excluded_covered_concepts": list(self.excluded_covered_concepts),
            "call_records": [record.to_dict() for record in self.call_records],
        }


def build_gap_prompt(
    chunk: Chunk,
    blocks: Sequence[PromptBlock],
    *,
    total_chunks: int,
    entities: Sequence[Entity],
    relations: Sequence[Relation],
    expansion_terms: Sequence[ExpansionTerm],
    covered_labels: Sequence[str],
    context_text: str = "",
    max_gaps: int | None = None,
) -> str:
    """Return the stage 06 prompt for *chunk* and its anchored block slices."""
    lines = [
        "Identify informational gaps in the document blocks below.",
        "Use only the provided blocks, relations, and expansion concepts as evidence; do not "
        "invent facts.",
        "Each gap must include a concept, an explanation, a rationale, a confidence between "
        "0 and 1, and the anchor_id of a block in this chunk.",
        "Do not propose concepts that are already covered in the document.",
        "Keep each explanation and rationale to one short sentence.",
    ]
    if max_gaps is not None:
        lines.append(f"Return at most {max_gaps} gaps.")
    lines.extend(
        [
            "",
            f"Chunk {chunk.index + 1} of {total_chunks} "
            f"(characters {chunk.start}-{chunk.end}; overlap {chunk.overlap_chars}).",
            "",
        ]
    )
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
    lines.extend(["", "Entities:"])
    if not entities:
        lines.append("- (none)")
    for entity in entities:
        lines.append(
            f"- {entity.name} | type={entity.entity_type or '-'} | anchor_id={entity.anchor_id}"
        )
    lines.extend(["", "Relations:"])
    if not relations:
        lines.append("- (none)")
    for relation in relations:
        lines.append(
            f"- {relation.subject} | {relation.predicate} | {relation.object} | "
            f"anchor_id={relation.anchor_id}"
        )
    lines.extend(["", "Expansion concepts:"])
    if not expansion_terms:
        lines.append("- (none)")
    for term in expansion_terms:
        lines.append(
            f"- {term.concept} | relation_type={term.relation_type or '-'} | "
            f"source={term.source_node or '-'} | rationale={term.rationale}"
        )
    lines.extend(["", "Concepts already covered (do not propose as gaps):"])
    if not covered_labels:
        lines.append("- (none)")
    for label in covered_labels:
        lines.append(f"- {label}")
    lines.extend(
        [
            "",
            "Return only a JSON object with this shape:",
            '{"gaps": [{"concept": "...", "explanation": "...", "rationale": "...",',
            '          "confidence": 0.7, "anchor_id": "b0001"}]}',
        ]
    )
    return "\n".join(lines) + "\n"


def _parse_confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    confidence = float(value)
    if not math.isfinite(confidence):
        return None
    return min(1.0, max(0.0, confidence))


def _parse_gaps_payload(
    payload: Any,
) -> tuple[list[tuple[str, str, str, float, str]] | None, str | None, str | None]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "gap response must be a JSON object"
    raw_gaps = payload.get("gaps", payload.get("candidates", []))
    if raw_gaps is None:
        raw_gaps = []
    if not isinstance(raw_gaps, list):
        return None, "invalid_payload", "'gaps' must be an array"
    gaps: list[tuple[str, str, str, float, str]] = []
    for entry in raw_gaps:
        if not isinstance(entry, dict):
            continue
        concept = entry.get("concept", entry.get("name", entry.get("term")))
        explanation = entry.get("explanation", entry.get("description"))
        rationale = entry.get(
            "rationale",
            entry.get("evidence", entry.get("basis", entry.get("reason"))),
        )
        confidence = _parse_confidence(entry.get("confidence"))
        anchor_id = anchor_from_entry(entry)
        if not (
            isinstance(concept, str)
            and concept.strip()
            and isinstance(explanation, str)
            and explanation.strip()
            and isinstance(rationale, str)
            and rationale.strip()
            and confidence is not None
            and anchor_id is not None
        ):
            continue
        gaps.append(
            (
                concept.strip(),
                explanation.strip(),
                rationale.strip(),
                confidence,
                anchor_id,
            )
        )
    if not gaps:
        return None, "empty_payload", "response contained no usable gap candidates"
    return gaps, None, None


def _empty_result() -> InformationGapResult:
    return InformationGapResult(gaps=(), excluded_covered_concepts=(), call_records=())


def detect_information_gaps(
    resolved_blocks: Sequence[ResolvedBlock],
    relations: RelationExtractionResult,
    expansion: GraphExpansionResult,
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> InformationGapResult:
    """Run stage 06 gap detection over resolved blocks and earlier stage outputs."""
    block_list = list(resolved_blocks)
    resolved_text = "".join(block.resolved_text for block in block_list)
    if not block_list or not resolved_text:
        return _empty_result()
    chunk_list = list(
        chunk_text(
            resolved_text,
            chunk_chars=config.chunk_chars,
            chunk_overlap_chars=config.chunk_overlap_chars,
        )
    )
    if not chunk_list:
        return _empty_result()

    spans: list[tuple[str, int, int, str]] = []
    kind_by_anchor: dict[str, BlockKind] = {}
    offset = 0
    for block in block_list:
        end = offset + len(block.resolved_text)
        spans.append((block.anchor_id, offset, end, block.resolved_text))
        kind_by_anchor[block.anchor_id] = block.kind
        offset = end
    chunk_slices = slice_spans_to_chunks(chunk_list, spans)
    covered_keys = covered_term_keys(expansion.coverage_map)
    covered_labels = covered_concept_labels(expansion.coverage_map)
    total_chunks = len(chunk_list)

    gaps: list[InformationGap] = []
    seen_concepts: set[str] = set()
    excluded_covered: list[str] = []
    records: list[StageCallRecord] = []

    for chunk, slices in zip(chunk_list, chunk_slices, strict=True):
        prompt_blocks = prompt_blocks_for_slices(slices, kind_by_anchor)
        prompt = build_gap_prompt(
            chunk,
            prompt_blocks,
            total_chunks=total_chunks,
            entities=relations.entities,
            relations=relations.relations,
            expansion_terms=expansion.terms,
            covered_labels=covered_labels,
            context_text=chunk.text[: chunk.overlap_chars],
            max_gaps=config.max_gaps,
        )
        raw_text, call_error = call_llm_once(
            llm,
            prompt=prompt,
            system=GAP_SYSTEM_PROMPT,
            context=context,
            max_tokens=config.max_tokens_per_call,
        )
        if call_error is not None:
            records.append(
                StageCallRecord(
                    unit_index=chunk.index,
                    status="skipped",
                    error="llm_error",
                    detail=call_error,
                    start=chunk.start,
                    end=chunk.end,
                )
            )
            continue

        payload, error_code, detail = parse_json_response(raw_text)
        if error_code is not None:
            records.append(
                StageCallRecord(
                    unit_index=chunk.index,
                    status="skipped",
                    error=error_code,
                    detail=detail,
                    start=chunk.start,
                    end=chunk.end,
                )
            )
            continue

        parsed, payload_error, payload_detail = _parse_gaps_payload(payload)
        if payload_error is not None or parsed is None:
            records.append(
                StageCallRecord(
                    unit_index=chunk.index,
                    status="skipped",
                    error=payload_error or "invalid_payload",
                    detail=payload_detail,
                    start=chunk.start,
                    end=chunk.end,
                )
            )
            continue

        known_anchors = {block_slice.anchor_id for block_slice in slices}
        anchored = [item for item in parsed if item[4] in known_anchors]
        if not anchored:
            records.append(
                StageCallRecord(
                    unit_index=chunk.index,
                    status="skipped",
                    error="invalid_payload",
                    detail="no gap entries cited anchors from this chunk",
                    start=chunk.start,
                    end=chunk.end,
                )
            )
            continue

        for concept, explanation, rationale, confidence, anchor_id in anchored:
            key = normalize_term(concept)
            if key in covered_keys or is_covered_composite_concept(concept, covered_keys):
                excluded_covered.append(concept)
                continue
            if key in seen_concepts:
                continue
            seen_concepts.add(key)
            gaps.append(
                InformationGap(
                    concept=concept,
                    explanation=explanation,
                    rationale=rationale,
                    confidence=confidence,
                    anchor_id=anchor_id,
                )
            )
        records.append(
            StageCallRecord(
                unit_index=chunk.index,
                status="ok",
                start=chunk.start,
                end=chunk.end,
            )
        )

    return InformationGapResult(
        gaps=tuple(gaps),
        excluded_covered_concepts=tuple(excluded_covered),
        call_records=tuple(records),
    )


__all__ = [
    "GAP_SYSTEM_PROMPT",
    "MIN_COMPOSITE_PART_CHARS",
    "InformationGap",
    "InformationGapResult",
    "build_gap_prompt",
    "composite_concept_parts",
    "detect_information_gaps",
    "is_covered_composite_concept",
]
