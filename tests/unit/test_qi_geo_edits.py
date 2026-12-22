"""Tests for QI-GEO stages 07-08, guardrails, diagnostics writer, and pipeline (issue #10).

Every test uses a scripted local LLM client and synthetic text only; sockets
are blocked and no real article or evaluation query data is used.
"""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmarks.datasets.geobench import BenchItem, Source
from qigeo.llm import LLMResponse, Usage
from qigeo.optimizers import (
    Document,
    OptimizationContext,
    QiGeoConfig,
    QiGeoOptimizer,
    get_optimizer,
    make_document,
)
from qigeo.optimizers.qi_geo import (
    Block,
    BlockKind,
    Entity,
    ExpansionTerm,
    GraphExpansionResult,
    InformationGap,
    KgRelationMapping,
    KnowledgeGraphMappingResult,
    RankedGap,
    Relation,
    RelationExtractionResult,
    append_addition,
    diagnostics_path,
    edit_max_tokens,
    extract_blocks,
    perform_anchored_edits,
    rank_gaps,
    sanitize_source_id,
)
from qigeo.optimizers.qi_geo.guardrails import (
    matched_protected_keywords,
    protected_section_keywords,
    verify_locality,
)

SECRET_QUERY = "secret evaluation query qigeo-7e2b"

DEFAULT_TEXTS = (
    "# Synthetic Guide",
    "Alpha keeps the synthetic sample dry on the shelf.",
    "Beta notes the sample stays cool.",
)
VALID_REPLACEMENT = "Alpha stores the synthetic sample in a dry box on the shelf."

DOC_TEXT = (
    "# Synthetic Topic\n\n"
    "Alice placed the synthetic sample on the shelf. It is kept dry.\n\n"
    "Bob noted the shelf is cool."
)
DOC_ADDITION = "It is kept dry in clean storage conditions."
DOC_GROUNDING = ("storage conditions", "synthetic sample")


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _ScriptedLLMClient:
    """Local LLM stub returning scripted texts or raising scripted exceptions."""

    provider = "recording-stub"

    def __init__(self, responses: list[str | Exception | None], usage: Usage | None = None) -> None:
        self._responses = list(responses)
        self._usage = usage or Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
        self.calls: list[dict[str, Any]] = []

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
        self.calls.append(
            {
                "prompt": prompt,
                "system": system,
                "model": model,
                "temperature": temperature,
                "n": n,
                "max_tokens": max_tokens,
            }
        )
        index = len(self.calls) - 1
        if index >= len(self._responses):
            raise AssertionError(f"unexpected LLM call #{index + 1}")
        scripted = self._responses[index]
        if isinstance(scripted, Exception):
            raise scripted
        texts = () if scripted is None else (scripted,)
        return LLMResponse(
            texts=texts,
            usage=self._usage,
            model=model,
            provider=self.provider,
        )


def _context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.2, seed=7)


def _manual_blocks(texts: tuple[str, ...]) -> tuple[Block, ...]:
    blocks: list[Block] = []
    cursor = 0
    for index, text in enumerate(texts):
        kind = BlockKind.HEADING if text.lstrip().startswith("#") else BlockKind.PARAGRAPH
        blocks.append(
            Block(
                anchor_id=f"b{index + 1:04d}",
                start=cursor,
                end=cursor + len(text),
                kind=kind,
                text=text,
            )
        )
        cursor += len(text)
    return tuple(blocks)


def _relations_result(
    entities: tuple[Entity, ...] = (), relations: tuple[Relation, ...] = ()
) -> RelationExtractionResult:
    return RelationExtractionResult(
        chunks=(),
        chunk_records=(),
        entities=entities,
        relations=relations,
    )


def _mapping_result(
    relations: tuple[KgRelationMapping, ...] = (),
) -> KnowledgeGraphMappingResult:
    return KnowledgeGraphMappingResult(
        nodes=(),
        relations=relations,
        vocabulary_path=None,
        vocabulary_used=False,
        call_records=(),
    )


def _expansion_result(terms: tuple[ExpansionTerm, ...] = ()) -> GraphExpansionResult:
    return GraphExpansionResult(
        terms=terms,
        coverage_map=(),
        filtered_relations=(),
        discarded_concepts=(),
        call_records=(),
    )


def _gap(concept: str, anchor_id: str, confidence: float = 0.5) -> InformationGap:
    return InformationGap(
        concept=concept,
        explanation=f"synthetic explanation for {concept}",
        rationale=f"synthetic rationale for {concept}",
        confidence=confidence,
        anchor_id=anchor_id,
    )


def _ranked_gap(
    anchor_id: str = "b0002", *, rank: int = 1, concept: str = "storage details"
) -> RankedGap:
    gap = InformationGap(
        concept=concept,
        explanation="synthetic gap explanation",
        rationale="synthetic gap rationale",
        confidence=0.7,
        anchor_id=anchor_id,
    )
    return RankedGap(
        rank=rank,
        gap=gap,
        score=1.0,
        convergence=1,
        support_entities=(),
        support_blocks=(anchor_id,),
        relation_importance=0.0,
        anchor_start=None,
        anchor_index=None,
        selected=True,
    )


def _edit_response(anchor_id: str, replacement: str) -> str:
    """Return a legacy replacement response (backward-compatibility shape)."""
    return json.dumps({"anchor_id": anchor_id, "replacement_text": replacement})


def _addition_response(
    anchor_id: str, addition: str, grounding: tuple[str, ...] = ("synthetic fact",)
) -> str:
    return json.dumps({"anchor_id": anchor_id, "addition": addition, "grounding": list(grounding)})


def _claim_response(
    *, preserved: bool = True, differences: list[str] | None = None, rationale: str = "synthetic"
) -> str:
    return json.dumps(
        {
            "claims_preserved": preserved,
            "differences": differences or [],
            "rationale": rationale,
        }
    )


def _pipeline_responses(addition: str = DOC_ADDITION, *, claim_preserved: bool = True) -> list[str]:
    coref = json.dumps(
        {
            "blocks": [],
            "mentions": [{"mention": "It", "entity": "the synthetic sample"}],
        }
    )
    relations = json.dumps(
        {
            "entities": [
                ["Alice", "person", "b0002"],
                ["synthetic sample", "", "b0002"],
            ],
            "relations": [["E1", "placed", "E2", "b0002"]],
        }
    )
    mapping = json.dumps(
        {
            "nodes": [
                {"name": "Alice", "kg_id": "kg:person:alice", "kg_type": "person"},
                {
                    "name": "synthetic sample",
                    "kg_id": "kg:concept:sample",
                    "kg_type": "concept",
                },
            ],
            "relations": [
                {
                    "subject": "Alice",
                    "predicate": "placed",
                    "object": "synthetic sample",
                    "kg_predicate": "kg:relation:place",
                    "relation_type": "causal",
                }
            ],
        }
    )
    expansion = json.dumps(
        {
            "terms": [
                {
                    "concept": "storage conditions",
                    "source_node": "kg:concept:sample",
                    "relation_type": "explanatory",
                    "rationale": "synthetic expansion rationale",
                    "anchor_id": "b0002",
                }
            ]
        }
    )
    intents = json.dumps(
        {
            "intents": [
                [
                    "How storage conditions keep the sample dry",
                    "storage conditions sample dry",
                    "b0002",
                    0.8,
                    "The paragraph mentions the sample is kept dry.",
                ]
            ]
        }
    )
    gaps = json.dumps(
        {
            "gaps": [
                {
                    "concept": "storage conditions",
                    "explanation": "Alice explains storage conditions",
                    "rationale": "synthetic rationale for storage conditions",
                    "confidence": 0.8,
                    "anchor_id": "b0002",
                }
            ]
        }
    )
    edit = _addition_response("b0002", addition, DOC_GROUNDING)
    claim = _claim_response(
        preserved=claim_preserved,
        differences=[] if claim_preserved else ["synthetic difference"],
    )
    return [coref, relations, mapping, expansion, intents, gaps, edit, claim]


