"""Stage 07 Gap Ranking for QI-GEO (issue #10).

The paper (§IV.D) ranks candidate gaps with convergence-based scoring:
concepts independently supported by multiple entities or relations are more
important. It gives no score formula or weights, so this module defines a
fully deterministic ranking (zero LLM calls, protocol §9.2) from document-
derived stage outputs only::

    score = SCORE_WEIGHT_CONVERGENCE * convergence
          + SCORE_WEIGHT_RELATION_IMPORTANCE * relation_importance
          + SCORE_WEIGHT_CONFIDENCE * confidence

with the default weights ``2.0``, ``1.0`` and ``0.5``. The components are:

* ``convergence = len(support_entities) + len(support_blocks)``. This is the
  convergence count: distinct supporting entity/node labels and distinct
  supporting block anchors for the gap.
  - ``support_entities`` collects:
    1. stage 03 entity names whose normalized text appears in the gap's
       normalized evidence text (``concept + explanation + rationale``);
    2. the resolved ``source_node`` label of stage 05 expansion terms whose
       normalized concept equals the gap's normalized concept (node ids are
       resolved to their stage 04 node name when possible).
  - ``support_blocks`` collects distinct anchors from: the gap anchor itself,
    matched expansion terms, matched stage 03 entities, and stage 03
    relations whose subject or object is mentioned in the gap evidence.
* ``relation_importance`` is the maximum facet importance across matched
  expansion terms and matched stage 04 relation mappings. Facet values are
  ``definitional`` / ``causal`` = 1.0, ``explanatory`` = 0.8,
  ``mechanistic`` = 0.6, ``other`` = 0.3, ``metadata`` / ``navigation`` = 0.0;
  missing or unknown facets use 0.2. When no facet matches, importance is 0.0.
* ``confidence`` is the stage 06 gap confidence already clamped to [0, 1].

Scores are rounded to 6 decimal places. Candidates are sorted by descending
score, then by anchor position (block start offset, then block index), and
finally by discovery order for full determinism. The top ``max_gaps`` entries
are marked ``selected=True``; the remaining candidates stay in ``ranked_gaps``
with ``selected=False`` for diagnostics. Unknown anchors sort after known ones.

Selection spreads across anchors (issue #38): stage 08 applies at most one
edit per anchor, so a pile of high-scoring gaps on one block crowded out other
anchors and produced ``anchor_already_edited`` discards. Selected entries are
therefore chosen in two passes over the rank order: the first pass takes at
most one candidate per anchor, and the second pass fills any remaining slots
with the next-ranked candidates, so the selected count stays
``min(max_gaps, candidates)`` and gaps on an already-edited anchor remain
available as fallbacks when its first attempt is discarded. ``rank`` still
reflects the score order; only ``selected`` changes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.optimizers.qi_geo._common import normalize_term
from qigeo.optimizers.qi_geo.blocks import Block
from qigeo.optimizers.qi_geo.expansion import ExpansionTerm, GraphExpansionResult
from qigeo.optimizers.qi_geo.gaps import InformationGap
from qigeo.optimizers.qi_geo.mapping import KnowledgeGraphMappingResult
from qigeo.optimizers.qi_geo.relations import RelationExtractionResult

SCORE_WEIGHT_CONVERGENCE = 2.0
SCORE_WEIGHT_RELATION_IMPORTANCE = 1.0
SCORE_WEIGHT_CONFIDENCE = 0.5

RELATION_TYPE_IMPORTANCE: dict[str, float] = {
    "definitional": 1.0,
    "causal": 1.0,
    "explanatory": 0.8,
    "mechanistic": 0.6,
    "metadata": 0.0,
    "navigation": 0.0,
    "other": 0.3,
}
DEFAULT_RELATION_IMPORTANCE = 0.2


def relation_type_importance(relation_type: str | None) -> float:
    """Return the deterministic importance weight for a relation facet."""
    if relation_type is None:
        return DEFAULT_RELATION_IMPORTANCE
    return RELATION_TYPE_IMPORTANCE.get(relation_type, DEFAULT_RELATION_IMPORTANCE)


@dataclass(frozen=True)
class RankedGap:
    """One scored gap candidate with its rank and supporting evidence."""

    rank: int
    gap: InformationGap
    score: float
    convergence: int
    support_entities: tuple[str, ...]
    support_blocks: tuple[str, ...]
    relation_importance: float
    anchor_start: int | None
    anchor_index: int | None
    selected: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "score": self.score,
            "selected": self.selected,
            "gap": self.gap.to_dict(),
            "convergence": self.convergence,
            "support_entities": list(self.support_entities),
            "support_blocks": list(self.support_blocks),
            "relation_importance": self.relation_importance,
            "confidence": self.gap.confidence,
            "anchor_start": self.anchor_start,
            "anchor_index": self.anchor_index,
        }


@dataclass(frozen=True)
class GapRankingResult:
    """Result of stage 07: all scored candidates plus the selected top K."""

    ranked_gaps: tuple[RankedGap, ...]
    max_gaps: int
    total_candidates: int

    @property
    def selected_gaps(self) -> tuple[RankedGap, ...]:
        """The top ``max_gaps`` candidates selected for stage 08."""
        return tuple(ranked for ranked in self.ranked_gaps if ranked.selected)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ranked_gaps": [ranked.to_dict() for ranked in self.ranked_gaps],
            "selected_anchor_ids": [ranked.gap.anchor_id for ranked in self.selected_gaps],
            "max_gaps": self.max_gaps,
            "total_candidates": self.total_candidates,
            "weights": {
                "convergence": SCORE_WEIGHT_CONVERGENCE,
                "relation_importance": SCORE_WEIGHT_RELATION_IMPORTANCE,
                "confidence": SCORE_WEIGHT_CONFIDENCE,
            },
        }


def _matched_expansion_terms(
    gap: InformationGap, expansion: GraphExpansionResult
) -> tuple[ExpansionTerm, ...]:
    concept_key = normalize_term(gap.concept)
    return tuple(
        term
        for term in expansion.terms
        if concept_key and normalize_term(term.concept) == concept_key
    )


def _gap_evidence(gap: InformationGap) -> str:
    return normalize_term(" ".join((gap.concept, gap.explanation, gap.rationale)))


def _score_gap(
    gap: InformationGap,
    *,
    evidence: str,
    relations: RelationExtractionResult,
    expansion: GraphExpansionResult,
    mapping: KnowledgeGraphMappingResult,
    node_name_by_id: dict[str, str],
) -> tuple[int, tuple[str, ...], tuple[str, ...], float]:
    matched_terms = _matched_expansion_terms(gap, expansion)

    support_entities: list[str] = []
    seen_entities: set[str] = set()

    def _add_entity(label: str) -> None:
        key = normalize_term(label)
        if not key or key in seen_entities:
            return
        seen_entities.add(key)
        support_entities.append(label)

    for entity in relations.entities:
        key = normalize_term(entity.name)
        if key and key in evidence:
            _add_entity(entity.name)
    for term in matched_terms:
        if term.source_node:
            _add_entity(node_name_by_id.get(term.source_node, term.source_node))

    support_blocks: list[str] = []
    seen_blocks: set[str] = set()

    def _add_block(anchor_id: str | None) -> None:
        if not anchor_id or anchor_id in seen_blocks:
            return
        seen_blocks.add(anchor_id)
        support_blocks.append(anchor_id)

    _add_block(gap.anchor_id)
    for term in matched_terms:
        _add_block(term.anchor_id)
    for entity in relations.entities:
        key = normalize_term(entity.name)
        if key and (key in evidence or key in seen_entities):
            _add_block(entity.anchor_id)
    for relation in relations.relations:
        subject_key = normalize_term(relation.subject)
        object_key = normalize_term(relation.object)
        if (subject_key and (subject_key in evidence or subject_key in seen_entities)) or (
            object_key and (object_key in evidence or object_key in seen_entities)
        ):
            _add_block(relation.anchor_id)

    relation_types: list[str | None] = [term.relation_type for term in matched_terms]
    for relation in mapping.relations:
        subject_key = normalize_term(relation.subject)
        object_key = normalize_term(relation.object)
        if (subject_key and (subject_key in evidence or subject_key in seen_entities)) or (
            object_key and (object_key in evidence or object_key in seen_entities)
        ):
            relation_types.append(relation.relation_type)
    relation_importance = (
        max(relation_type_importance(relation_type) for relation_type in relation_types)
        if relation_types
        else 0.0
    )
    convergence = len(support_entities) + len(support_blocks)
    return (
        convergence,
        tuple(support_entities),
        tuple(support_blocks),
        relation_importance,
    )


def _select_spread_positions(anchor_ids: Sequence[str], max_gaps: int) -> set[int]:
    """Return ranked positions to select, at most one per anchor first."""
    selected: set[int] = set()
    used_anchors: set[str] = set()
    for position, anchor_id in enumerate(anchor_ids):
        if len(selected) >= max_gaps:
            break
        if anchor_id in used_anchors:
            continue
        selected.add(position)
        used_anchors.add(anchor_id)
    for position in range(len(anchor_ids)):
        if len(selected) >= max_gaps:
            break
        selected.add(position)
    return selected


def rank_gaps(
    gaps: Sequence[InformationGap],
    *,
    relations: RelationExtractionResult,
    expansion: GraphExpansionResult,
    mapping: KnowledgeGraphMappingResult,
    blocks: Sequence[Block],
    max_gaps: int,
) -> GapRankingResult:
    """Score gap candidates deterministically and keep the top ``max_gaps``."""
    candidate_list = list(gaps)
    if not candidate_list:
        return GapRankingResult(ranked_gaps=(), max_gaps=max_gaps, total_candidates=0)

    anchor_start: dict[str, int] = {}
    anchor_index: dict[str, int] = {}
    for index, block in enumerate(blocks):
        anchor_start.setdefault(block.anchor_id, block.start)
        anchor_index.setdefault(block.anchor_id, index)
    node_name_by_id = {node.node_id: node.name for node in mapping.nodes}

    scored: list[tuple[float, int, int, int, int, RankedGap]] = []
    for discovery_index, gap in enumerate(candidate_list):
        evidence = _gap_evidence(gap)
        convergence, support_entities, support_blocks, relation_importance = _score_gap(
            gap,
            evidence=evidence,
            relations=relations,
            expansion=expansion,
            mapping=mapping,
            node_name_by_id=node_name_by_id,
        )
        score = round(
            SCORE_WEIGHT_CONVERGENCE * convergence
            + SCORE_WEIGHT_RELATION_IMPORTANCE * relation_importance
            + SCORE_WEIGHT_CONFIDENCE * gap.confidence,
            6,
        )
        start = anchor_start.get(gap.anchor_id)
        block_index = anchor_index.get(gap.anchor_id)
        scored.append(
            (
                -score,
                0 if start is not None else 1,
                start if start is not None else 0,
                block_index if block_index is not None else 10**9,
                discovery_index,
                RankedGap(
                    rank=0,
                    gap=gap,
                    score=score,
                    convergence=convergence,
                    support_entities=support_entities,
                    support_blocks=support_blocks,
                    relation_importance=relation_importance,
                    anchor_start=start,
                    anchor_index=block_index,
                    selected=False,
                ),
            )
        )

    scored.sort(key=lambda item: item[:5])
    selected_positions = _select_spread_positions(
        [item[5].gap.anchor_id for item in scored], max_gaps
    )
    ranked: list[RankedGap] = []
    for position, item in enumerate(scored):
        ranked_gap = item[5]
        ranked.append(
            RankedGap(
                rank=position + 1,
                gap=ranked_gap.gap,
                score=ranked_gap.score,
                convergence=ranked_gap.convergence,
                support_entities=ranked_gap.support_entities,
                support_blocks=ranked_gap.support_blocks,
                relation_importance=ranked_gap.relation_importance,
                anchor_start=ranked_gap.anchor_start,
                anchor_index=ranked_gap.anchor_index,
                selected=position in selected_positions,
            )
        )
    return GapRankingResult(
        ranked_gaps=tuple(ranked),
        max_gaps=max_gaps,
        total_candidates=len(candidate_list),
    )


__all__ = [
    "DEFAULT_RELATION_IMPORTANCE",
    "RELATION_TYPE_IMPORTANCE",
    "SCORE_WEIGHT_CONFIDENCE",
    "SCORE_WEIGHT_CONVERGENCE",
    "SCORE_WEIGHT_RELATION_IMPORTANCE",
    "GapRankingResult",
    "RankedGap",
    "rank_gaps",
    "relation_type_importance",
]
