"""Stage 05 Graph Expansion and coverage mapping for QI-GEO (issue #9, #15).

The paper (§IV.C) retrieves one-hop neighbors for each linked entity, filters
relations that primarily encode metadata or navigational information, and
prioritizes relation types that capture definitional, causal, or explanatory
information. Alongside expansion it builds a coverage map recording the
entity–relation pairs already expressed in the document; expansion concepts
missing from that map become candidate gaps. The paper gives no prompt or
schema, so this implementation makes one document-level LLM call (protocol
§9.2) with a self-authored prompt and JSON contract built only from stage 04
output.

Output design (issue #15): the LLM returns compact term arrays with a short
rationale instead of a long prose explanation, keeping the response within
``max_tokens_per_call: 1024`` for the default ``max_expansion_terms: 20``::

    {"terms": [["concept", "source_node", "relation_type", "short rationale", "b0001"]]}

Legacy object entries with ``concept``/``rationale`` keys are still accepted
by the parser for backward compatibility.

Deterministic enforcement of §IV.C mirrors the prompt instructions:

* input relations whose stage 04 relation facet is ``metadata`` or
  ``navigation`` are excluded from the expansion prompt and recorded in
  ``filtered_relations``;
* remaining input relations are ordered with definitional, causal, and
  explanatory relations first;
* returned terms whose ``relation_type`` is metadata/navigation are discarded,
  remaining terms are stably ordered with definitional/causal/explanatory
  first, deduplicated by normalized ``(concept, source node)`` pair, and capped
  at ``max_expansion_terms``. The pair key keeps expansions per entity: the
  same concept reached from two different entities stays as two terms, while
  the same concept from the same entity is dropped as a duplicate (issue #38; a
  concept-only key collapsed THCNM/CBX/H4CBH/CRDB/CBG/CBD into one
  「カンナビノイド」 term and discarded the entity-specific ones).

The coverage map is built deterministically from stage 04 nodes and relations:
covered terms include every entity/node name, every relation subject and
object, ``"<subject> <predicate>"``, ``"<object> <predicate>"``, and
``"<subject> <predicate> <object>"`` (normalized with
:func:`normalize_term`). Stage 06 excludes gap candidates whose concept matches
a covered term.

Failure handling follows protocol §9.2: empty output, invalid JSON, invalid
payloads, and LLM exceptions produce an empty term list with a recorded
:class:`StageCallRecord`; the coverage map is still returned so stage 06 can
continue using document-only information.
"""

from __future__ import annotations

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
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.mapping import (
    FILTERED_RELATION_TYPES,
    KgNodeMapping,
    KgRelationMapping,
    KnowledgeGraphMappingResult,
    normalize_relation_type,
    relation_type_priority,
)

GRAPH_EXPANSION_SYSTEM_PROMPT = (
    "You expand a document knowledge graph by one hop to related concepts. "
    "Return only valid JSON as requested by the user. Exclude metadata and navigational "
    "relations, prioritize definitional, causal, and explanatory relations, and use only the "
    "supplied nodes, relations, and fixed instructions."
)


@dataclass(frozen=True)
class CoverageEntry:
    """One entity–relation pair (or entity alone) already expressed in the document."""

    entity: str
    relation: str | None = None
    object: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"entity": self.entity, "relation": self.relation, "object": self.object}


@dataclass(frozen=True)
class ExpansionTerm:
    """One one-hop concept returned by stage 05 with its supporting rationale."""

    concept: str
    source_node: str | None
    relation_type: str | None
    rationale: str
    anchor_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept": self.concept,
            "source_node": self.source_node,
            "relation_type": self.relation_type,
            "rationale": self.rationale,
            "anchor_id": self.anchor_id,
        }


@dataclass(frozen=True)
class GraphExpansionResult:
    """Result of stage 05: expansion terms, coverage map, and call records."""

    terms: tuple[ExpansionTerm, ...]
    coverage_map: tuple[CoverageEntry, ...]
    filtered_relations: tuple[KgRelationMapping, ...]
    discarded_concepts: tuple[str, ...]
    call_records: tuple[StageCallRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "terms": [term.to_dict() for term in self.terms],
            "coverage_map": [entry.to_dict() for entry in self.coverage_map],
            "filtered_relations": [relation.to_dict() for relation in self.filtered_relations],
            "discarded_concepts": list(self.discarded_concepts),
            "call_records": [record.to_dict() for record in self.call_records],
        }


def build_coverage_map(mapping: KnowledgeGraphMappingResult) -> tuple[CoverageEntry, ...]:
    """Derive the stage 05 coverage map from mapped/local stage 04 nodes and relations."""
    entries: list[CoverageEntry] = []
    seen: set[tuple[str, str, str]] = set()

    def _add(entry: CoverageEntry) -> None:
        key = (
            normalize_term(entry.entity),
            normalize_term(entry.relation) if entry.relation is not None else "",
            normalize_term(entry.object) if entry.object is not None else "",
        )
        if key in seen:
            return
        seen.add(key)
        entries.append(entry)

    for node in mapping.nodes:
        _add(CoverageEntry(entity=node.name))
    for relation in mapping.relations:
        _add(
            CoverageEntry(
                entity=relation.subject,
                relation=relation.predicate,
                object=relation.object,
            )
        )
    return tuple(entries)