# ---------------------------------------------------------------------------
# Stage 07 Gap Ranking
# ---------------------------------------------------------------------------


def test_stage07_scores_with_convergence_and_relation_importance_and_caps_top_k() -> None:
    """07: 収束度・関係重要度・確信度のスコア、スコアと順位の診断、上位 K を確認する。"""
    blocks = _manual_blocks(("# T", "Alpha", "Beta", "Gamma"))
    entities = (
        Entity(name="Alpha", entity_type="person", anchor_id="b0001", chunk_index=0),
        Entity(name="Beta", entity_type=None, anchor_id="b0002", chunk_index=0),
        Entity(name="Gamma", entity_type=None, anchor_id="b0003", chunk_index=0),
    )
    gap_storage = InformationGap(
        concept="storage",
        explanation="Alpha explains storage",
        rationale="Beta and Gamma support storage",
        confidence=0.2,
        anchor_id="b0001",
    )
    gap_cooling = InformationGap(
        concept="cooling",
        explanation="single note only",
        rationale="no entity names here",
        confidence=1.0,
        anchor_id="b0002",
    )
    expansion = _expansion_result(
        (
            ExpansionTerm(
                concept="storage",
                source_node=None,
                relation_type="definitional",
                rationale="synthetic one-hop rationale",
                anchor_id="b0004",
            ),
        )
    )

    ranking = rank_gaps(
        (gap_storage, gap_cooling),
        relations=_relations_result(entities=entities),
        expansion=expansion,
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=1,
    )

    assert ranking.total_candidates == 2
    assert len(ranking.ranked_gaps) == 2
    assert len(ranking.selected_gaps) == 1
    top = ranking.ranked_gaps[0]
    assert top.rank == 1
    assert top.selected is True
    assert top.gap == gap_storage
    assert top.convergence == 7  # 3 entities + 4 distinct support blocks
    assert top.support_entities == ("Alpha", "Beta", "Gamma")
    assert top.support_blocks == ("b0001", "b0004", "b0002", "b0003")
    assert top.relation_importance == 1.0
    assert top.score == 15.1  # 2.0 * 7 + 1.0 * 1.0 + 0.5 * 0.2
    second = ranking.ranked_gaps[1]
    assert second.rank == 2
    assert second.selected is False
    assert second.convergence == 1  # only its own anchor block
    assert second.score == 2.5  # 2.0 * 1 + 0.0 + 0.5 * 1.0
    payload = ranking.to_dict()
    assert payload["selected_anchor_ids"] == ["b0001"]
    assert payload["ranked_gaps"][0]["score"] == 15.1
    assert payload["ranked_gaps"][0]["rank"] == 1
    assert payload["ranked_gaps"][1]["selected"] is False


def test_stage07_convergence_outranks_higher_confidence() -> None:
    """07: 収束度の効き方として、低確信度でも複数エンティティ／ブロック支持が上位になる。"""
    blocks = _manual_blocks(("# T", "Alpha", "Beta"))
    entities = (
        Entity(name="Alpha", entity_type=None, anchor_id="b0001", chunk_index=0),
        Entity(name="Beta", entity_type=None, anchor_id="b0002", chunk_index=0),
    )
    converged = InformationGap(
        concept="shared topic",
        explanation="Alpha and Beta both cover the shared topic",
        rationale="two entities support it",
        confidence=0.1,
        anchor_id="b0001",
    )
    single = InformationGap(
        concept="isolated topic",
        explanation="one mention only",
        rationale="single anchor",
        confidence=1.0,
        anchor_id="b0002",
    )

    ranking = rank_gaps(
        (single, converged),  # discovery order puts the single gap first
        relations=_relations_result(entities=entities),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=2,
    )

    assert [item.gap.concept for item in ranking.ranked_gaps] == [
        "shared topic",
        "isolated topic",
    ]
    assert ranking.ranked_gaps[0].convergence > ranking.ranked_gaps[1].convergence
    assert ranking.ranked_gaps[0].score > ranking.ranked_gaps[1].score


def test_stage07_relation_importance_breaks_equal_convergence() -> None:
    """07: 収束度と確信度が同じなら、関係重要度の高いギャップが上位になる。"""
    blocks = _manual_blocks(("# T", "Alpha", "Beta"))
    entities = (
        Entity(name="Alpha", entity_type=None, anchor_id="b0001", chunk_index=0),
        Entity(name="Beta", entity_type=None, anchor_id="b0002", chunk_index=0),
    )
    defined = InformationGap(
        concept="alpha",
        explanation="Alpha note",
        rationale="Alpha rationale",
        confidence=0.5,
        anchor_id="b0001",
    )
    navigational = InformationGap(
        concept="beta",
        explanation="Beta note",
        rationale="Beta rationale",
        confidence=0.5,
        anchor_id="b0002",
    )
    mapping = _mapping_result(
        (
            KgRelationMapping(
                subject="Alpha",
                predicate="defines",
                object="thing",
                kg_predicate=None,
                relation_type="definitional",
                anchor_id="b0001",
                chunk_index=0,
                mapped=False,
            ),
            KgRelationMapping(
                subject="Beta",
                predicate="links",
                object="page",
                kg_predicate=None,
                relation_type="navigation",
                anchor_id="b0002",
                chunk_index=0,
                mapped=False,
            ),
        )
    )

    ranking = rank_gaps(
        (navigational, defined),
        relations=_relations_result(entities=entities),
        expansion=_expansion_result(),
        mapping=mapping,
        blocks=blocks,
        max_gaps=2,
    )

    first, second = ranking.ranked_gaps
    assert first.gap == defined
    assert second.gap == navigational
    assert first.convergence == second.convergence
    assert first.relation_importance == 1.0
    assert second.relation_importance == 0.0
    assert first.score > second.score


