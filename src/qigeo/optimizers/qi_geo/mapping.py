"""Stage 04 Knowledge Graph Mapping for QI-GEO (issue #9, #15).

The paper (§IV.B) links extracted entities and relations to identifiers in a
knowledge graph so downstream one-hop expansion operates in a shared semantic
space, but it names no KG, vocabulary schema, prompt, or output format. This
stage makes one LLM call per document over the aggregated stage 03 entity and
relation lists, following ``docs/live-validation-protocol.md`` §9.2.

Output design (issue #15): input items are labelled ``E1..En`` / ``R1..Rm``
and the LLM returns compact index tuples instead of echoing every name::

    {"nodes": [["E1", "kg_id or null", "kg_type or null"]],
     "relations": [["R1", "kg_predicate or null", "relation_type"]]}

Only mapped items need to be listed (omitted items stay local), so the
response stays well below ``max_tokens_per_call: 1024`` for a ~20,000-character
document. Legacy object entries with ``name``/``subject`` keys are still
accepted by the parser for backward compatibility.

Vocabulary file (self-authored format, JSON or YAML; YAML is parsed with
``yaml.safe_load`` so JSON is accepted too)::

    nodes:
      - id: "kg:concept:example"
        type: "concept"          # optional string or null
        names: ["example", "例"]  # optional list of non-empty strings
    relations:
      - id: "kg:relation:defines"
        type: "definitional"     # optional relation facet
        names: ["defines"]

Unknown keys, duplicate ids, a non-mapping root, and an empty vocabulary are
rejected as :class:`KgVocabularyError`. When ``kg_vocabulary_path`` is null the
LLM assigns KG node ids/types from general knowledge. When a vocabulary is
configured, returned ids must exist in that vocabulary; ids outside it are
treated as unmatched. Duplicate entity names and relation triples across
chunks are mapped once, keeping the first occurrence's anchor/chunk provenance.
Every input entity and relation is always kept: unmatched ones become local
nodes/relations (``kg_id``/``kg_predicate`` null, ``mapped=False``) and are
listed in diagnostics. A relative ``kg_vocabulary_path`` resolves against the
current working directory, like :func:`~qigeo.optimizers.qi_geo.config.load_config`.

Following protocol §9.2, empty output, invalid JSON, invalid payloads, and LLM
exceptions are recorded in :class:`StageCallRecord` and all input entities and
relations remain available as local nodes/relations. A vocabulary read or
schema error is recorded as ``vocabulary_error`` and also falls back to local
mappings without calling the LLM. Relation types use the fixed facet set
``definitional``, ``causal``, ``explanatory``, ``mechanistic``, ``metadata``,
``navigation``, and ``other``; stage 05 uses them for the §IV.C filter.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import (
    StageCallRecord,
    call_llm_once,
    normalize_term,
    parse_json_response,
)
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.relations import Entity, Relation

KG_MAPPING_SYSTEM_PROMPT = (
    "You map document entities and relations to knowledge graph node identifiers and types. "
    "Return only valid JSON as requested by the user. Use only the provided names and do not "
    "add facts that are not in the request."
)

RELATION_TYPES = (
    "definitional",
    "causal",
    "explanatory",
    "mechanistic",
    "metadata",
    "navigation",
    "other",
)
FILTERED_RELATION_TYPES = frozenset({"metadata", "navigation"})
PRIORITY_RELATION_TYPES = ("definitional", "causal", "explanatory")
_PRIORITY_RANK = {name: 0 for name in PRIORITY_RELATION_TYPES}
_PRIORITY_RANK["mechanistic"] = 1

_VOCABULARY_ROOT_KEYS = frozenset({"nodes", "relations"})
_VOCABULARY_ENTRY_KEYS = frozenset({"id", "type", "names"})


class KgVocabularyError(ValueError):
    """Raised when a KG vocabulary file cannot be read or validated."""


@dataclass(frozen=True)
class VocabularyEntry:
    """One KG node or relation id in a local vocabulary."""

    id: str
    type: str | None
    names: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "names": list(self.names)}


@dataclass(frozen=True)
class KgVocabulary:
    """Validated local KG vocabulary loaded from ``kg_vocabulary_path``."""

    nodes: tuple[VocabularyEntry, ...]
    relations: tuple[VocabularyEntry, ...]

    @property
    def node_ids(self) -> frozenset[str]:
        return frozenset(entry.id for entry in self.nodes)

    @property
    def relation_ids(self) -> frozenset[str]:
        return frozenset(entry.id for entry in self.relations)

    def node_entry(self, entry_id: str) -> VocabularyEntry | None:
        return next((entry for entry in self.nodes if entry.id == entry_id), None)

    def relation_entry(self, entry_id: str) -> VocabularyEntry | None:
        return next((entry for entry in self.relations if entry.id == entry_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [entry.to_dict() for entry in self.nodes],
            "relations": [entry.to_dict() for entry in self.relations],
        }


def _unknown_keys(mapping: Mapping[Any, Any], allowed: frozenset[str]) -> list[str]:
    return sorted(str(key) for key in set(mapping) - allowed)


def _parse_vocabulary_entries(raw: Any, section: str) -> tuple[VocabularyEntry, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise KgVocabularyError(f"{section} must be a list")
    entries: list[VocabularyEntry] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise KgVocabularyError(f"{section}[{index}] must be a mapping")
        unknown = _unknown_keys(item, _VOCABULARY_ENTRY_KEYS)
        if unknown:
            raise KgVocabularyError(f"unknown key(s) in {section}[{index}]: {', '.join(unknown)}")
        entry_id = item.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise KgVocabularyError(f"{section}[{index}].id must be a non-empty string")
        entry_id = entry_id.strip()
        if entry_id in seen_ids:
            raise KgVocabularyError(f"duplicate {section} id: {entry_id}")
        seen_ids.add(entry_id)
        entry_type = item.get("type")
        if entry_type is not None:
            if not isinstance(entry_type, str) or not entry_type.strip():
                raise KgVocabularyError(
                    f"{section}[{index}].type must be a non-empty string or null"
                )
            entry_type = entry_type.strip()
        raw_names = item.get("names", [])
        if raw_names is None:
            raw_names = []
        if not isinstance(raw_names, list):
            raise KgVocabularyError(f"{section}[{index}].names must be a list")
        names: list[str] = []
        for name in raw_names:
            if not isinstance(name, str) or not name.strip():
                raise KgVocabularyError(f"{section}[{index}].names entries must be strings")
            names.append(name.strip())
        entries.append(VocabularyEntry(id=entry_id, type=entry_type, names=tuple(names)))
    return tuple(entries)


def load_kg_vocabulary(path: str | Path) -> KgVocabulary:
    """Load and validate a local KG vocabulary JSON/YAML file."""
    vocabulary_path = Path(path)
    try:
        raw = yaml.safe_load(vocabulary_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise KgVocabularyError(f"cannot read vocabulary {vocabulary_path}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise KgVocabularyError("vocabulary root must be a mapping")
    unknown = _unknown_keys(raw, _VOCABULARY_ROOT_KEYS)
    if unknown:
        raise KgVocabularyError(f"unknown key(s) in vocabulary: {', '.join(unknown)}")
    nodes = _parse_vocabulary_entries(raw.get("nodes"), "nodes")
    relations = _parse_vocabulary_entries(raw.get("relations"), "relations")
    if not nodes and not relations:
        raise KgVocabularyError("vocabulary contains no nodes or relations")
    return KgVocabulary(nodes=nodes, relations=relations)


def normalize_relation_type(value: Any) -> str | None:
    """Normalize a relation facet; unknown non-empty strings map to ``other``."""
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = value.strip().lower()
    if cleaned in RELATION_TYPES:
        return cleaned
    return "other"


def relation_type_priority(relation_type: str | None) -> int:
    """Return the §IV.C priority rank (lower is higher priority)."""
    if relation_type is None:
        return 2
    return _PRIORITY_RANK.get(relation_type, 2)


@dataclass(frozen=True)
class KgNodeMapping:
    """Mapping of one stage 03 entity to a KG node or a local node."""

    name: str
    local_type: str | None
    kg_id: str | None
    kg_type: str | None
    anchor_id: str | None
    chunk_index: int
    mapped: bool

    @property
    def node_id(self) -> str:
        """KG node id when mapped, otherwise a stable local node id."""
        if self.mapped and self.kg_id:
            return self.kg_id
        return f"local:{normalize_term(self.name)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "local_type": self.local_type,
            "kg_id": self.kg_id,
            "kg_type": self.kg_type,
            "anchor_id": self.anchor_id,
            "chunk_index": self.chunk_index,
            "mapped": self.mapped,
        }


@dataclass(frozen=True)
class KgRelationMapping:
    """Mapping of one stage 03 relation to a KG predicate/facet or a local relation."""

    subject: str
    predicate: str
    object: str
    kg_predicate: str | None
    relation_type: str | None
    anchor_id: str | None
    chunk_index: int
    mapped: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object,
            "kg_predicate": self.kg_predicate,
            "relation_type": self.relation_type,
            "anchor_id": self.anchor_id,
            "chunk_index": self.chunk_index,
            "mapped": self.mapped,
        }


@dataclass(frozen=True)
class KnowledgeGraphMappingResult:
    """Result of stage 04: mapped/local nodes and relations with call records."""

    nodes: tuple[KgNodeMapping, ...]
    relations: tuple[KgRelationMapping, ...]
    vocabulary_path: str | None
    vocabulary_used: bool
    call_records: tuple[StageCallRecord, ...]

    @property
    def unmapped_nodes(self) -> tuple[str, ...]:
        return tuple(node.name for node in self.nodes if not node.mapped)

    @property
    def unmapped_relations(self) -> tuple[str, ...]:
        return tuple(
            f"{relation.subject} | {relation.predicate} | {relation.object}"
            for relation in self.relations
            if not relation.mapped
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [node.to_dict() for node in self.nodes],
            "relations": [relation.to_dict() for relation in self.relations],
            "vocabulary_path": self.vocabulary_path,
            "vocabulary_used": self.vocabulary_used,
            "unmapped_nodes": list(self.unmapped_nodes),
            "unmapped_relations": list(self.unmapped_relations),
            "call_records": [record.to_dict() for record in self.call_records],
        }


def _dedupe_entities(entities: Sequence[Entity]) -> list[Entity]:
    seen: set[str] = set()
    unique: list[Entity] = []
    for entity in entities:
        key = normalize_term(entity.name)
        if key in seen:
            continue
        seen.add(key)
        unique.append(entity)
    return unique


def _dedupe_relations(relations: Sequence[Relation]) -> list[Relation]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[Relation] = []
    for relation in relations:
        key = (
            normalize_term(relation.subject),
            normalize_term(relation.predicate),
            normalize_term(relation.object),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(relation)
    return unique


def _format_vocabulary(vocabulary: KgVocabulary) -> list[str]:
    lines = ["Available KG nodes (id | type | names):"]
    for entry in vocabulary.nodes:
        names = ", ".join(entry.names) if entry.names else "-"
        lines.append(f"- {entry.id} | {entry.type or '-'} | {names}")
    lines.append("Available KG relations (id | type | names):")
    for entry in vocabulary.relations:
        names = ", ".join(entry.names) if entry.names else "-"
        lines.append(f"- {entry.id} | {entry.type or '-'} | {names}")
    return lines


def build_kg_mapping_prompt(
    entities: Sequence[Entity],
    relations: Sequence[Relation],
    *,
    vocabulary: KgVocabulary | None,
) -> str:
    """Return the stage 04 prompt for the aggregated entity and relation list."""
    lines = [
        "Map each entity to a KG node id/type and each relation to a KG predicate and relation "
        "facet.",
    ]
    if vocabulary is not None:
        lines.append(
            "Use only ids from the local vocabulary below. If nothing matches, return null "
            "for kg_id or kg_predicate; the item will be kept as a local node/relation."
        )
        lines.extend(["", *_format_vocabulary(vocabulary)])
    else:
        lines.append(
            "No local vocabulary is provided; assign concise KG node ids and types from general "
            "knowledge. Return null for kg_id or kg_predicate when no mapping is appropriate."
        )
    lines.extend(["", "Entities (reference each by its id E#):"])
    if not entities:
        lines.append("- (none)")
    for index, entity in enumerate(entities, start=1):
        lines.append(
            f"- E{index} | name={entity.name} | local_type={entity.entity_type or '-'} | "
            f"anchor_id={entity.anchor_id}"
        )
    lines.extend(["", "Relations (reference each by its id R#):"])
    if not relations:
        lines.append("- (none)")
    for index, relation in enumerate(relations, start=1):
        lines.append(
            f"- R{index} | subject={relation.subject} | predicate={relation.predicate} | "
            f"object={relation.object} | anchor_id={relation.anchor_id}"
        )
    allowed = ", ".join(RELATION_TYPES)
    lines.extend(
        [
            "",
            "List only items that map to a KG id or facet; omit unmapped items (they stay local).",
            "Return only a JSON object with this compact shape:",
            '{"nodes": [["E1", "kg_id or null", "kg_type or null"]],',
            ' "relations": [["R1", "kg_predicate or null", "relation_type or null"]]}',
            f"relation_type must be one of {allowed} or null. Keep ids and types short.",
        ]
    )
    return "\n".join(lines) + "\n"


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_node_entry(entry: dict[str, Any]) -> tuple[str, str | None, str | None] | None:
    name = entry.get("name", entry.get("entity"))
    if not isinstance(name, str) or not name.strip():
        return None
    kg_id = _optional_text(entry.get("kg_id", entry.get("node_id", entry.get("id"))))
    kg_type = _optional_text(entry.get("kg_type", entry.get("type")))
    return name.strip(), kg_id, kg_type


def _parse_relation_entry(
    entry: dict[str, Any],
) -> tuple[str, str, str, str | None, str | None] | None:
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
        return None
    kg_predicate = _optional_text(
        entry.get("kg_predicate", entry.get("kg_relation", entry.get("relation_id")))
    )
    relation_type = normalize_relation_type(entry.get("relation_type", entry.get("type")))
    return subject.strip(), predicate.strip(), obj.strip(), kg_predicate, relation_type


def _parse_node_array(
    entry: Sequence[Any], node_index: Mapping[str, str]
) -> tuple[str, str | None, str | None] | None:
    if len(entry) < 2:
        return None
    raw_id = entry[0]
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    raw_id = raw_id.strip()
    name = node_index.get(raw_id.upper(), node_index.get(raw_id, raw_id))
    kg_id = _optional_text(entry[1])
    kg_type = _optional_text(entry[2]) if len(entry) > 2 else None
    if kg_id is None and kg_type is None:
        return None
    return name, kg_id, kg_type


def _parse_relation_array(
    entry: Sequence[Any], relation_index: Mapping[str, tuple[str, str, str]]
) -> tuple[str, str, str, str | None, str | None] | None:
    if len(entry) == 3:
        raw_id = entry[0]
        if not isinstance(raw_id, str) or not raw_id.strip():
            return None
        raw_id = raw_id.strip()
        triple = relation_index.get(raw_id.upper(), relation_index.get(raw_id))
        if triple is None:
            return None
        kg_predicate = _optional_text(entry[1])
        relation_type = normalize_relation_type(entry[2])
    elif len(entry) == 5:
        subject, predicate, obj = entry[0], entry[1], entry[2]
        if not (
            isinstance(subject, str)
            and subject.strip()
            and isinstance(predicate, str)
            and predicate.strip()
            and isinstance(obj, str)
            and obj.strip()
        ):
            return None
        triple = (subject.strip(), predicate.strip(), obj.strip())
        kg_predicate = _optional_text(entry[3])
        relation_type = normalize_relation_type(entry[4])
    else:
        return None
    if kg_predicate is None and relation_type is None:
        return None
    return triple[0], triple[1], triple[2], kg_predicate, relation_type


def _parse_mapping_payload(
    payload: Any,
    *,
    node_index: Mapping[str, str] | None = None,
    relation_index: Mapping[str, tuple[str, str, str]] | None = None,
) -> tuple[
    tuple[
        list[tuple[str, str | None, str | None]],
        list[tuple[str, str, str, str | None, str | None]],
    ]
    | None,
    str | None,
    str | None,
]:
    node_map = node_index or {}
    relation_map = relation_index or {}
    if not isinstance(payload, dict):
        return None, "invalid_payload", "KG mapping response must be a JSON object"
    raw_nodes = payload.get("nodes", [])
    raw_relations = payload.get("relations", [])
    if raw_nodes is None:
        raw_nodes = []
    if raw_relations is None:
        raw_relations = []
    if not isinstance(raw_nodes, list) or not isinstance(raw_relations, list):
        return None, "invalid_payload", "'nodes' and 'relations' must be arrays"
    nodes: list[tuple[str, str | None, str | None]] = []
    for entry in raw_nodes:
        if isinstance(entry, dict):
            parsed_node = _parse_node_entry(entry)
        elif isinstance(entry, (list, tuple)):
            parsed_node = _parse_node_array(entry, node_map)
        else:
            continue
        if parsed_node is not None:
            nodes.append(parsed_node)
    parsed_relations: list[tuple[str, str, str, str | None, str | None]] = []
    for entry in raw_relations:
        if isinstance(entry, dict):
            parsed_relation = _parse_relation_entry(entry)
        elif isinstance(entry, (list, tuple)):
            parsed_relation = _parse_relation_array(entry, relation_map)
        else:
            continue
        if parsed_relation is not None:
            parsed_relations.append(parsed_relation)
    if not nodes and not parsed_relations:
        return None, "empty_payload", "response contained no usable node or relation mappings"
    return (nodes, parsed_relations), None, None


def _local_node(entity: Entity) -> KgNodeMapping:
    return KgNodeMapping(
        name=entity.name,
        local_type=entity.entity_type,
        kg_id=None,
        kg_type=None,
        anchor_id=entity.anchor_id,
        chunk_index=entity.chunk_index,
        mapped=False,
    )


def _local_relation(relation: Relation) -> KgRelationMapping:
    return KgRelationMapping(
        subject=relation.subject,
        predicate=relation.predicate,
        object=relation.object,
        kg_predicate=None,
        relation_type=None,
        anchor_id=relation.anchor_id,
        chunk_index=relation.chunk_index,
        mapped=False,
    )


def _build_local_result(
    entities: Sequence[Entity],
    relations: Sequence[Relation],
    *,
    vocabulary_path: str | None,
    call_records: Sequence[StageCallRecord],
) -> KnowledgeGraphMappingResult:
    return KnowledgeGraphMappingResult(
        nodes=tuple(_local_node(entity) for entity in entities),
        relations=tuple(_local_relation(relation) for relation in relations),
        vocabulary_path=vocabulary_path,
        vocabulary_used=False,
        call_records=tuple(call_records),
    )


def map_knowledge_graph(
    entities: Sequence[Entity],
    relations: Sequence[Relation],
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> KnowledgeGraphMappingResult:
    """Run stage 04 KG mapping over the aggregated stage 03 entities and relations."""
    unique_entities = _dedupe_entities(entities)
    unique_relations = _dedupe_relations(relations)
    if not unique_entities and not unique_relations:
        return KnowledgeGraphMappingResult(
            nodes=(),
            relations=(),
            vocabulary_path=config.kg_vocabulary_path,
            vocabulary_used=False,
            call_records=(),
        )

    vocabulary: KgVocabulary | None = None
    if config.kg_vocabulary_path is not None:
        try:
            vocabulary = load_kg_vocabulary(config.kg_vocabulary_path)
        except KgVocabularyError as exc:
            record = StageCallRecord(
                unit_index=0,
                status="skipped",
                error="vocabulary_error",
                detail=str(exc),
            )
            return _build_local_result(
                unique_entities,
                unique_relations,
                vocabulary_path=config.kg_vocabulary_path,
                call_records=(record,),
            )

    prompt = build_kg_mapping_prompt(unique_entities, unique_relations, vocabulary=vocabulary)
    node_index = {f"E{index + 1}": entity.name for index, entity in enumerate(unique_entities)}
    relation_index = {
        f"R{index + 1}": (relation.subject, relation.predicate, relation.object)
        for index, relation in enumerate(unique_relations)
    }
    raw_text, call_error = call_llm_once(
        llm,
        prompt=prompt,
        system=KG_MAPPING_SYSTEM_PROMPT,
        context=context,
        max_tokens=config.max_tokens_per_call,
    )
    if call_error is not None:
        record = StageCallRecord(
            unit_index=0, status="skipped", error="llm_error", detail=call_error
        )
        return _build_local_result(
            unique_entities,
            unique_relations,
            vocabulary_path=config.kg_vocabulary_path,
            call_records=(record,),
        )

    payload, error_code, detail = parse_json_response(raw_text)
    if error_code is not None:
        record = StageCallRecord(unit_index=0, status="skipped", error=error_code, detail=detail)
        return _build_local_result(
            unique_entities,
            unique_relations,
            vocabulary_path=config.kg_vocabulary_path,
            call_records=(record,),
        )

    parsed, payload_error, payload_detail = _parse_mapping_payload(
        payload, node_index=node_index, relation_index=relation_index
    )
    if payload_error is not None or parsed is None:
        record = StageCallRecord(
            unit_index=0,
            status="skipped",
            error=payload_error or "invalid_payload",
            detail=payload_detail,
        )
        return _build_local_result(
            unique_entities,
            unique_relations,
            vocabulary_path=config.kg_vocabulary_path,
            call_records=(record,),
        )

    node_entries, relation_entries = parsed
    nodes_by_name: dict[str, tuple[str | None, str | None]] = {}
    for name, kg_id, kg_type in node_entries:
        nodes_by_name.setdefault(normalize_term(name), (kg_id, kg_type))
    relations_by_key: dict[tuple[str, str, str], tuple[str | None, str | None]] = {}
    for subject, predicate, obj, kg_predicate, relation_type in relation_entries:
        key = (normalize_term(subject), normalize_term(predicate), normalize_term(obj))
        relations_by_key.setdefault(key, (kg_predicate, relation_type))

    node_ids = vocabulary.node_ids if vocabulary is not None else None
    relation_ids = vocabulary.relation_ids if vocabulary is not None else None

    nodes: list[KgNodeMapping] = []
    for entity in unique_entities:
        parsed_node = nodes_by_name.get(normalize_term(entity.name))
        kg_id = parsed_node[0] if parsed_node is not None else None
        kg_type = parsed_node[1] if parsed_node is not None else None
        if vocabulary is not None:
            mapped = kg_id is not None and kg_id in node_ids
            if mapped and kg_type is None:
                vocab_entry = vocabulary.node_entry(kg_id)
                kg_type = vocab_entry.type if vocab_entry is not None else None
        else:
            mapped = kg_id is not None
        nodes.append(
            KgNodeMapping(
                name=entity.name,
                local_type=entity.entity_type,
                kg_id=kg_id if mapped else None,
                kg_type=kg_type if mapped else None,
                anchor_id=entity.anchor_id,
                chunk_index=entity.chunk_index,
                mapped=mapped,
            )
        )

    mapped_relations: list[KgRelationMapping] = []
    for relation in unique_relations:
        key = (
            normalize_term(relation.subject),
            normalize_term(relation.predicate),
            normalize_term(relation.object),
        )
        parsed_relation = relations_by_key.get(key)
        kg_predicate = parsed_relation[0] if parsed_relation is not None else None
        relation_type = parsed_relation[1] if parsed_relation is not None else None
        if vocabulary is not None:
            mapped = kg_predicate is not None and kg_predicate in relation_ids
            if mapped and relation_type is None:
                vocab_entry = vocabulary.relation_entry(kg_predicate)
                relation_type = normalize_relation_type(
                    vocab_entry.type if vocab_entry is not None else None
                )
        else:
            mapped = kg_predicate is not None
        mapped_relations.append(
            KgRelationMapping(
                subject=relation.subject,
                predicate=relation.predicate,
                object=relation.object,
                kg_predicate=kg_predicate if mapped else None,
                relation_type=relation_type,
                anchor_id=relation.anchor_id,
                chunk_index=relation.chunk_index,
                mapped=mapped,
            )
        )

    return KnowledgeGraphMappingResult(
        nodes=tuple(nodes),
        relations=tuple(mapped_relations),
        vocabulary_path=config.kg_vocabulary_path,
        vocabulary_used=vocabulary is not None,
        call_records=(StageCallRecord(unit_index=0, status="ok"),),
    )


__all__ = [
    "FILTERED_RELATION_TYPES",
    "KG_MAPPING_SYSTEM_PROMPT",
    "PRIORITY_RELATION_TYPES",
    "RELATION_TYPES",
    "KgNodeMapping",
    "KgRelationMapping",
    "KgVocabulary",
    "KgVocabularyError",
    "KnowledgeGraphMappingResult",
    "VocabularyEntry",
    "build_kg_mapping_prompt",
    "load_kg_vocabulary",
    "map_knowledge_graph",
    "normalize_relation_type",
    "relation_type_priority",
]
