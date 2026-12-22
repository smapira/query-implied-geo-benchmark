"""Tests for QI-GEO stages 04 (KG mapping), 05 (expansion), and 06 (gaps).

All tests use a scripted local LLM client and synthetic text only; sockets are
blocked and no real article or evaluation query data is used.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from qigeo.llm import LLMResponse, Usage
from qigeo.optimizers import Document, OptimizationContext, QiGeoConfig, get_optimizer
from qigeo.optimizers.qi_geo import (
    CoverageEntry,
    Entity,
    ExpansionTerm,
    GraphExpansionResult,
    InformationGapResult,
    KgNodeMapping,
    KgRelationMapping,
    KgVocabularyError,
    KnowledgeGraphMappingResult,
    Relation,
    RelationExtractionResult,
    detect_information_gaps,
    estimate_token_count,
    expand_graph,
    extract_blocks,
    load_kg_vocabulary,
    map_knowledge_graph,
)
from qigeo.optimizers.qi_geo.coref import ResolvedBlock

SECRET_QUERY = "secret evaluation query qigeo-9c1d"

DOC_TEXT = (
    "# Synthetic Topic\n\nAlice placed the synthetic sample on the table. The sample is kept dry."
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _ScriptedLLMClient:
    """Local LLM stub returning scripted texts or raising scripted exceptions."""

    provider = "recording-stub"

    def __init__(self, responses: list[str | Exception | None]) -> None:
        self._responses = list(responses)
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
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )


def _context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.2, seed=7)


def _entities_relations() -> tuple[tuple[Entity, ...], tuple[Relation, ...]]:
    entities = (
        Entity(name="Alice", entity_type="person", anchor_id="b0002", chunk_index=0),
        Entity(
            name="synthetic sample",
            entity_type=None,
            anchor_id="b0002",
            chunk_index=1,
        ),
    )
    relations = (
        Relation(
            subject="Alice",
            predicate="placed",
            object="synthetic sample",
            anchor_id="b0002",
            chunk_index=0,
        ),
        Relation(
            subject="synthetic sample",
            predicate="stored at",
            object="dry shelf",
            anchor_id="b0001",
            chunk_index=1,
        ),
    )
    return entities, relations


def _mapping_payload() -> str:
    return json.dumps(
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
                },
                {
                    "subject": "synthetic sample",
                    "predicate": "stored at",
                    "object": "dry shelf",
                    "kg_predicate": "kg:relation:location",
                    "relation_type": "metadata",
                },
            ],
        }
    )


def _sample_mapping() -> KnowledgeGraphMappingResult:
    return KnowledgeGraphMappingResult(
        nodes=(
            KgNodeMapping(
                name="Alice",
                local_type="person",
                kg_id="kg:person:alice",
                kg_type="person",
                anchor_id="b0002",
                chunk_index=0,
                mapped=True,
            ),
            KgNodeMapping(
                name="synthetic sample",
                local_type=None,
                kg_id=None,
                kg_type=None,
                anchor_id="b0002",
                chunk_index=1,
                mapped=False,
            ),
        ),
        relations=(
            KgRelationMapping(
                subject="Alice",
                predicate="placed",
                object="synthetic sample",
                kg_predicate="kg:relation:place",
                relation_type="causal",
                anchor_id="b0002",
                chunk_index=0,
                mapped=True,
            ),
            KgRelationMapping(
                subject="synthetic sample",
                predicate="stored at",
                object="dry shelf",
                kg_predicate=None,
                relation_type="metadata",
                anchor_id="b0001",
                chunk_index=1,
                mapped=False,
            ),
        ),
        vocabulary_path=None,
        vocabulary_used=False,
        call_records=(),
    )


def _sample_expansion() -> GraphExpansionResult:
    return GraphExpansionResult(
        terms=(
            ExpansionTerm(
                concept="storage conditions",
                source_node="local:synthetic sample",
                relation_type="explanatory",
                rationale="synthetic one-hop rationale",
                anchor_id="b0002",
            ),
        ),
        coverage_map=(
            CoverageEntry(entity="Alice"),
            CoverageEntry(entity="synthetic sample"),
            CoverageEntry(entity="Alice", relation="placed", object="synthetic sample"),
        ),
        filtered_relations=(),
        discarded_concepts=(),
        call_records=(),
    )


def _resolved_blocks(text: str = DOC_TEXT) -> tuple[ResolvedBlock, ...]:
    extraction = extract_blocks(text)
    return tuple(
        ResolvedBlock(
            anchor_id=block.anchor_id,
            start=block.start,
            end=block.end,
            kind=block.kind,
            original_text=block.text,
            resolved_text=block.text,
        )
        for block in extraction.blocks
    )


def _relations_result() -> RelationExtractionResult:
    entities, relations = _entities_relations()
    return RelationExtractionResult(
        chunks=(), chunk_records=(), entities=entities, relations=relations
    )


def test_stage04_maps_entities_and_keeps_unmatched_as_local_nodes() -> None:
    """04 正常系: エンティティ・関係を KG に写像し、未対応はローカルノードで保持する。"""
    entities, relations = _entities_relations()
    payload = json.dumps(
        {
            "nodes": [{"name": "Alice", "kg_id": "kg:person:alice", "kg_type": "person"}],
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
    llm = _ScriptedLLMClient([payload])

    result = map_knowledge_graph(
        entities,
        relations,
        llm=llm,
        config=QiGeoConfig(max_tokens_per_call=111),
        context=_context(),
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["max_tokens"] == 111
    assert call["n"] == 1
    assert call["model"] == "test-model"
    assert call["system"]
    assert "Alice" in call["prompt"]
    assert "synthetic sample" in call["prompt"]
    assert "dry shelf" in call["prompt"]
    assert "No local vocabulary" in call["prompt"]
    assert result.call_records[0].ok is True
    assert len(result.nodes) == 2
    assert result.nodes[0].mapped is True
    assert result.nodes[0].kg_id == "kg:person:alice"
    assert result.nodes[0].kg_type == "person"
    assert result.nodes[0].chunk_index == 0
    assert result.nodes[1].mapped is False
    assert result.nodes[1].kg_id is None
    assert result.nodes[1].local_type is None
    assert result.nodes[1].chunk_index == 1
    assert result.nodes[1].node_id == "local:synthetic sample"
    assert result.unmapped_nodes == ("synthetic sample",)
    assert len(result.relations) == 2
    assert result.relations[0].mapped is True
    assert result.relations[0].kg_predicate == "kg:relation:place"
    assert result.relations[0].relation_type == "causal"
    assert result.relations[1].mapped is False
    assert result.relations[1].kg_predicate is None
    assert result.unmapped_relations == ("synthetic sample | stored at | dry shelf",)
    assert result.vocabulary_used is False
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_stage04_with_vocabulary_accepts_only_vocabulary_ids(tmp_path: Path) -> None:
    """04 語彙指定時: 語彙内の id だけを対応済みとし、語彙外はローカルにする。"""
    vocab_path = tmp_path / "vocab.json"
    vocab_path.write_text(
        json.dumps(
            {
                "nodes": [
                    {
                        "id": "kg:person:alice",
                        "type": "person",
                        "names": ["Alice"],
                    }
                ],
                "relations": [
                    {
                        "id": "kg:relation:place",
                        "type": "causal",
                        "names": ["placed"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    payload = json.dumps(
        {
            "nodes": [
                {"name": "Alice", "kg_id": "kg:person:alice", "kg_type": "person"},
                {
                    "name": "synthetic sample",
                    "kg_id": "kg:not_in_vocab",
                    "kg_type": "concept",
                },
            ],
            "relations": [
                {
                    "subject": "Alice",
                    "predicate": "placed",
                    "object": "synthetic sample",
                    "kg_predicate": "kg:relation:place",
                },
                {
                    "subject": "synthetic sample",
                    "predicate": "stored at",
                    "object": "dry shelf",
                    "kg_predicate": "kg:relation:not_in_vocab",
                    "relation_type": "metadata",
                },
            ],
        }
    )
    entities, relations = _entities_relations()
    llm = _ScriptedLLMClient([payload])
    config = QiGeoConfig(kg_vocabulary_path=str(vocab_path))

    result = map_knowledge_graph(entities, relations, llm=llm, config=config, context=_context())

    prompt = llm.calls[0]["prompt"]
    assert "kg:person:alice" in prompt
    assert "kg:relation:place" in prompt
    assert "Use only ids from the local vocabulary" in prompt
    assert result.vocabulary_used is True
    assert result.vocabulary_path == str(vocab_path)
    assert result.nodes[0].mapped is True
    assert result.nodes[1].mapped is False
    assert result.nodes[1].kg_id is None
    assert result.relations[0].mapped is True
    assert result.relations[0].relation_type == "causal"
    assert result.relations[1].mapped is False
    assert result.relations[1].kg_predicate is None
    assert result.relations[1].relation_type == "metadata"
    assert result.unmapped_nodes == ("synthetic sample",)


def test_load_kg_vocabulary_accepts_yaml_and_rejects_invalid(tmp_path: Path) -> None:
    """語彙ローダは YAML を受け入れ、不正 YAML・空・未知キーを拒否する。"""
    yaml_path = tmp_path / "vocab.yaml"
    yaml_path.write_text(
        "nodes:\n  - id: kg:node:a\n    type: concept\n    names: [A]\n", encoding="utf-8"
    )
    vocabulary = load_kg_vocabulary(yaml_path)
    assert vocabulary.node_ids == frozenset({"kg:node:a"})
    assert vocabulary.nodes[0].names == ("A",)

    for name, content in [
        ("empty.yaml", ""),
        ("unknown.yaml", "other: 1\n"),
        ("bad_entry.yaml", "nodes:\n  - type: concept\n"),
        ("empty_lists.yaml", "nodes: []\nrelations: []\n"),
        ("duplicate.yaml", "nodes:\n  - id: a\n  - id: a\n"),
    ]:
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        with pytest.raises(KgVocabularyError):
            load_kg_vocabulary(path)


def test_stage04_vocabulary_failure_records_error_and_keeps_local_nodes(tmp_path: Path) -> None:
    """04 語彙読み込み失敗: vocabulary_error を記録し LLM を呼ばずローカルで続行する。"""
    missing = tmp_path / "missing.yaml"
    entities, relations = _entities_relations()
    llm = _ScriptedLLMClient([_mapping_payload()])

    result = map_knowledge_graph(
        entities,
        relations,
        llm=llm,
        config=QiGeoConfig(kg_vocabulary_path=str(missing)),
        context=_context(),
    )

    assert llm.calls == []
    assert result.vocabulary_used is False
    assert result.call_records[0].status == "skipped"
    assert result.call_records[0].error == "vocabulary_error"
    assert all(not node.mapped for node in result.nodes)
    assert all(not relation.mapped for relation in result.relations)


@pytest.mark.parametrize(
    "raw, expected_error",
    [
        ("", "empty_response"),
        ("   ", "empty_response"),
        (None, "empty_response"),
        ("not json", "invalid_json"),
        ("[]", "invalid_payload"),
        ("{}", "empty_payload"),
        ('{"nodes": "bad"}', "invalid_payload"),
    ],
)
def test_stage04_bad_output_records_error_and_keeps_local_nodes(
    raw: str | None, expected_error: str
) -> None:
    """04 失敗系: 空・不正 JSON・不正ペイロードでも入力をローカルノードとして残す。"""
    entities, relations = _entities_relations()
    llm = _ScriptedLLMClient([raw])

    result = map_knowledge_graph(
        entities, relations, llm=llm, config=QiGeoConfig(), context=_context()
    )

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == expected_error
    assert len(result.nodes) == 2
    assert all(not node.mapped for node in result.nodes)
    assert len(result.relations) == 2
    assert all(not relation.mapped for relation in result.relations)


def test_stage04_llm_exception_is_recorded_and_keeps_local_nodes() -> None:
    """04 LLM 例外: 伝播させず llm_error を記録しローカルノードで続行する。"""
    entities, relations = _entities_relations()
    llm = _ScriptedLLMClient([RuntimeError("synthetic mapping failure")])

    result = map_knowledge_graph(
        entities, relations, llm=llm, config=QiGeoConfig(), context=_context()
    )

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic mapping failure" in (record.detail or "")
    assert len(result.nodes) == 2
    assert len(result.relations) == 2


def test_stage04_no_input_makes_no_llm_call() -> None:
    """04 入力が空なら LLM を呼ばず空結果を返す。"""
    llm = _ScriptedLLMClient([])

    result = map_knowledge_graph((), (), llm=llm, config=QiGeoConfig(), context=_context())

    assert llm.calls == []
    assert result.nodes == ()
    assert result.relations == ()
    assert result.call_records == ()


def test_stage04_accepts_indexed_tuple_schema_and_fits_output_limit() -> None:
    """04 新スキーマ: 入力 id 参照のタプル配列で応答し、1024 トークン以内に収まる。"""
    entities = tuple(
        Entity(
            name=f"合成エンティティ{index}",
            entity_type="concept",
            anchor_id=f"b{index + 1:04d}",
            chunk_index=0,
        )
        for index in range(20)
    )
    relations = tuple(
        Relation(
            subject=f"合成エンティティ{index % 20}",
            predicate="関連する",
            object=f"合成エンティティ{(index + 1) % 20}",
            anchor_id=f"b{index + 1:04d}",
            chunk_index=0,
        )
        for index in range(30)
    )
    nodes_payload = [
        [f"E{index + 1}", f"kg:concept:example-{index}", "concept"] for index in range(20)
    ]
    relations_payload = [
        [f"R{index + 1}", f"kg:relation:example-{index}", "explanatory"] for index in range(30)
    ]
    response = json.dumps({"nodes": nodes_payload, "relations": relations_payload})
    assert estimate_token_count(response) <= QiGeoConfig().max_tokens_per_call
    llm = _ScriptedLLMClient([response])

    result = map_knowledge_graph(
        entities, relations, llm=llm, config=QiGeoConfig(), context=_context()
    )

    prompt = llm.calls[0]["prompt"]
    assert "- E1 | name=合成エンティティ0" in prompt
    assert "- R1 | subject=合成エンティティ0" in prompt
    assert "omit unmapped items" in prompt
    assert result.call_records[0].ok is True
    assert result.nodes[0].mapped is True
    assert result.nodes[0].kg_id == "kg:concept:example-0"
    assert result.nodes[19].name == "合成エンティティ19"
    assert result.relations[0].mapped is True
    assert result.relations[0].relation_type == "explanatory"
    assert all(relation.kg_predicate for relation in result.relations)


def test_stage04_accepts_fenced_json_and_normalizes_unknown_relation_type() -> None:
    """04 ```json フェンスを解釈し、未知の関係種別は other に正規化する。"""
    entities, relations = _entities_relations()
    payload = json.dumps(
        {
            "nodes": [{"name": "Alice", "kg_id": "kg:person:alice"}],
            "relations": [
                {
                    "subject": "Alice",
                    "predicate": "placed",
                    "object": "synthetic sample",
                    "kg_predicate": "kg:relation:place",
                    "relation_type": "unexpected-facet",
                }
            ],
        }
    )
    llm = _ScriptedLLMClient([f"```json\n{payload}\n```"])

    result = map_knowledge_graph(
        entities, relations, llm=llm, config=QiGeoConfig(), context=_context()
    )

    assert result.call_records[0].ok is True
    assert result.nodes[0].mapped is True
    assert result.nodes[0].kg_type is None
    assert result.relations[0].relation_type == "other"


def test_stage05_expands_one_hop_with_rationale_and_builds_coverage_map() -> None:
    """05 正常系: 1 ホップ概念を根拠付きで得て coverage map を構築する。"""
    payload = json.dumps(
        {
            "terms": [
                {
                    "concept": "dry shelf material",
                    "source_node": "local:synthetic sample",
                    "relation_type": "explanatory",
                    "rationale": "synthetic expansion rationale",
                    "anchor_id": "b0001",
                }
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = expand_graph(
        _sample_mapping(),
        llm=llm,
        config=QiGeoConfig(max_tokens_per_call=321),
        context=_context(),
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["max_tokens"] == 321
    assert call["n"] == 1
    assert call["system"]
    assert "kg:person:alice" in call["prompt"]
    assert "local:synthetic sample" in call["prompt"]
    assert "Alice --placed--> synthetic sample" in call["prompt"]
    assert "stored at" not in call["prompt"]
    assert "Return at most 20 related concepts." in call["prompt"]
    assert result.call_records[0].ok is True
    assert len(result.terms) == 1
    term = result.terms[0]
    assert term.concept == "dry shelf material"
    assert term.source_node == "local:synthetic sample"
    assert term.relation_type == "explanatory"
    assert term.rationale == "synthetic expansion rationale"
    assert term.anchor_id == "b0001"
    assert len(result.coverage_map) == 4
    assert result.coverage_map[0] == CoverageEntry(entity="Alice")
    assert result.coverage_map[2].entity == "Alice"
    assert result.coverage_map[2].relation == "placed"
    assert result.coverage_map[2].object == "synthetic sample"
    assert len(result.filtered_relations) == 1
    assert result.filtered_relations[0].predicate == "stored at"
    assert result.filtered_relations[0].relation_type == "metadata"
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_stage05_accepts_compact_term_arrays_and_fits_output_limit() -> None:
    """05 新スキーマ: 短い根拠付きの配列応答を解釈し、20 件でも 1024 に収まる。"""
    payload = json.dumps(
        {
            "terms": [
                [
                    "保存条件の検討",
                    "local:synthetic sample",
                    "explanatory",
                    "文書の関係から関連する",
                    "b0001",
                ],
                [
                    "乾燥した棚の素材",
                    "kg:person:alice",
                    "definitional",
                    "一ホップで定義される",
                    "b0002",
                ],
            ]
        },
        ensure_ascii=False,
    )
    llm = _ScriptedLLMClient([payload])

    result = expand_graph(
        _sample_mapping(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    prompt = llm.calls[0]["prompt"]
    assert '"short rationale", "b0001"' in prompt
    assert "under 40 characters" in prompt
    assert result.call_records[0].ok is True
    assert [term.concept for term in result.terms] == ["保存条件の検討", "乾燥した棚の素材"]
    assert result.terms[0].rationale == "文書の関係から関連する"
    assert result.terms[0].anchor_id == "b0001"

    worst_case = json.dumps(
        {
            "terms": [
                ["保存条件の検討", "local:node", "definitional", "文書の関係から関連する", "b0001"]
                for _ in range(20)
            ]
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    assert estimate_token_count(worst_case) <= QiGeoConfig().max_tokens_per_call


def test_stage05_filters_metadata_navigation_and_prioritizes_relation_types() -> None:
    """05 §IV.C フィルタ: metadata/navigation を除外し、定義・因果・説明を優先して上限で切る。"""
    mapping = KnowledgeGraphMappingResult(
        nodes=(
            KgNodeMapping(
                name="Alice",
                local_type="person",
                kg_id="kg:person:alice",
                kg_type="person",
                anchor_id="b0002",
                chunk_index=0,
                mapped=True,
            ),
        ),
        relations=(
            KgRelationMapping(
                subject="Alice",
                predicate="mentions",
                object="site",
                kg_predicate="kg:rel:mention",
                relation_type="navigation",
                anchor_id="b0001",
                chunk_index=0,
                mapped=True,
            ),
            KgRelationMapping(
                subject="Alice",
                predicate="works on",
                object="topic",
                kg_predicate="kg:rel:work",
                relation_type="other",
                anchor_id="b0001",
                chunk_index=0,
                mapped=True,
            ),
            KgRelationMapping(
                subject="Alice",
                predicate="defined",
                object="thing",
                kg_predicate="kg:rel:define",
                relation_type="definitional",
                anchor_id="b0002",
                chunk_index=0,
                mapped=True,
            ),
            KgRelationMapping(
                subject="Alice",
                predicate="causes",
                object="effect",
                kg_predicate="kg:rel:cause",
                relation_type="causal",
                anchor_id="b0002",
                chunk_index=0,
                mapped=True,
            ),
        ),
        vocabulary_path=None,
        vocabulary_used=False,
        call_records=(),
    )
    payload = json.dumps(
        {
            "terms": [
                {
                    "concept": "unrelated note",
                    "relation_type": "other",
                    "rationale": "synthetic rationale 1",
                },
                {
                    "concept": "site navigation",
                    "relation_type": "navigation",
                    "rationale": "synthetic rationale 2",
                },
                {
                    "concept": "definition detail",
                    "relation_type": "definitional",
                    "rationale": "synthetic rationale 3",
                },
                {
                    "concept": "causal detail",
                    "relation_type": "causal",
                    "rationale": "synthetic rationale 4",
                },
                {
                    "concept": "definition detail",
                    "relation_type": "definitional",
                    "rationale": "duplicate",
                },
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = expand_graph(
        mapping,
        llm=llm,
        config=QiGeoConfig(max_expansion_terms=2),
        context=_context(),
    )

    prompt = llm.calls[0]["prompt"]
    assert "mentions" not in prompt
    assert prompt.index("defined") < prompt.index("works on")
    assert prompt.index("causes") < prompt.index("works on")
    assert [term.concept for term in result.terms] == [
        "definition detail",
        "causal detail",
    ]
    assert "site navigation" in result.discarded_concepts
    assert "unrelated note" in result.discarded_concepts
    assert result.discarded_concepts.count("definition detail") == 1
    assert [relation.predicate for relation in result.filtered_relations] == ["mentions"]
    assert result.call_records[0].ok is True


def test_stage05_keeps_entity_specific_expansions_of_the_same_concept() -> None:
    """05 重複統合（#38）: 同じ概念でも出所エンティティが違えば別の用語として残す。"""
    payload = json.dumps(
        {
            "terms": [
                ["カンナビノイド", "THCNM", "definitional", "成分の上位概念", "b0001"],
                ["カンナビノイド", "CBX", "definitional", "成分の上位概念", "b0001"],
                ["カンナビノイド", "CBX", "definitional", "重複", "b0001"],
            ]
        },
        ensure_ascii=False,
    )
    llm = _ScriptedLLMClient([payload])

    result = expand_graph(_sample_mapping(), llm=llm, config=QiGeoConfig(), context=_context())

    assert [term.concept for term in result.terms] == ["カンナビノイド", "カンナビノイド"]
    assert [term.source_node for term in result.terms] == ["THCNM", "CBX"]
    # 同じ概念・同じ出所の重複だけを捨てる。
    assert result.discarded_concepts == ("カンナビノイド",)


@pytest.mark.parametrize(
    "raw, expected_error",
    [
        ("", "empty_response"),
        (None, "empty_response"),
        ("not json", "invalid_json"),
        ("[]", "invalid_payload"),
        ("{}", "empty_payload"),
        ('{"terms": [{"concept": "x"}]}', "empty_payload"),
    ],
)
def test_stage05_bad_output_is_recorded_and_keeps_coverage_map(
    raw: str | None, expected_error: str
) -> None:
    """05 失敗系: 空・不正 JSON 等は記録して空の拡張で続行し coverage map は残す。"""
    llm = _ScriptedLLMClient([raw])

    result = expand_graph(_sample_mapping(), llm=llm, config=QiGeoConfig(), context=_context())

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == expected_error
    assert result.terms == ()
    assert len(result.coverage_map) == 4


def test_stage05_llm_exception_is_recorded_and_keeps_coverage_map() -> None:
    """05 LLM 例外: 伝播させず記録し coverage map は返す。"""
    llm = _ScriptedLLMClient([ValueError("synthetic expansion failure")])

    result = expand_graph(_sample_mapping(), llm=llm, config=QiGeoConfig(), context=_context())

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic expansion failure" in (record.detail or "")
    assert result.terms == ()
    assert len(result.coverage_map) == 4


def test_stage05_no_input_makes_no_llm_call() -> None:
    """05 ノードも関係も無ければ LLM を呼ばない。"""
    empty = KnowledgeGraphMappingResult(
        nodes=(),
        relations=(),
        vocabulary_path=None,
        vocabulary_used=False,
        call_records=(),
    )
    llm = _ScriptedLLMClient([])

    result = expand_graph(empty, llm=llm, config=QiGeoConfig(), context=_context())

    assert llm.calls == []
    assert result.terms == ()
    assert result.coverage_map == ()
    assert result.call_records == ()


def test_stage06_returns_anchored_gaps_and_serializes() -> None:
    """06 正常系: アンカー付きの説明・根拠・確信度付きギャップ候補を得る。"""
    payload = json.dumps(
        {
            "gaps": [
                {
                    "concept": "storage conditions",
                    "explanation": "synthetic missing explanation",
                    "rationale": "synthetic rationale from relation",
                    "confidence": 0.75,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "shelf label",
                    "explanation": "synthetic second explanation",
                    "rationale": "synthetic second rationale",
                    "confidence": 3,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "unknown anchor gap",
                    "explanation": "synthetic dropped explanation",
                    "rationale": "synthetic dropped rationale",
                    "confidence": 0.5,
                    "anchor_id": "b9999",
                },
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = detect_information_gaps(
        _resolved_blocks(),
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(max_tokens_per_call=444),
        context=_context(),
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["max_tokens"] == 444
    assert call["system"]
    assert "# Synthetic Topic" in call["prompt"]
    assert "Alice placed the synthetic sample on the table." in call["prompt"]
    assert "The sample is kept dry." in call["prompt"]
    assert "b0002" in call["prompt"]
    assert "storage conditions" in call["prompt"]
    assert "synthetic one-hop rationale" in call["prompt"]
    assert result.call_records[0].ok is True
    assert [gap.concept for gap in result.gaps] == ["storage conditions", "shelf label"]
    assert result.gaps[0].anchor_id == "b0002"
    assert result.gaps[0].explanation == "synthetic missing explanation"
    assert result.gaps[0].rationale == "synthetic rationale from relation"
    assert result.gaps[0].confidence == 0.75
    assert result.gaps[1].confidence == 1.0
    assert result.excluded_covered_concepts == ()
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_stage06_excludes_concepts_already_in_coverage_map() -> None:
    """06 coverage map: 既出のエンティティ名・関係トリプルに一致する候補を除外する。"""
    payload = json.dumps(
        {
            "gaps": [
                {
                    "concept": "alice",
                    "explanation": "already an entity",
                    "rationale": "synthetic rationale",
                    "confidence": 0.5,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "Alice placed synthetic sample",
                    "explanation": "already a triple",
                    "rationale": "synthetic rationale",
                    "confidence": 0.5,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "storage conditions",
                    "explanation": "missing explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.5,
                    "anchor_id": "b0002",
                },
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = detect_information_gaps(
        _resolved_blocks(),
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert [gap.concept for gap in result.gaps] == ["storage conditions"]
    assert result.excluded_covered_concepts == (
        "alice",
        "Alice placed synthetic sample",
    )
    assert "Alice" in llm.calls[0]["prompt"]
    assert "Concepts already covered" in llm.calls[0]["prompt"]


def test_stage06_excludes_composite_concepts_made_only_of_covered_labels() -> None:
    """06 複合概念の既出判定（#38）: 全部分が既出の複合概念は除外し、新しい部分があれば残す。"""
    payload = json.dumps(
        {
            "gaps": [
                {
                    "concept": "Aliceのsynthetic sample",
                    "explanation": "synthetic covered composite explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.9,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "Aliceの storage conditions",
                    "explanation": "synthetic new composite explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.8,
                    "anchor_id": "b0002",
                },
                {
                    "concept": "storage conditions",
                    "explanation": "synthetic single concept explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.7,
                    "anchor_id": "b0002",
                },
            ]
        },
        ensure_ascii=False,
    )
    llm = _ScriptedLLMClient([payload])

    result = detect_information_gaps(
        _resolved_blocks(),
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert [gap.concept for gap in result.gaps] == [
        "Aliceの storage conditions",
        "storage conditions",
    ]
    assert result.excluded_covered_concepts == ("Aliceのsynthetic sample",)


@pytest.mark.parametrize(
    "raw, expected_error",
    [
        ("", "empty_response"),
        (None, "empty_response"),
        ("not json", "invalid_json"),
        ("[]", "invalid_payload"),
        ("{}", "empty_payload"),
        ('{"gaps": [{"concept": "x"}]}', "empty_payload"),
        (
            json.dumps(
                {
                    "gaps": [
                        {
                            "concept": "x",
                            "explanation": "y",
                            "rationale": "z",
                            "confidence": 0.5,
                            "anchor_id": "b9999",
                        }
                    ]
                }
            ),
            "invalid_payload",
        ),
    ],
)
def test_stage06_failed_call_is_recorded_and_returns_no_gaps(
    raw: str | None, expected_error: str
) -> None:
    """06 失敗系: 空・不正 JSON・未知アンカーのみ等は記録して候補なしで続行する。"""
    llm = _ScriptedLLMClient([raw])

    result = detect_information_gaps(
        _resolved_blocks(),
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == expected_error
    assert result.gaps == ()
    assert result.excluded_covered_concepts == ()


def test_stage06_llm_exception_is_recorded_and_returns_no_gaps() -> None:
    """06 LLM 例外: 伝播させず記録し、編集なしで続行できる結果を返す。"""
    llm = _ScriptedLLMClient([RuntimeError("synthetic gap failure")])

    result = detect_information_gaps(
        _resolved_blocks(),
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic gap failure" in (record.detail or "")
    assert result.gaps == ()


def test_stage06_no_blocks_makes_no_llm_call() -> None:
    """06 ブロックが無ければ LLM を呼ばない。"""
    llm = _ScriptedLLMClient([])

    result = detect_information_gaps(
        (),
        RelationExtractionResult(chunks=(), chunk_records=(), entities=(), relations=()),
        _sample_expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert llm.calls == []
    assert isinstance(result, InformationGapResult)
    assert result.gaps == ()
    assert result.call_records == ()


def test_stage06_splits_long_input_and_merges_cross_chunk_gaps() -> None:
    """06 分割: 長い文書をチャンクに分け、各呼び出しのアンカーを検証して統合する。"""
    from qigeo.optimizers.qi_geo import chunk_text

    text = (
        "Alice placed the synthetic sample on the table. " * 8
        + "\n\n"
        + "The synthetic sample is kept on a dry shelf. " * 8
    )
    blocks = _resolved_blocks(text)
    second_block_start = blocks[1].start
    config = QiGeoConfig(chunk_chars=200, chunk_overlap_chars=20)
    expected_chunks = chunk_text(text, chunk_chars=200, chunk_overlap_chars=20)
    assert len(expected_chunks) >= 2

    responses: list[str] = []
    for index, chunk in enumerate(expected_chunks):
        owned_start = chunk.start + chunk.overlap_chars
        anchor = "b0001" if owned_start < second_block_start else "b0002"
        responses.append(
            json.dumps(
                {
                    "gaps": [
                        {
                            "concept": f"gap {index}",
                            "explanation": "synthetic explanation",
                            "rationale": "synthetic rationale",
                            "confidence": 0.5,
                            "anchor_id": anchor,
                        }
                    ]
                }
            )
        )
    llm = _ScriptedLLMClient(responses)

    result = detect_information_gaps(
        blocks,
        _relations_result(),
        _sample_expansion(),
        llm=llm,
        config=config,
        context=_context(),
    )

    assert len(llm.calls) == len(expected_chunks)
    assert len(result.call_records) == len(expected_chunks)
    assert all(record.ok for record in result.call_records)
    for chunk, record in zip(expected_chunks, result.call_records, strict=True):
        assert record.unit_index == chunk.index
        assert record.start == chunk.start
        assert record.end == chunk.end
    assert [gap.concept for gap in result.gaps] == [
        f"gap {index}" for index in range(len(expected_chunks))
    ]


def test_full_optimizer_runs_stages_01_to_08_and_keeps_original_document() -> None:
    """optimize は 01〜08 を通しで実行し、編集なしなら元の Document を返す。"""
    coref = json.dumps(
        {
            "blocks": [{"anchor_id": "b0002", "resolved_text": "Alice placed it."}],
            "mentions": [{"mention": "it", "entity": "synthetic sample"}],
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
    mapping = _mapping_payload()
    expansion = json.dumps(
        {
            "terms": [
                {
                    "concept": "storage conditions",
                    "source_node": "kg:concept:sample",
                    "relation_type": "explanatory",
                    "rationale": "synthetic rationale",
                }
            ]
        }
    )
    intents = json.dumps(
        {
            "intents": [
                [
                    "How the synthetic sample is stored",
                    "synthetic sample storage conditions",
                    "b0002",
                    0.8,
                    "The block mentions storage conditions.",
                ]
            ]
        }
    )
    gaps = json.dumps(
        {
            "gaps": [
                {
                    "concept": "storage conditions",
                    "explanation": "synthetic explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.8,
                    "anchor_id": "b0002",
                }
            ]
        }
    )
    # analyze consumes stages 02-06 (6 calls); optimize consumes the same 6 and
    # then one stage 08 edit call, whose empty response is discarded safely.
    llm = _ScriptedLLMClient([coref, relations, mapping, expansion, intents, gaps] * 2 + [""])
    optimizer = get_optimizer("qi_geo", llm=llm)
    document = Document(text=DOC_TEXT, source_id="test:0:source:2")
    context = _context()

    diagnostics = optimizer.analyze(document, context)
    result = optimizer.optimize(document, context)

    assert len(llm.calls) == 13
    assert result is document
    assert "Append one short localized addition" in llm.calls[-1]["prompt"]
    assert len(diagnostics.mapping.nodes) == 2
    assert diagnostics.mapping.nodes[0].kg_id == "kg:person:alice"
    assert len(diagnostics.expansion.terms) == 1
    assert len(diagnostics.expansion.coverage_map) >= 2
    assert len(diagnostics.intents.intents) == 1
    assert diagnostics.intents.intents[0].anchor_id == "b0002"
    assert len(diagnostics.gaps.gaps) == 1
    assert len(diagnostics.ranking.selected_gaps) == 1
    assert diagnostics.edits.attempts == ()
    serialized = json.loads(diagnostics.to_json())
    assert serialized["mapping"]["call_records"][0]["status"] == "ok"
    assert serialized["expansion"]["terms"][0]["concept"] == "storage conditions"
    assert serialized["intents"]["intents"][0]["query"] == "synthetic sample storage conditions"
    assert serialized["gaps"]["gaps"][0]["confidence"] == 0.8
    assert serialized["ranking"]["ranked_gaps"][0]["score"] > 0
    assert serialized["llm_usage"]["call_count"] == 6
    assert result.text == DOC_TEXT


def test_stage_prompts_never_contain_evaluation_query() -> None:
    """全段階のプロンプトに評価クエリ文字列が混入しない。"""
    coref = json.dumps(
        {
            "blocks": [{"anchor_id": "b0002", "resolved_text": "Alice placed it."}],
            "mentions": [{"mention": "it", "entity": "synthetic sample"}],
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
    expansion = json.dumps(
        {
            "terms": [
                {
                    "concept": "storage conditions",
                    "source_node": "kg:concept:sample",
                    "relation_type": "explanatory",
                    "rationale": "synthetic rationale",
                }
            ]
        }
    )
    intents = json.dumps(
        {
            "intents": [
                [
                    "How the synthetic sample is stored",
                    "synthetic sample storage conditions",
                    "b0002",
                    0.8,
                    "The block mentions storage conditions.",
                ]
            ]
        }
    )
    gaps = json.dumps(
        {
            "gaps": [
                {
                    "concept": "storage conditions",
                    "explanation": "synthetic explanation",
                    "rationale": "synthetic rationale",
                    "confidence": 0.8,
                    "anchor_id": "b0002",
                }
            ]
        }
    )
    edit = json.dumps(
        {
            "anchor_id": "b0002",
            "addition": "The sample is kept dry and stored carefully.",
            "grounding": ["synthetic sample", "storage conditions"],
        }
    )
    claim_check = json.dumps(
        {
            "claims_preserved": True,
            "differences": [],
            "rationale": "synthetic claim preservation rationale",
        }
    )
    llm = _ScriptedLLMClient(
        [coref, relations, _mapping_payload(), expansion, intents, gaps, edit, claim_check]
    )
    optimizer = get_optimizer("qi_geo", llm=llm)
    document = Document(text=DOC_TEXT, source_id="test:0:source:3")

    result = optimizer.optimize(document, _context())

    assert len(llm.calls) == 8
    assert result is not document
    assert result.source_id == document.source_id
    assert SECRET_QUERY not in result.text
    assert "Append one short localized addition" in llm.calls[6]["prompt"]
    assert "claims_preserved" in llm.calls[7]["prompt"]
    serialized_calls = json.dumps(llm.calls, ensure_ascii=False, sort_keys=True)
    assert SECRET_QUERY not in serialized_calls
    for call in llm.calls:
        assert SECRET_QUERY not in call["prompt"]
        assert SECRET_QUERY not in (call["system"] or "")


def test_optimizer_without_llm_still_handles_empty_document() -> None:
    """llm=None の後方互換: 空文書は LLM なしで 01〜06 の空診断を返す。"""
    optimizer = get_optimizer("qi_geo")
    document = Document(text="", source_id="test:0:source:0")

    result = optimizer.optimize(document, _context())
    diagnostics = optimizer.analyze(document, _context())

    assert result is document
    assert diagnostics.mapping.nodes == ()
    assert diagnostics.mapping.call_records == ()
    assert diagnostics.expansion.terms == ()
    assert diagnostics.expansion.coverage_map == ()
    assert diagnostics.intents.intents == ()
    assert diagnostics.intents.call_records == ()
    assert diagnostics.gaps.gaps == ()
    assert diagnostics.gaps.call_records == ()