def test_stage07_ties_sort_stably_by_anchor_position() -> None:
    """07: 同点はアンカー位置で安定ソートされる。"""
    blocks = _manual_blocks(("# T", "P1", "P2"))
    later = InformationGap(
        concept="same",
        explanation="same explanation",
        rationale="same rationale",
        confidence=0.5,
        anchor_id="b0002",
    )
    earlier = InformationGap(
        concept="same",
        explanation="same explanation",
        rationale="same rationale",
        confidence=0.5,
        anchor_id="b0001",
    )

    ranking = rank_gaps(
        (later, earlier),
        relations=_relations_result(),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=2,
    )

    assert [item.gap.anchor_id for item in ranking.ranked_gaps] == ["b0001", "b0002"]
    assert [item.rank for item in ranking.ranked_gaps] == [1, 2]
    assert ranking.ranked_gaps[0].score == ranking.ranked_gaps[1].score


def test_stage07_top_k_marks_selected_and_handles_no_candidates() -> None:
    """07: max_gaps 上位 K を selected にし、候補 0 件なら空結果を返す。"""
    blocks = _manual_blocks(("# T", "P1", "P2", "P3", "P4"))
    gaps = tuple(_gap("same", f"b{index:04d}") for index in (4, 3, 2, 1))

    ranking = rank_gaps(
        gaps,
        relations=_relations_result(),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=2,
    )

    assert ranking.max_gaps == 2
    assert ranking.total_candidates == 4
    assert len(ranking.ranked_gaps) == 4
    assert [item.gap.anchor_id for item in ranking.selected_gaps] == ["b0001", "b0002"]
    assert [item.selected for item in ranking.ranked_gaps] == [True, True, False, False]

    empty = rank_gaps(
        (),
        relations=_relations_result(),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=3,
    )
    assert empty.ranked_gaps == ()
    assert empty.selected_gaps == ()
    assert empty.total_candidates == 0
    assert empty.max_gaps == 3


def test_stage07_selection_spreads_across_anchors() -> None:
    """07 選択（#38）: 同じブロックに複数集まらず、別アンカーの候補が選択される。"""
    blocks = _manual_blocks(("# T", "P1", "P2"))
    gaps = (
        _gap("first", "b0002", 0.9),
        _gap("second", "b0002", 0.8),
        _gap("third", "b0003", 0.7),
    )

    ranking = rank_gaps(
        gaps,
        relations=_relations_result(),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=2,
    )

    assert [item.gap.concept for item in ranking.ranked_gaps] == ["first", "second", "third"]
    assert [item.selected for item in ranking.ranked_gaps] == [True, False, True]
    assert [item.gap.concept for item in ranking.selected_gaps] == ["first", "third"]
    assert [item.gap.anchor_id for item in ranking.selected_gaps] == ["b0002", "b0003"]


def test_stage07_selection_fills_remaining_slots_when_anchors_are_fewer_than_max_gaps() -> None:
    """07 選択（#38）: 別アンカーの候補が足りなければ同アンカーの候補で枠を埋める。"""
    blocks = _manual_blocks(("# T", "P1"))
    gaps = (
        _gap("first", "b0002", 0.9),
        _gap("second", "b0002", 0.8),
    )

    ranking = rank_gaps(
        gaps,
        relations=_relations_result(),
        expansion=_expansion_result(),
        mapping=_mapping_result(),
        blocks=blocks,
        max_gaps=2,
    )

    assert [item.gap.concept for item in ranking.selected_gaps] == ["first", "second"]


# ---------------------------------------------------------------------------
# Stage 08 Anchored Local Edit
# ---------------------------------------------------------------------------


def test_stage08_applies_local_edit_and_keeps_other_blocks_byte_identical() -> None:
    """08 正常系: 対象アンカーのみ置換し、他ブロックはバイト一致で編集後の文書を得る。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient([_edit_response("b0002", VALID_REPLACEMENT), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert "Append one short localized addition" in llm.calls[0]["prompt"]
    assert DEFAULT_TEXTS[1] in llm.calls[0]["prompt"]
    assert "storage details" in llm.calls[0]["prompt"]
    assert "Additions allowed" in llm.calls[1]["prompt"]
    assert "claims_preserved" in llm.calls[1]["prompt"]
    assert DEFAULT_TEXTS[1] in llm.calls[1]["prompt"]
    assert VALID_REPLACEMENT in llm.calls[1]["prompt"]
    assert llm.calls[0]["max_tokens"] == QiGeoConfig().max_tokens_per_call
    assert result.has_edits is True
    assert result.edited_anchor_ids == ("b0002",)
    assert result.review_required_anchor_ids == ()
    assert result.edited_text == DEFAULT_TEXTS[0] + VALID_REPLACEMENT + DEFAULT_TEXTS[2]
    assert result.edited_text.startswith(DEFAULT_TEXTS[0])
    assert result.edited_text.endswith(DEFAULT_TEXTS[2])
    attempt = result.attempts[0]
    assert attempt.status == "applied"
    assert attempt.reason is None
    assert attempt.applied is True
    assert attempt.mode == "replacement"
    assert attempt.addition is None
    assert attempt.original_text == DEFAULT_TEXTS[1]
    assert attempt.proposed_text == VALID_REPLACEMENT
    assert attempt.applied_text == VALID_REPLACEMENT
    assert attempt.diff is not None
    assert [check.name for check in attempt.checks] == [
        "length",
        "change",
        "locality",
        "preserve_citations",
        "preserve_numbers",
        "protected_section",
        "claim_check",
    ]
    assert all(check.passed for check in attempt.checks)
    # Original block objects were not mutated.
    assert tuple(block.text for block in blocks) == DEFAULT_TEXTS


@pytest.mark.parametrize(
    "raw, expected_reason",
    [
        ("", "empty_response"),
        (None, "empty_response"),
        ("not json", "invalid_json"),
        (json.dumps({"anchor_id": "b0002", "replacement_text": ""}), "empty_replacement"),
        (json.dumps({"anchor_id": "b0002", "replacement_text": "Short."}), "replacement_too_short"),
        (json.dumps({"anchor_id": "b0002"}), "empty_payload"),
        (
            json.dumps(
                {
                    "blocks": [
                        {"anchor_id": "b0002", "replacement_text": VALID_REPLACEMENT},
                        {"anchor_id": "b0003", "replacement_text": "Beta notes it stays cool."},
                    ]
                }
            ),
            "out_of_scope_blocks",
        ),
        (
            json.dumps(
                {
                    "blocks": [
                        {"anchor_id": "b0002", "replacement_text": VALID_REPLACEMENT},
                        {"anchor_id": "b0002", "replacement_text": VALID_REPLACEMENT},
                    ]
                }
            ),
            "multiple_blocks",
        ),
        (
            json.dumps({"anchor_id": "b0003", "replacement_text": VALID_REPLACEMENT}),
            "anchor_mismatch",
        ),
    ],
)
def test_stage08_discards_bad_outputs_and_keeps_original(
    raw: str | None, expected_reason: str
) -> None:
    """08 異常出力: 空・短すぎ・複数ブロック変更・対象外アンカーは破棄し原文を残す。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient([raw])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.has_edits is False
    assert result.edited_text is None
    assert result.edited_anchor_ids == ()
    assert result.attempts[0].status == "discarded"
    assert result.attempts[0].reason == expected_reason
    assert result.attempts[0].applied is False
    assert tuple(block.text for block in blocks) == DEFAULT_TEXTS


