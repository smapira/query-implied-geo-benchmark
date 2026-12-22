"""Stage 05.5 Search Intent Inference for QI-GEO (2026-12-22).

After graph expansion and the coverage map (stage 05) and before information
gap detection (stage 06), this stage asks the LLM what search intents the
document should answer: one document-level call built only from the blocks
extracted in stage 01 (headings/excerpts with ``anchor_id``) and the
stage 02-05 outputs (entities, relations, coverage map, expansion concepts).
The paper gives no prompt for this stage, so the prompt and compact JSON
contract are self-authored; they contain only document-derived content and
fixed instructions, never an evaluation or user query.

Compact response schema (to stay inside ``max_tokens_per_call: 1024``)::

    {"intents": [["intent", "query", "b0001", 0.8, "short rationale"]]}

``intent`` is a reader-perspective intent sentence in the document's language,
``query`` a short search query string made from document words, ``anchor_id``
the supporting block anchor, ``confidence`` in ``[0, 1]``, and ``rationale`` a
short explanation. Legacy object entries with ``intent``/``query``/
``anchor_id``/``confidence``/``rationale`` keys are also accepted by the
parser.

Deterministic post-processing:

* entries whose anchor is not one of the supplied blocks are dropped;
* duplicate intents are collapsed by normalized ``query`` (first kept);
* confidence values must be finite numbers and are clamped to ``[0.0, 1.0]``;
* at most ``max_intents`` intents are kept, preserving the LLM's order.

Failure handling follows protocol §9.2: empty output, invalid JSON, invalid
payloads, and LLM exceptions produce an empty intent list with a recorded
:class:`StageCallRecord` and do not stop the pipeline. An empty document or a
document with no blocks returns an empty result without calling the LLM.
Existing stage 06-08 prompts and behaviour are not changed by this stage.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import (
    StageCallRecord,
    anchor_from_entry,
    call_llm_once,
    normalize_term,
    parse_json_response,
)
from qigeo.optimizers.qi_geo.blocks import Block, BlockKind
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.expansion import (
    GraphExpansionResult,
    covered_concept_labels,
)
from qigeo.optimizers.qi_geo.relations import RelationExtractionResult

MAX_BLOCK_EXCERPT_CHARS = 160
MAX_HEADING_EXCERPT_CHARS = 200

SEARCH_INTENT_SYSTEM_PROMPT = (
    "Infer the search intents the document should answer without any search query. "
    "Return only valid JSON as requested by the user. Use only the supplied document "
    "blocks, entities, relations, coverage concepts, and expansion concepts; never "
    "invent facts, numbers, statistics, citations, URLs, or sources."
)


@dataclass(frozen=True)
class SearchIntent:
    """One search intent inferred from the document by stage 05.5."""

    intent: str
    query: str
    anchor_id: str
    confidence: float
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "query": self.query,
            "anchor_id": self.anchor_id,
            "confidence": self.confidence,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class SearchIntentResult:
    """Result of stage 05.5: inferred intents and call records."""

    intents: tuple[SearchIntent, ...]
    call_records: tuple[StageCallRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "intents": [intent.to_dict() for intent in self.intents],
            "call_records": [record.to_dict() for record in self.call_records],
        }


def _block_excerpt(block: Block) -> str:
    text = " ".join(block.text.split())
    if block.kind is BlockKind.HEADING:
        if len(text) <= MAX_HEADING_EXCERPT_CHARS:
            return text
        return text[: MAX_HEADING_EXCERPT_CHARS - 1].rstrip() + "…"
    if len(text) <= MAX_BLOCK_EXCERPT_CHARS:
        return text
    return text[: MAX_BLOCK_EXCERPT_CHARS - 1].rstrip() + "…"


def build_intent_prompt(
    blocks: Sequence[Block],
    relations: RelationExtractionResult,
    expansion: GraphExpansionResult,
    *,
    max_intents: int,
) -> str:
    """Return the stage 05.5 prompt for document-derived inputs only."""
    lines = [
        "Infer the search intents this document should answer.",
        f"Return at most {max_intents} search intents.",
        "Each intent is a reader's question or need written in the same language as the "
        "document, and each query is a short search query made only from words in the "
        "document.",
        "Every intent must cite the anchor_id of one supplied block, a confidence between "
        "0 and 1, and a short rationale explaining its support in the document.",
        "Do not add intents the document does not address. Do not invent facts, numbers, "
        "statistics, citations, URLs, or sources.",
        "Keep each rationale to one short sentence (under 40 characters).",
        "",
        "Blocks (anchor_id | kind | text excerpt):",
    ]
    if not blocks:
        lines.append("- (none)")
    for block in blocks:
        lines.append(f"- {block.anchor_id} | {block.kind.value} | {_block_excerpt(block)}")
    lines.extend(["", "Entities:"])
    if not relations.entities:
        lines.append("- (none)")
    for entity in relations.entities:
        lines.append(
            f"- {entity.name} | type={entity.entity_type or '-'} | anchor_id={entity.anchor_id}"
        )
    lines.extend(["", "Relations:"])
    if not relations.relations:
        lines.append("- (none)")
    for relation in relations.relations:
        lines.append(
            f"- {relation.subject} | {relation.predicate} | {relation.object} | "
            f"anchor_id={relation.anchor_id}"
        )
    covered_labels = covered_concept_labels(expansion.coverage_map)
    lines.extend(["", "Concepts already covered in the document:"])
    if not covered_labels:
        lines.append("- (none)")
    for label in covered_labels:
        lines.append(f"- {label}")
    lines.extend(["", "Expansion concepts:"])
    if not expansion.terms:
        lines.append("- (none)")
    for term in expansion.terms:
        lines.append(
            f"- {term.concept} | relation_type={term.relation_type or '-'} | "
            f"source={term.source_node or '-'} | rationale={term.rationale}"
        )
    lines.extend(
        [
            "",
            "Return only a JSON object with this compact shape:",
            '{"intents": [["intent", "query", "b0001", 0.8, "short rationale"]]}',
        ]
    )
    return "\n".join(lines) + "\n"


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    confidence = float(value)
    if not math.isfinite(confidence):
        return None
    return min(1.0, max(0.0, confidence))


def _parse_intent_array(
    entry: Sequence[Any],
) -> tuple[str, str, str, float, str] | None:
    if len(entry) < 5:
        return None
    intent = _optional_text(entry[0])
    query = _optional_text(entry[1])
    anchor_id = _optional_text(entry[2])
    confidence = _parse_confidence(entry[3])
    rationale = _optional_text(entry[4])
    if intent is None or query is None or anchor_id is None or confidence is None:
        return None
    if rationale is None:
        return None
    return intent, query, anchor_id, confidence, rationale


def _parse_intents_payload(
    payload: Any,
) -> tuple[list[tuple[str, str, str, float, str]] | None, str | None, str | None]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "search intent response must be a JSON object"
    raw_intents = payload.get("intents", payload.get("search_intents", []))
    if raw_intents is None:
        raw_intents = []
    if not isinstance(raw_intents, list):
        return None, "invalid_payload", "'intents' must be an array"
    intents: list[tuple[str, str, str, float, str]] = []
    for entry in raw_intents:
        if isinstance(entry, (list, tuple)):
            parsed_array = _parse_intent_array(entry)
            if parsed_array is not None:
                intents.append(parsed_array)
            continue
        if not isinstance(entry, dict):
            continue
        intent = _optional_text(entry.get("intent", entry.get("intent_text")))
        query = _optional_text(entry.get("query", entry.get("search_query")))
        confidence = _parse_confidence(entry.get("confidence"))
        rationale = _optional_text(
            entry.get("rationale", entry.get("reason", entry.get("evidence")))
        )
        anchor_id = anchor_from_entry(entry)
        if intent is None or query is None or anchor_id is None or confidence is None:
            continue
        if rationale is None:
            continue
        intents.append((intent, query, anchor_id, confidence, rationale))
    if not intents:
        return None, "empty_payload", "response contained no usable search intents"
    return intents, None, None


def _empty_result() -> SearchIntentResult:
    return SearchIntentResult(intents=(), call_records=())


def infer_search_intents(
    blocks: Sequence[Block],
    relations: RelationExtractionResult,
    expansion: GraphExpansionResult,
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> SearchIntentResult:
    """Run stage 05.5 search intent inference over document-derived inputs."""
    block_list = [block for block in blocks if block.text.strip()]
    if not block_list:
        return _empty_result()

    prompt = build_intent_prompt(
        block_list,
        relations,
        expansion,
        max_intents=config.max_intents,
    )
    raw_text, call_error = call_llm_once(
        llm,
        prompt=prompt,
        system=SEARCH_INTENT_SYSTEM_PROMPT,
        context=context,
        max_tokens=config.max_tokens_per_call,
    )
    if call_error is not None:
        return SearchIntentResult(
            intents=(),
            call_records=(
                StageCallRecord(
                    unit_index=0, status="skipped", error="llm_error", detail=call_error
                ),
            ),
        )

    payload, error_code, detail = parse_json_response(raw_text)
    if error_code is not None:
        return SearchIntentResult(
            intents=(),
            call_records=(
                StageCallRecord(unit_index=0, status="skipped", error=error_code, detail=detail),
            ),
        )

    parsed, payload_error, payload_detail = _parse_intents_payload(payload)
    if payload_error is not None or parsed is None:
        return SearchIntentResult(
            intents=(),
            call_records=(
                StageCallRecord(
                    unit_index=0,
                    status="skipped",
                    error=payload_error or "invalid_payload",
                    detail=payload_detail,
                ),
            ),
        )

    known_anchors = {block.anchor_id for block in block_list}
    anchored = [item for item in parsed if item[2] in known_anchors]
    if not anchored:
        return SearchIntentResult(
            intents=(),
            call_records=(
                StageCallRecord(
                    unit_index=0,
                    status="skipped",
                    error="invalid_payload",
                    detail="no intent entries cited existing block anchors",
                ),
            ),
        )

    kept: list[SearchIntent] = []
    seen_queries: set[str] = set()
    for intent, query, anchor_id, confidence, rationale in anchored:
        query_key = normalize_term(query)
        if query_key in seen_queries:
            continue
        seen_queries.add(query_key)
        kept.append(
            SearchIntent(
                intent=intent,
                query=query,
                anchor_id=anchor_id,
                confidence=confidence,
                rationale=rationale,
            )
        )
        if len(kept) >= config.max_intents:
            break

    return SearchIntentResult(
        intents=tuple(kept),
        call_records=(StageCallRecord(unit_index=0, status="ok"),),
    )


__all__ = [
    "MAX_BLOCK_EXCERPT_CHARS",
    "MAX_HEADING_EXCERPT_CHARS",
    "SEARCH_INTENT_SYSTEM_PROMPT",
    "SearchIntent",
    "SearchIntentResult",
    "build_intent_prompt",
    "infer_search_intents",
]