def covered_term_keys(coverage_map: Sequence[CoverageEntry]) -> frozenset[str]:
    """Return normalized term keys treated as already covered in the document."""
    keys: set[str] = set()
    for entry in coverage_map:
        keys.add(normalize_term(entry.entity))
        if entry.relation is None:
            continue
        keys.add(normalize_term(f"{entry.entity} {entry.relation}"))
        if entry.object is not None:
            keys.add(normalize_term(entry.object))
            keys.add(normalize_term(f"{entry.object} {entry.relation}"))
            keys.add(normalize_term(f"{entry.entity} {entry.relation} {entry.object}"))
    return frozenset(keys)


def covered_concept_labels(coverage_map: Sequence[CoverageEntry]) -> tuple[str, ...]:
    """Return unique entity/object labels for showing covered concepts in prompts."""
    labels: list[str] = []
    seen: set[str] = set()
    for entry in coverage_map:
        for label in (entry.entity, entry.object):
            if label is None:
                continue
            key = normalize_term(label)
            if key in seen:
                continue
            seen.add(key)
            labels.append(label)
    return tuple(labels)


def _partition_relations(
    relations: Sequence[KgRelationMapping],
) -> tuple[list[KgRelationMapping], list[KgRelationMapping]]:
    kept = [
        relation for relation in relations if relation.relation_type not in FILTERED_RELATION_TYPES
    ]
    filtered = [
        relation for relation in relations if relation.relation_type in FILTERED_RELATION_TYPES
    ]
    kept.sort(key=lambda relation: relation_type_priority(relation.relation_type))
    return kept, filtered


def _format_node(node: KgNodeMapping) -> str:
    return (
        f"- node_id={node.node_id} | name={node.name} | "
        f"type={node.kg_type or node.local_type or '-'} | mapped={str(node.mapped).lower()}"
    )


def build_expansion_prompt(
    nodes: Sequence[KgNodeMapping],
    relations: Sequence[KgRelationMapping],
    *,
    max_expansion_terms: int,
) -> str:
    """Return the stage 05 prompt for the kept stage 04 nodes and relations."""
    lines = [
        "Expand the document knowledge graph below by one hop.",
        f"Return at most {max_expansion_terms} related concepts.",
        "Exclude relations that primarily encode metadata or navigational information.",
        "Prioritize definitional, causal, and explanatory relations.",
        "Each concept must include a rationale explaining its one-hop connection to a supplied "
        "node or relation. Do not add unrelated facts.",
        "",
        "Nodes:",
    ]
    if not nodes:
        lines.append("- (none)")
    for node in nodes:
        lines.append(_format_node(node))
    lines.extend(["", "Relations (metadata/navigation excluded, priority types first):"])
    if not relations:
        lines.append("- (none)")
    for relation in relations:
        lines.append(
            f"- {relation.subject} --{relation.predicate}--> {relation.object} | "
            f"relation_type={relation.relation_type or '-'} | "
            f"kg_predicate={relation.kg_predicate or '-'} | anchor_id={relation.anchor_id}"
        )
    lines.extend(
        [
            "",
            "Return only a JSON object with this compact shape:",
            '{"terms": [["concept", "source_node", "relation_type", "short rationale", "b0001"]]}',
            "Keep each rationale to one short sentence (under 40 characters).",
        ]
    )
    return "\n".join(lines) + "\n"


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_expansion_term_array(
    entry: Sequence[Any],
) -> tuple[str, str | None, str | None, str, str | None] | None:
    if len(entry) < 4:
        return None
    concept = entry[0]
    rationale = entry[3]
    if not (
        isinstance(concept, str)
        and concept.strip()
        and isinstance(rationale, str)
        and rationale.strip()
    ):
        return None
    source_node = _optional_text(entry[1])
    relation_type = normalize_relation_type(entry[2])
    anchor_id = _optional_text(entry[4]) if len(entry) > 4 else None
    return concept.strip(), source_node, relation_type, rationale.strip(), anchor_id