def test_edit_max_tokens_scales_with_block_length_and_floor_at_base_cap() -> None:
    """08 の出力上限はブロック長に応じて伸び、基準上限を下回らない。"""
    config = QiGeoConfig(max_tokens_per_call=1024)

    assert edit_max_tokens(0, config) == 1024
    assert edit_max_tokens(48, config) == 1024
    assert edit_max_tokens(768, config) == 1024
    assert edit_max_tokens(1000, config) == 1256
    assert edit_max_tokens(5000, config) == 5256


def test_stage08_uses_scaled_max_tokens_for_long_anchor_block() -> None:
    """長いアンカーブロックへの編集呼び出しはブロック長に応じた max_tokens を渡す。"""
    long_text = "Alpha keeps the synthetic sample dry on the shelf. " * 20
    blocks = _manual_blocks((long_text,))
    replacement = long_text + " It stays cool."
    llm = _ScriptedLLMClient([_edit_response("b0001", replacement), _claim_response()])
    config = QiGeoConfig(max_tokens_per_call=1024)

    result = perform_anchored_edits(
        (_ranked_gap(anchor_id="b0001"),),
        blocks,
        llm=llm,
        config=config,
        context=_context(),
    )

    expected = max(1024, len(long_text) + 256)
    assert llm.calls[0]["max_tokens"] == expected
    assert llm.calls[1]["max_tokens"] == 1024
    assert result.has_edits is True


def test_stage08_zero_valid_edits_returns_empty_result() -> None:
    """08: 有効編集が 0 なら edited_text は None で元文書が維持される。"""
    result = perform_anchored_edits(
        (),
        _manual_blocks(DEFAULT_TEXTS),
        llm=_ScriptedLLMClient([]),
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.has_edits is False
    assert result.edited_text is None
    assert result.attempts == ()


def test_stage08_skips_later_gap_on_already_edited_anchor() -> None:
    """08: 同じアンカーに 2 つ目のギャップが来たら追加呼び出しせずスキップする。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient([_edit_response("b0002", VALID_REPLACEMENT), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(rank=1), _ranked_gap(rank=2)),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.attempts[0].status == "applied"
    assert result.attempts[1].status == "discarded"
    assert result.attempts[1].reason == "anchor_already_edited"
    assert result.edited_text == DEFAULT_TEXTS[0] + VALID_REPLACEMENT + DEFAULT_TEXTS[2]


def test_stage08_appends_addition_and_keeps_other_blocks_byte_identical() -> None:
    """08 追記正常系: アンカー原文を保持して追記し、他ブロックはバイト一致のまま。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    addition = "It is kept in clean storage conditions."
    llm = _ScriptedLLMClient(
        [
            _addition_response("b0002", addition, ("synthetic sample", "storage conditions")),
            _claim_response(),
        ]
    )

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    prompt = llm.calls[0]["prompt"]
    assert "Append one short localized addition" in prompt
    assert "grounding" in prompt
    assert "one short string each" in prompt
    assert "Additions allowed" in llm.calls[1]["prompt"]
    expected_block = DEFAULT_TEXTS[1] + " " + addition
    assert result.has_edits is True
    assert result.edited_anchor_ids == ("b0002",)
    assert result.edited_text == DEFAULT_TEXTS[0] + expected_block + DEFAULT_TEXTS[2]
    assert result.edited_text.startswith(DEFAULT_TEXTS[0])
    assert result.edited_text.endswith(DEFAULT_TEXTS[2])
    assert tuple(block.text for block in blocks) == DEFAULT_TEXTS
    attempt = result.attempts[0]
    assert attempt.status == "applied"
    assert attempt.mode == "addition"
    assert attempt.addition == addition
    assert attempt.grounding == ("synthetic sample", "storage conditions")
    assert attempt.original_text == DEFAULT_TEXTS[1]
    assert attempt.proposed_text == expected_block
    assert attempt.applied_text == expected_block
    assert attempt.proposed_text.startswith(DEFAULT_TEXTS[1])
    assert [check.name for check in attempt.checks] == [
        "grounding",
        "change",
        "locality",
        "preserve_citations",
        "preserve_numbers",
        "protected_section",
        "claim_check",
    ]
    assert all(check.passed for check in attempt.checks)
    payload = attempt.to_dict()
    assert payload["mode"] == "addition"
    assert payload["addition"] == addition
    assert payload["grounding"] == ["synthetic sample", "storage conditions"]


def test_append_addition_separator_rules_preserve_original_prefix() -> None:
    """追記の連結: 原文を先頭に保持し、ASCII 同士のみ空白で区切る。

    ブロック末尾の空行は次のブロックとの区切りなので、追記はその空行の前に置く。
    """
    assert append_addition("Alpha.", "Beta.") == "Alpha. Beta."
    assert append_addition("これは文です。", "追記します。") == "これは文です。追記します。"
    assert append_addition("Alpha.\n\n", "Beta.") == "Alpha.\n\nBeta.\n\n"
    assert append_addition("Alpha.\n\n", "Beta.") + "## Next" == "Alpha.\n\nBeta.\n\n## Next"
    assert append_addition("Alpha.", "   ") == "Alpha."


@pytest.mark.parametrize(
    "payload, expected_reason",
    [
        (
            json.dumps({"anchor_id": "b0002", "addition": "It stays dry.", "grounding": []}),
            "missing_grounding",
        ),
        (
            json.dumps({"anchor_id": "b0002", "addition": "It stays dry."}),
            "missing_grounding",
        ),
        (
            json.dumps({"anchor_id": "b0002", "addition": "   ", "grounding": ["x"]}),
            "no_change",
        ),
        (
            json.dumps({"anchor_id": "b0002", "addition": "It stays dry.", "grounding": "x"}),
            None,
        ),
        (
            json.dumps({"anchor_id": "b0002", "addition": 3, "grounding": ["x"]}),
            "invalid_payload",
        ),
        (
            json.dumps({"anchor_id": "b0002", "addition": "It stays dry.", "grounding": [1]}),
            "invalid_payload",
        ),
    ],
)
def test_stage08_addition_requires_grounding_and_nonempty_text(
    payload: str, expected_reason: str | None
) -> None:
    """08 追記: 根拠なしは missing_grounding、空追記は no_change で破棄する。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    responses = [payload]
    if expected_reason is None:
        responses.append(_claim_response())
    llm = _ScriptedLLMClient(responses)

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    if expected_reason is None:
        assert len(llm.calls) == 2
        assert result.has_edits is True
        assert (
            result.edited_text
            == DEFAULT_TEXTS[0] + DEFAULT_TEXTS[1] + " It stays dry." + DEFAULT_TEXTS[2]
        )
    else:
        assert len(llm.calls) == 1
        assert result.has_edits is False
        assert result.edited_text is None
        attempt = result.attempts[0]
        assert attempt.status == "discarded"
        assert attempt.reason == expected_reason
        if expected_reason == "invalid_payload":
            assert attempt.checks[-1].name == "replacement_scope"
            assert attempt.checks[-1].status == "failed"
        else:
            assert attempt.checks[-1].status == "not_run"
        assert blocks[1].text == DEFAULT_TEXTS[1]


def test_stage08_addition_enforces_number_and_citation_guardrails() -> None:
    """08 追記ガードレール: 追記に新しい数値・引用・URL を入れたら破棄する。"""
    cases = [
        ("It is kept at 45 degrees.", "number_added"),
        ("It is kept dry [2].", "citation_added"),
        ("It is kept dry; see https://example.invalid/ref.", "citation_added"),
    ]
    for addition, expected_reason in cases:
        blocks = _manual_blocks(DEFAULT_TEXTS)
        llm = _ScriptedLLMClient([_addition_response("b0002", addition)])

        result = perform_anchored_edits(
            (_ranked_gap(),),
            blocks,
            llm=llm,
            config=QiGeoConfig(),
            context=_context(),
        )

        assert len(llm.calls) == 1
        assert result.has_edits is False
        assert result.attempts[0].status == "discarded"
        assert result.attempts[0].reason == expected_reason
        assert blocks[1].text == DEFAULT_TEXTS[1]


def test_stage08_addition_claim_check_allows_addition_and_rejects_contradiction() -> None:
    """08 主張保持: 単純な追記は許容し、矛盾する追記は claim_changed で拒否する。"""
    addition = "It is kept in clean storage conditions."
    allowed_blocks = _manual_blocks(DEFAULT_TEXTS)
    allowed_llm = _ScriptedLLMClient(
        [_addition_response("b0002", addition), _claim_response(preserved=True)]
    )
    allowed = perform_anchored_edits(
        (_ranked_gap(),),
        allowed_blocks,
        llm=allowed_llm,
        config=QiGeoConfig(),
        context=_context(),
    )
    assert len(allowed_llm.calls) == 2
    claim_prompt = allowed_llm.calls[1]["prompt"]
    assert "keeps the original claims unchanged" in claim_prompt
    assert "Additions allowed" in claim_prompt
    assert "Contradiction" in claim_prompt
    assert allowed.has_edits is True
    assert allowed.attempts[0].reason is None

    contradictory = "The synthetic sample is not kept dry on the shelf."
    rejected_blocks = _manual_blocks(DEFAULT_TEXTS)
    rejected_llm = _ScriptedLLMClient(
        [
            _addition_response("b0002", contradictory),
            _claim_response(
                preserved=False,
                differences=["negation flip"],
                rationale="contradicts the original claim",
            ),
        ]
    )
    rejected = perform_anchored_edits(
        (_ranked_gap(),),
        rejected_blocks,
        llm=rejected_llm,
        config=QiGeoConfig(),
        context=_context(),
    )
    assert len(rejected_llm.calls) == 2
    assert rejected.has_edits is False
    assert rejected.edited_text is None
    attempt = rejected.attempts[0]
    assert attempt.status == "discarded"
    assert attempt.reason == "claim_changed"
    assert attempt.checks[-1].name == "claim_check"
    assert attempt.checks[-1].status == "failed"
    assert "contradicts" in (attempt.checks[-1].detail or "")
    assert rejected_blocks[1].text == DEFAULT_TEXTS[1]


def test_guardrail_protected_section_addition_marks_review_and_discards() -> None:
    """08 保護セクション: 追記型でも保護キーワード該当は自動採用しない。

    #38: 保護セクションの試行でも主張保持チェックを実行し、結果を診断に残す。
    """
    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "Gamma explains the 規制 status of the sample.",
            "Beta notes the sample stays cool.",
        )
    )
    addition = "That status is explained in detail."
    llm = _ScriptedLLMClient([_addition_response("b0002", addition), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert "keeps the original claims unchanged" in llm.calls[1]["prompt"]
    assert result.has_edits is False
    assert result.edited_text is None
    assert result.review_required_anchor_ids == ("b0002",)
    attempt = result.attempts[0]
    assert attempt.status == "discarded"
    assert attempt.reason == "protected_section"
    assert attempt.review_required is True
    assert attempt.mode == "addition"
    assert attempt.addition == addition
    assert attempt.proposed_text == blocks[1].text + " " + addition
    assert [check.name for check in attempt.checks][-2:] == ["protected_section", "claim_check"]
    assert attempt.checks[-1].status == "passed"
    assert attempt.checks[-2].status == "failed"
    assert blocks[1].text == "Gamma explains the 規制 status of the sample."


def test_guardrail_protected_section_still_records_claim_check_verdict() -> None:
    """08 保護セクション（#38）: 主張保持が失敗・エラーでも保護破棄は維持される。"""
    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "Gamma explains the 規制 status of the sample.",
            "Beta notes the sample stays cool.",
        )
    )
    addition = "The status is limited at present."
    rejected_llm = _ScriptedLLMClient(
        [
            _addition_response("b0002", addition),
            _claim_response(
                preserved=False,
                differences=["added assessment"],
                rationale="asserts something the block does not state",
            ),
        ]
    )
    rejected = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=rejected_llm,
        config=QiGeoConfig(),
        context=_context(),
    )
    assert len(rejected_llm.calls) == 2
    assert rejected.has_edits is False
    attempt = rejected.attempts[0]
    assert attempt.reason == "protected_section"
    assert attempt.review_required is True
    status_by_name = {check.name: check.status for check in attempt.checks}
    assert status_by_name["claim_check"] == "failed"
    assert "asserts something the block does not state" in (attempt.checks[-1].detail or "")

    error_llm = _ScriptedLLMClient([_addition_response("b0002", addition), "not json"])
    errored = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=error_llm,
        config=QiGeoConfig(),
        context=_context(),
    )
    assert len(error_llm.calls) == 2
    assert errored.has_edits is False
    error_attempt = errored.attempts[0]
    assert error_attempt.reason == "protected_section"
    assert error_attempt.review_required is True
    status_by_name = {check.name: check.status for check in error_attempt.checks}
    assert status_by_name["claim_check"] == "error"