def _parse_expansion_payload(
    payload: Any,
) -> tuple[
    list[tuple[str, str | None, str | None, str, str | None]] | None, str | None, str | None
]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "graph expansion response must be a JSON object"
    raw_terms = payload.get("terms", payload.get("concepts", []))
    if raw_terms is None:
        raw_terms = []
    if not isinstance(raw_terms, list):
        return None, "invalid_payload", "'terms' must be an array"
    terms: list[tuple[str, str | None, str | None, str, str | None]] = []
    for entry in raw_terms:
        if isinstance(entry, (list, tuple)):
            parsed_array = _parse_expansion_term_array(entry)
            if parsed_array is not None:
                terms.append(parsed_array)
            continue
        if not isinstance(entry, dict):
            continue
        concept = entry.get("concept", entry.get("name", entry.get("term")))
        rationale = entry.get(
            "rationale",
            entry.get("evidence", entry.get("basis", entry.get("justification"))),
        )
        if not (
            isinstance(concept, str)
            and concept.strip()
            and isinstance(rationale, str)
            and rationale.strip()
        ):
            continue
        source_node = _optional_text(
            entry.get("source_node", entry.get("source", entry.get("source_entity")))
        )
        relation_type = normalize_relation_type(entry.get("relation_type", entry.get("relation")))
        terms.append(
            (
                concept.strip(),
                source_node,
                relation_type,
                rationale.strip(),
                anchor_from_entry(entry),
            )
        )
    if not terms:
        return None, "empty_payload", "response contained no usable expansion terms"
    return terms, None, None


def expand_graph(
    mapping: KnowledgeGraphMappingResult,
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> GraphExpansionResult:
    """Run stage 05 one-hop expansion over stage 04 mapping results."""
    coverage_map = build_coverage_map(mapping)
    kept_relations, filtered_relations = _partition_relations(mapping.relations)
    if not mapping.nodes and not kept_relations:
        return GraphExpansionResult(
            terms=(),
            coverage_map=coverage_map,
            filtered_relations=tuple(filtered_relations),
            discarded_concepts=(),
            call_records=(),
        )

    prompt = build_expansion_prompt(
        mapping.nodes,
        kept_relations,
        max_expansion_terms=config.max_expansion_terms,
    )
    raw_text, call_error = call_llm_once(
        llm,
        prompt=prompt,
        system=GRAPH_EXPANSION_SYSTEM_PROMPT,
        context=context,
        max_tokens=config.max_tokens_per_call,
    )
    if call_error is not None:
        return GraphExpansionResult(
            terms=(),
            coverage_map=coverage_map,
            filtered_relations=tuple(filtered_relations),
            discarded_concepts=(),
            call_records=(
                StageCallRecord(
                    unit_index=0, status="skipped", error="llm_error", detail=call_error
                ),
            ),
        )

    payload, error_code, detail = parse_json_response(raw_text)
    if error_code is not None:
        return GraphExpansionResult(
            terms=(),
            coverage_map=coverage_map,
            filtered_relations=tuple(filtered_relations),
            discarded_concepts=(),
            call_records=(
                StageCallRecord(unit_index=0, status="skipped", error=error_code, detail=detail),
            ),
        )

    parsed, payload_error, payload_detail = _parse_expansion_payload(payload)
    if payload_error is not None or parsed is None:
        return GraphExpansionResult(
            terms=(),
            coverage_map=coverage_map,
            filtered_relations=tuple(filtered_relations),
            discarded_concepts=(),
            call_records=(
                StageCallRecord(
                    unit_index=0,
                    status="skipped",
                    error=payload_error or "invalid_payload",
                    detail=payload_detail,
                ),
            ),
        )

    kept_terms: list[ExpansionTerm] = []
    discarded: list[str] = []
    seen_terms: set[tuple[str, str]] = set()
    for concept, source_node, relation_type, rationale, anchor_id in parsed:
        # Deduplicate per (concept, source node) so distinct entities keep their own
        # expansions instead of collapsing into one shared parent concept (issue #38).
        term_key = (normalize_term(concept), normalize_term(source_node or ""))
        if relation_type in FILTERED_RELATION_TYPES or term_key in seen_terms:
            discarded.append(concept)
            continue
        seen_terms.add(term_key)
        kept_terms.append(
            ExpansionTerm(
                concept=concept,
                source_node=source_node,
                relation_type=relation_type,
                rationale=rationale,
                anchor_id=anchor_id,
            )
        )

    kept_terms.sort(key=lambda term: relation_type_priority(term.relation_type))
    if len(kept_terms) > config.max_expansion_terms:
        discarded.extend(term.concept for term in kept_terms[config.max_expansion_terms :])
        kept_terms = kept_terms[: config.max_expansion_terms]

    return GraphExpansionResult(
        terms=tuple(kept_terms),
        coverage_map=coverage_map,
        filtered_relations=tuple(filtered_relations),
        discarded_concepts=tuple(discarded),
        call_records=(StageCallRecord(unit_index=0, status="ok"),),
    )


__all__ = [
    "GRAPH_EXPANSION_SYSTEM_PROMPT",
    "CoverageEntry",
    "ExpansionTerm",
    "GraphExpansionResult",
    "build_coverage_map",
    "build_expansion_prompt",
    "covered_concept_labels",
    "covered_term_keys",
    "expand_graph",
]