def test_guardrail_protected_section_matches_proposed_text_and_gap_evidence() -> None:
    """08 保護セクション（#38）: ブロックが中立でも追記・ギャップが保護話題なら人手レビュー。"""
    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "Beta notes the sample stays cool.",
            "Gamma lists storage notes.",
        )
    )
    addition = "Safety limits stay unchanged."
    llm = _ScriptedLLMClient([_addition_response("b0002", addition), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(concept="安全基準の具体内容"),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.has_edits is False
    assert result.review_required_anchor_ids == ("b0002",)
    attempt = result.attempts[0]
    assert attempt.reason == "protected_section"
    assert attempt.review_required is True
    assert "安全" in (attempt.detail or "")
    assert blocks[1].text == "Beta notes the sample stays cool."


def test_stage08_applies_edits_to_multiple_distinct_anchors() -> None:
    """08: 異なるアンカーへの複数編集が両方とも最終文書に反映される。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    second_replacement = "Beta confirms the sample stays cool in the storage area."
    llm = _ScriptedLLMClient(
        [
            _edit_response("b0002", VALID_REPLACEMENT),
            _claim_response(),
            _edit_response("b0003", second_replacement),
            _claim_response(),
        ]
    )

    result = perform_anchored_edits(
        (_ranked_gap(anchor_id="b0002", rank=1), _ranked_gap(anchor_id="b0003", rank=2)),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 4
    assert result.edited_anchor_ids == ("b0002", "b0003")
    assert result.edited_text == DEFAULT_TEXTS[0] + VALID_REPLACEMENT + second_replacement


def test_stage08_applies_addition_edits_to_multiple_distinct_anchors() -> None:
    """08 追記: 異なるアンカーへの複数追記が両方とも最終文書に反映される。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    second_addition = "It stays cool there."
    llm = _ScriptedLLMClient(
        [
            _addition_response("b0002", "It is kept dry."),
            _claim_response(),
            _addition_response("b0003", second_addition),
            _claim_response(),
        ]
    )

    result = perform_anchored_edits(
        (_ranked_gap(anchor_id="b0002", rank=1), _ranked_gap(anchor_id="b0003", rank=2)),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 4
    assert result.edited_anchor_ids == ("b0002", "b0003")
    expected_b2 = DEFAULT_TEXTS[1] + " It is kept dry."
    expected_b3 = DEFAULT_TEXTS[2] + " " + second_addition
    assert result.edited_text == DEFAULT_TEXTS[0] + expected_b2 + expected_b3


# ---------------------------------------------------------------------------
# Guardrails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "replacement",
    [
        "Alpha keeps the sample at 30 ml for 45 minutes.",
        "Alpha keeps the sample at 30 ml for ４５ minutes.",
    ],
)
def test_guardrail_preserve_numbers_rejects_added_numeric_tokens(replacement: str) -> None:
    """ガードレール数値: 全角／半角正規化後に新しい数値トークンがあれば破棄する。"""
    blocks = _manual_blocks(
        ("# Synthetic Guide", "Alpha keeps the sample at 30 ml.", "Beta notes it cool.")
    )
    llm = _ScriptedLLMClient([_edit_response("b0002", replacement)])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.edited_text is None
    assert result.attempts[0].status == "discarded"
    assert result.attempts[0].reason == "number_added"
    assert "45" in (result.attempts[0].detail or "")
    assert result.attempts[0].checks[-1].status == "not_run"
    assert blocks[1].text == "Alpha keeps the sample at 30 ml."


def test_guardrail_preserve_numbers_disabled_allows_edit() -> None:
    """ガードレール数値: 無効化した設定では同じ編集が採用される。"""
    replacement = "Alpha keeps the sample at 30 ml for 45 minutes."
    blocks = _manual_blocks(
        ("# Synthetic Guide", "Alpha keeps the sample at 30 ml.", "Beta notes it cool.")
    )
    llm = _ScriptedLLMClient([_edit_response("b0002", replacement)])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(preserve_numbers=False, require_claim_check=False),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.attempts[0].status == "applied"
    status_by_name = {check.name: check.status for check in result.attempts[0].checks}
    assert status_by_name["preserve_numbers"] == "disabled"
    assert status_by_name["claim_check"] == "disabled"
    assert result.edited_text == blocks[0].text + replacement + blocks[2].text


@pytest.mark.parametrize(
    "replacement, expected_detail",
    [
        ("Alpha keeps the sample dry [2].", "citation number"),
        ("Alpha keeps the sample dry; see https://example.invalid/ref.", "URL"),
        ("Alpha keeps the sample dry. 出典: synthetic report", "source marker"),
    ],
)
def test_guardrail_preserve_citations_rejects_added_citations(
    replacement: str, expected_detail: str
) -> None:
    """ガードレール引用: 引用番号・URL・出典ラベルの新規追加は破棄する。"""
    blocks = _manual_blocks(
        ("# Synthetic Guide", "Alpha keeps the sample dry.", "Beta notes it cool.")
    )
    llm = _ScriptedLLMClient([_edit_response("b0002", replacement)])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.edited_text is None
    assert result.attempts[0].status == "discarded"
    assert result.attempts[0].reason == "citation_added"
    assert expected_detail in (result.attempts[0].detail or "")
    assert blocks[1].text == "Alpha keeps the sample dry."


def test_guardrail_preserve_citations_disabled_allows_edit() -> None:
    """ガードレール引用: 無効化した設定では引用追加編集が採用される。"""
    replacement = "Alpha keeps the sample dry; see https://example.invalid/ref."
    blocks = _manual_blocks(
        ("# Synthetic Guide", "Alpha keeps the sample dry.", "Beta notes it cool.")
    )
    llm = _ScriptedLLMClient([_edit_response("b0002", replacement)])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(preserve_citations=False, require_claim_check=False),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.attempts[0].status == "applied"
    status_by_name = {check.name: check.status for check in result.attempts[0].checks}
    assert status_by_name["preserve_citations"] == "disabled"
    assert result.edited_text == blocks[0].text + replacement + blocks[2].text


def test_guardrail_protected_section_body_keyword_marks_review_and_discards() -> None:
    """ガードレール保護セクション: 本文に保護キーワードを含むブロックは自動採用しない。"""
    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "Gamma explains the 規制 status of the sample.",
            "Beta notes the sample stays cool.",
        )
    )
    replacement = "Gamma explains the 規制 status of the sample in detail."
    llm = _ScriptedLLMClient([_edit_response("b0002", replacement), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.has_edits is False
    assert result.edited_text is None
    assert result.review_required_anchor_ids == ("b0002",)
    attempt = result.attempts[0]
    assert attempt.status == "discarded"
    assert attempt.reason == "protected_section"
    assert attempt.review_required is True
    assert attempt.proposed_text == replacement
    assert attempt.applied_text is None
    assert attempt.checks[-1].name == "claim_check"
    assert attempt.checks[-1].status == "passed"
    assert blocks[1].text == "Gamma explains the 規制 status of the sample."


def test_guardrail_protected_section_heading_context_marks_review() -> None:
    """ガードレール保護セクション: 直前の見出しに保護キーワードがある段落も保護する。"""
    blocks = _manual_blocks(("# Synthetic Guide", "## 安全性", "Beta notes the sample stays cool."))
    replacement = "Beta notes the sample stays cool and is stored safely."
    llm = _ScriptedLLMClient([_edit_response("b0003", replacement), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(anchor_id="b0003"),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.has_edits is False
    assert result.review_required_anchor_ids == ("b0003",)
    assert result.attempts[0].reason == "protected_section"
    assert blocks[2].text == "Beta notes the sample stays cool."


def test_guardrail_protected_section_enclosing_heading_stack_marks_review() -> None:
    """ガードレール保護セクション（#38）: 保護見出しの下位見出しの段落も保護する。"""
    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "## 安全性",
            "### ブランド方針",
            "Beta notes the sample stays cool.",
        )
    )
    addition = "It stays cool there."
    llm = _ScriptedLLMClient([_addition_response("b0004", addition), _claim_response()])

    result = perform_anchored_edits(
        (_ranked_gap(anchor_id="b0004"),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.has_edits is False
    assert result.review_required_anchor_ids == ("b0004",)
    assert result.attempts[0].reason == "protected_section"
    assert "安全性" in (result.attempts[0].detail or "")
    assert blocks[3].text == "Beta notes the sample stays cool."


def test_guardrail_protected_keyword_matching_dedupes_and_reads_context() -> None:
    """ガードレール保護セクション（#38）: キーワード重複を整理し、文脈を厳しく拾う。"""
    assert matched_protected_keywords("安全性の確認") == ("安全性",)
    assert matched_protected_keywords("安全基準の具体内容") == ("安全",)
    assert matched_protected_keywords("Gamma keeps the sample dry.") == ()

    blocks = _manual_blocks(
        (
            "# Synthetic Guide",
            "## 安全性",
            "### ブランド方針",
            "Beta notes the sample stays cool.",
            "## 保管方法",
            "Gamma lists storage notes.",
        )
    )
    assert protected_section_keywords(blocks[3], blocks) == ("安全性",)
    assert protected_section_keywords(blocks[5], blocks) == ()
    assert protected_section_keywords(blocks[5], blocks, proposed_text="安全基準を保つ。") == (
        "安全",
    )
    assert protected_section_keywords(blocks[5], blocks, gap_text="安全性評価の範囲") == ("安全性",)


def test_guardrail_claim_change_rejects_edit_and_keeps_original() -> None:
    """ガードレール主張: LLM 判定が主張変更と返したら編集を破棄し元ブロックを残す。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient(
        [
            _edit_response("b0002", VALID_REPLACEMENT),
            _claim_response(
                preserved=False,
                differences=["changed polarity"],
                rationale="synthetic claim changed",
            ),
        ]
    )

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.has_edits is False
    assert result.edited_text is None
    attempt = result.attempts[0]
    assert attempt.status == "discarded"
    assert attempt.reason == "claim_changed"
    assert attempt.proposed_text == VALID_REPLACEMENT
    assert attempt.checks[-1].name == "claim_check"
    assert attempt.checks[-1].status == "failed"
    assert "changed polarity" in (attempt.checks[-1].detail or "")
    assert blocks[1].text == DEFAULT_TEXTS[1]


@pytest.mark.parametrize(
    "claim_response, expected_detail",
    [
        ("", "empty_response"),
        ("not json", "invalid_json"),
        (json.dumps({"claims_preserved": "yes"}), "invalid_payload"),
        (RuntimeError("synthetic claim failure"), "llm_error"),
    ],
)
def test_guardrail_claim_check_failure_or_invalid_keeps_original(
    claim_response: str | Exception, expected_detail: str
) -> None:
    """ガードレール主張: 判定失敗・不正応答は元ブロックを残す。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient([_edit_response("b0002", VALID_REPLACEMENT), claim_response])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert len(llm.calls) == 2
    assert result.has_edits is False
    assert result.edited_text is None
    attempt = result.attempts[0]
    assert attempt.status == "discarded"
    assert attempt.reason == "claim_check_failed"
    assert attempt.checks[-1].name == "claim_check"
    assert attempt.checks[-1].status == "error"
    assert expected_detail in (attempt.checks[-1].detail or "")
    assert blocks[1].text == DEFAULT_TEXTS[1]


def test_guardrail_claim_check_disabled_allows_edit_without_llm_judgment() -> None:
    """ガードレール主張: require_claim_check=False では判定呼び出しなしで編集を採用する。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    llm = _ScriptedLLMClient([_edit_response("b0002", VALID_REPLACEMENT)])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(require_claim_check=False),
        context=_context(),
    )

    assert len(llm.calls) == 1
    assert result.attempts[0].status == "applied"
    status_by_name = {check.name: check.status for check in result.attempts[0].checks}
    assert status_by_name["claim_check"] == "disabled"
    assert result.edited_text == blocks[0].text + VALID_REPLACEMENT + blocks[2].text


def test_guardrail_locality_verify_detects_modified_non_target_block() -> None:
    """ガードレール局所性: 対象外ブロックの変更を verify_locality が検出する。"""
    original = _manual_blocks(DEFAULT_TEXTS)
    changed = list(original)
    changed[2] = replace(changed[2], text="Beta changed the sample.")

    check = verify_locality(original, changed, "b0002")

    assert check.status == "failed"
    assert "b0003" in (check.detail or "")


def test_stage08_multi_block_response_is_discarded_as_locality_violation() -> None:
    """ガードレール局所性: 複数ブロックを変更する応答は対象外変更として破棄する。"""
    blocks = _manual_blocks(DEFAULT_TEXTS)
    payload = json.dumps(
        {
            "blocks": [
                {"anchor_id": "b0002", "replacement_text": VALID_REPLACEMENT},
                {"anchor_id": "b0003", "replacement_text": "Beta changed."},
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = perform_anchored_edits(
        (_ranked_gap(),),
        blocks,
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.edited_text is None
    assert result.attempts[0].reason == "out_of_scope_blocks"
    assert "b0003" in (result.attempts[0].detail or "")
    assert tuple(block.text for block in blocks) == DEFAULT_TEXTS


# ---------------------------------------------------------------------------
# Full pipeline, diagnostics, usage, query non-mixing, exceptions
# ---------------------------------------------------------------------------


def test_optimizer_writes_diagnostics_with_all_keys_and_usage(tmp_path: Path) -> None:
    """パイプライン: 有効編集で新 Document を返し、診断 JSON に主要項目と usage を書く。"""
    usage = Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    llm = _ScriptedLLMClient(_pipeline_responses(), usage=usage)
    optimizer = QiGeoOptimizer(llm=llm, diagnostics_dir=tmp_path)
    document = Document(text=DOC_TEXT, source_id="test:0:source:3")

    result = optimizer.optimize(document, _context())

    assert len(llm.calls) == 8
    assert result is not document
    assert result.source_id == document.source_id
    extraction = extract_blocks(DOC_TEXT)
    expected = "".join(
        append_addition(block.text, DOC_ADDITION) if block.anchor_id == "b0002" else block.text
        for block in extraction.blocks
    )
    assert result.text == expected
    assert result.text != DOC_TEXT

    json_files = sorted(tmp_path.rglob("*.json"))
    assert json_files == [tmp_path / "qi_geo" / "test_0_source_3.json"]
    data = json.loads(json_files[0].read_text(encoding="utf-8"))
    for key in (
        "source_id",
        "text_chars",
        "config",
        "extraction",
        "coreference",
        "relations",
        "mapping",
        "expansion",
        "intents",
        "gaps",
        "ranking",
        "edits",
        "llm_usage",
        "finalization",
    ):
        assert key in data
    assert data["source_id"] == "test:0:source:3"
    assert data["extraction"]["blocks"][0]["anchor_id"] == "b0001"
    assert data["coreference"]["resolved_blocks"]
    assert data["relations"]["relations"][0]["object"] == "synthetic sample"
    assert data["mapping"]["nodes"][0]["kg_id"] == "kg:person:alice"
    assert data["expansion"]["terms"][0]["concept"] == "storage conditions"
    assert data["intents"]["intents"][0]["intent"] == "How storage conditions keep the sample dry"
    assert data["intents"]["intents"][0]["query"] == "storage conditions sample dry"
    assert data["intents"]["call_records"][0]["status"] == "ok"
    assert data["gaps"]["gaps"][0]["anchor_id"] == "b0002"
    ranked = data["ranking"]["ranked_gaps"][0]
    assert ranked["rank"] == 1
    assert ranked["selected"] is True
    assert ranked["score"] > 0
    assert ranked["gap"]["concept"] == "storage conditions"
    attempt = data["edits"]["attempts"][0]
    assert attempt["status"] == "applied"
    assert attempt["anchor_id"] == "b0002"
    assert attempt["mode"] == "addition"
    assert attempt["addition"] == DOC_ADDITION
    assert attempt["grounding"] == list(DOC_GROUNDING)
    assert attempt["original_text"]
    assert attempt["proposed_text"] == append_addition(extraction.blocks[1].text, DOC_ADDITION)
    assert attempt["applied_text"] == attempt["proposed_text"]
    assert attempt["diff"]
    assert attempt["checks"]
    assert {check["name"] for check in attempt["checks"]} >= {
        "locality",
        "preserve_numbers",
        "preserve_citations",
        "protected_section",
        "claim_check",
    }
    assert data["finalization"] == {
        "text_changed": True,
        "edited_anchor_ids": ["b0002"],
        "final_text_chars": len(expected),
    }
    assert data["llm_usage"] == {
        "call_count": 8,
        "prompt_tokens": 80,
        "completion_tokens": 40,
        "total_tokens": 120,
    }
    assert len(list((tmp_path / "qi_geo").iterdir())) == 1


def test_optimizer_with_no_valid_edits_returns_original_and_records_discard(
    tmp_path: Path,
) -> None:
    """パイプライン: 有効編集 0 なら元の Document をそのまま返し、破棄理由を診断に残す。"""
    llm = _ScriptedLLMClient(_pipeline_responses(claim_preserved=False))
    optimizer = QiGeoOptimizer(llm=llm, diagnostics_dir=tmp_path)
    document = Document(text=DOC_TEXT, source_id="test:0:source:3")

    result = optimizer.optimize(document, _context())

    assert result is document
    data = json.loads((tmp_path / "qi_geo" / "test_0_source_3.json").read_text(encoding="utf-8"))
    assert data["edits"]["attempts"][0]["status"] == "discarded"
    assert data["edits"]["attempts"][0]["reason"] == "claim_changed"
    assert data["finalization"]["text_changed"] is False
    assert data["finalization"]["edited_anchor_ids"] == []
    assert data["llm_usage"]["call_count"] == 8


def test_optimizer_without_diagnostics_dir_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """パイプライン: diagnostics_dir=None なら 1 ファイルも書かない。"""
    monkeypatch.chdir(tmp_path)
    llm = _ScriptedLLMClient(_pipeline_responses())
    optimizer = get_optimizer("qi_geo", llm=llm)
    document = Document(text=DOC_TEXT, source_id="test:0:source:3")

    result = optimizer.optimize(document, _context())

    assert result is not document
    assert list(tmp_path.iterdir()) == []


def test_diagnostics_path_sanitizes_dangerous_source_id(tmp_path: Path) -> None:
    """診断パス: source_id のスラッシュや .. が安全なファイル名に変換される。"""
    assert sanitize_source_id("test:0:source:3") == "test_0_source_3"
    assert sanitize_source_id("../../evil/source:id") == "evil_source_id"
    assert sanitize_source_id("") == "source"

    path = diagnostics_path(tmp_path, "../../evil/source:id")

    assert path == tmp_path / "qi_geo" / "evil_source_id.json"
    assert path.resolve().is_relative_to(tmp_path.resolve())


def test_optimizer_propagates_unrecoverable_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    """パイプライン: 復旧不能な内部例外はランナーへ伝播する。"""
    from qigeo.optimizers.qi_geo import optimizer as optimizer_module

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("synthetic ranking failure")

    monkeypatch.setattr(optimizer_module, "rank_gaps", _boom)
    optimizer = get_optimizer("qi_geo", llm=_ScriptedLLMClient([]))

    with pytest.raises(RuntimeError, match="synthetic ranking failure"):
        optimizer.optimize(Document(text="", source_id="test:0:source:0"), _context())


def test_optimizer_propagates_diagnostics_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """パイプライン: 診断書き込み失敗も握りつぶさず伝播する。"""
    from qigeo.optimizers.qi_geo import optimizer as optimizer_module

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise OSError("synthetic diagnostics write failure")

    monkeypatch.setattr(optimizer_module, "write_diagnostics", _boom)
    optimizer = get_optimizer("qi_geo", llm=_ScriptedLLMClient([]), diagnostics_dir=tmp_path)

    with pytest.raises(OSError, match="synthetic diagnostics write failure"):
        optimizer.optimize(Document(text="", source_id="test:0:source:0"), _context())


def test_full_pipeline_prompts_and_arguments_exclude_evaluation_query() -> None:
    """全段階: 評価クエリ文字列が 7 回すべてのプロンプト・引数・結果へ混入しない。"""
    item = BenchItem(
        item_id="test:0",
        query=SECRET_QUERY,
        tags=("synthetic-tag",),
        sources=tuple(
            Source(
                url=f"https://example.invalid/source/{index}",
                raw_text=f"SYNTHETIC RAW {index}",
                cleaned_text=DOC_TEXT if index == 0 else f"SYNTHETIC CLEANED {index}",
            )
            for index in range(4)
        ),
        target_index=0,
        dataset_revision="synthetic-revision",
    )
    document = make_document(item, 0)
    llm = _ScriptedLLMClient(_pipeline_responses())
    optimizer = get_optimizer("qi_geo", llm=llm)

    result = optimizer.optimize(document, _context())

    assert len(llm.calls) == 8
    serialized_calls = json.dumps(llm.calls, ensure_ascii=False, sort_keys=True)
    assert SECRET_QUERY not in serialized_calls
    for call in llm.calls:
        assert SECRET_QUERY not in call["prompt"]
        assert SECRET_QUERY not in (call["system"] or "")
        assert call["model"] == "test-model"
        assert call["temperature"] == 0.2
        assert call["n"] == 1
    assert SECRET_QUERY not in result.text
    assert SECRET_QUERY not in repr(document)
