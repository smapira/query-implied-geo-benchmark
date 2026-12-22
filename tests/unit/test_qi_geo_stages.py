"""Tests for stages 02 (coreference) and 03 (relations) plus diagnostics (issue #8).

Every test uses a scripted local LLM client and synthetic text only; sockets
are blocked.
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
    MAX_COREF_MENTIONS_PER_CHUNK,
    Block,
    BlockKind,
    CoreferenceResult,
    ResolvedBlock,
    apply_mention_resolutions,
    chunk_text,
    estimate_coref_output_chars,
    estimate_relation_output_chars,
    estimate_token_count,
    extract_blocks,
    extract_relations,
    resolve_coreferences,
)
from qigeo.optimizers.qi_geo import blocks as blocks_module

TEXT = (
    "# Synthetic Topic\n"
    "\n"
    "Alice placed the synthetic sample on the table. She labelled it carefully."
)

COREF_OK = json.dumps(
    {
        "blocks": [
            {
                "anchor_id": "b0002",
                "resolved_text": (
                    "Alice placed the synthetic sample on the table. "
                    "Alice labelled the synthetic sample carefully."
                ),
            }
        ],
        "mentions": [{"mention": "She", "entity": "Alice"}],
    }
)

REL_OK = json.dumps(
    {
        "entities": [
            ["Alice", "person", "b0002"],
            ["synthetic sample", "", "b0002"],
        ],
        "relations": [["E1", "placed", "E2", "b0002"]],
    }
)

MAP_OK = json.dumps(
    {
        "nodes": [
            {"name": "Alice", "kg_id": "kg:person:alice", "kg_type": "person"},
            {
                "name": "synthetic sample",
                "kg_id": "kg:concept:synthetic-sample",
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

EXPANSION_OK = json.dumps(
    {
        "terms": [
            {
                "concept": "storage conditions",
                "source_node": "kg:concept:synthetic-sample",
                "relation_type": "explanatory",
                "rationale": "synthetic one-hop concept linked to the sample",
                "anchor_id": "b0002",
            }
        ]
    }
)

GAPS_OK = json.dumps(
    {
        "gaps": [
            {
                "concept": "storage conditions",
                "explanation": "synthetic missing explanation",
                "rationale": "synthetic rationale from expansion",
                "confidence": 0.7,
                "anchor_id": "b0002",
            }
        ]
    }
)

INTENTS_OK = json.dumps(
    {
        "intents": [
            [
                "How the synthetic sample is stored",
                "synthetic sample storage conditions",
                "b0002",
                0.8,
                "The block says the sample is kept dry.",
            ]
        ]
    }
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


def _make_context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.2, seed=7)


def _extracted_blocks():
    extraction = extract_blocks(TEXT)
    assert extraction.extraction_fallback is False
    assert len(extraction.blocks) == 2
    return extraction.blocks


def test_coreference_resolves_blocks_and_records_mentions() -> None:
    """02 正常系: 解決後ブロックと mention→entity 対応を得る。"""
    blocks = _extracted_blocks()
    llm = _ScriptedLLMClient([COREF_OK])
    config = QiGeoConfig(max_tokens_per_call=321)

    result = resolve_coreferences(
        blocks,
        llm=llm,
        config=config,
        context=OptimizationContext(model="test-model", temperature=0.2, seed=7),
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["model"] == "test-model"
    assert call["temperature"] == 0.2
    assert call["n"] == 1
    assert call["max_tokens"] == 321
    assert call["system"]
    assert "b0002" in call["prompt"]
    assert blocks[1].text in call["prompt"]
    assert "Resolve coreferences" in call["prompt"]

    assert len(result.chunks) == 1
    assert result.chunks[0].start == 0
    assert result.chunks[0].end == len(TEXT)
    assert result.chunk_records[0].status == "ok"
    assert result.resolved_blocks[0].resolved_text == blocks[0].text
    assert result.resolved_blocks[1].changed is True
    assert "Alice labelled the synthetic sample" in result.resolved_blocks[1].resolved_text
    assert result.resolved_blocks[1].text == result.resolved_blocks[1].resolved_text
    assert len(result.mentions) == 1
    assert result.mentions[0].mention == "She"
    assert result.mentions[0].entity == "Alice"
    assert result.mentions[0].chunk_index == 0
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_coreference_accepts_fenced_json() -> None:
    """```json フェンス付きの応答も JSON として解釈する。"""
    blocks = _extracted_blocks()
    llm = _ScriptedLLMClient([f"```json\n{COREF_OK}\n```"])

    result = resolve_coreferences(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    assert result.chunk_records[0].status == "ok"
    assert result.resolved_blocks[1].changed is True


@pytest.mark.parametrize(
    "raw, expected_error",
    [
        ("", "empty_response"),
        ("   ", "empty_response"),
        ("```\n```", "empty_response"),
        (None, "empty_response"),
        ("{}", "empty_payload"),
        ("[]", "invalid_payload"),
        ("not json", "invalid_json"),
    ],
)
def test_coreference_failed_chunk_keeps_original_and_records_error(
    raw: str | None, expected_error: str
) -> None:
    """02 失敗系: 空出力・不正 JSON 等は原文維持で記録する。"""
    blocks = _extracted_blocks()
    llm = _ScriptedLLMClient([raw])

    result = resolve_coreferences(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    assert len(llm.calls) == 1
    record = result.chunk_records[0]
    assert record.status == "skipped"
    assert record.error == expected_error
    assert record.ok is False
    assert result.mentions == ()
    assert [block.resolved_text for block in result.resolved_blocks] == [
        block.text for block in blocks
    ]


def test_coreference_llm_exception_is_recorded_and_keeps_original() -> None:
    """02 LLM 例外: 伝播させず llm_error を記録し原文を維持する。"""
    blocks = _extracted_blocks()
    llm = _ScriptedLLMClient([RuntimeError("synthetic llm failure")])

    result = resolve_coreferences(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    record = result.chunk_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic llm failure" in (record.detail or "")
    assert [block.resolved_text for block in result.resolved_blocks] == [
        block.text for block in blocks
    ]


def test_coreference_multi_chunk_failure_continues_with_next_chunk() -> None:
    """複数チャンクで 1 つ失敗しても後続チャンクの成功結果は採用される。"""
    blocks = _extracted_blocks()
    config = QiGeoConfig(chunk_chars=60, chunk_overlap_chars=10)
    llm = _ScriptedLLMClient([RuntimeError("synthetic chunk failure")] + [COREF_OK] * 3)

    result = resolve_coreferences(blocks, llm=llm, config=config, context=_make_context())

    assert len(result.chunks) >= 2
    assert len(llm.calls) == len(result.chunks)
    assert result.chunk_records[0].status == "skipped"
    assert result.chunk_records[0].error == "llm_error"
    assert any(record.status == "ok" for record in result.chunk_records[1:])
    assert result.resolved_blocks[1].changed is True
    for chunk, record in zip(result.chunks, result.chunk_records, strict=True):
        assert record.chunk_index == chunk.index
        assert record.start == chunk.start
        assert record.end == chunk.end
        assert record.overlap_chars == chunk.overlap_chars


def test_coreference_long_single_block_prompt_is_bounded_by_chunk_chars() -> None:
    """長い単一ブロックでもチャンクごとのプロンプトは chunk_chars 程度に収まる。"""
    text = "Synthetic sentence about Alice and Bob. " * 120
    long_block = Block(
        anchor_id="b0001",
        start=0,
        end=len(text),
        kind=BlockKind.PARAGRAPH,
        text=text,
    )
    config = QiGeoConfig(chunk_chars=300, chunk_overlap_chars=30)
    chunks = chunk_text(text, chunk_chars=300, chunk_overlap_chars=30)
    assert len(chunks) >= 2
    payload = json.dumps({"mentions": [{"mention": "Alice", "entity": "Alice"}]})
    llm = _ScriptedLLMClient([payload] * len(chunks))

    result = resolve_coreferences((long_block,), llm=llm, config=config, context=_make_context())

    assert len(llm.calls) == len(chunks)
    for call in llm.calls:
        assert len(call["prompt"]) < len(text)
        assert len(call["prompt"]) < config.chunk_chars + 1500
    assert all(record.status == "ok" for record in result.chunk_records)
    assert result.resolved_blocks[0].resolved_text == text


def test_coreference_mentions_only_response_is_applied_deterministically() -> None:
    """02 新形式: mentions のみの短い応答を決定論的に適用し、長文エコーを要求しない。"""
    blocks = _extracted_blocks()
    payload = json.dumps(
        {
            "mentions": [
                {"mention": "She", "entity": "Alice"},
                {"mention": "it", "entity": "the sample"},
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = resolve_coreferences(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    prompt = llm.calls[0]["prompt"]
    assert "resolved_text" not in prompt
    assert '{"mentions": [{"mention": "...", "entity": "..."}]}' in prompt
    assert "Do not return the document text" in prompt
    assert f"Return at most {MAX_COREF_MENTIONS_PER_CHUNK} distinct pairs" in prompt
    assert result.chunk_records[0].status == "ok"
    resolved = result.resolved_blocks[1].resolved_text
    assert "Alice labelled the sample carefully." in resolved
    assert "She" not in resolved
    assert len(result.mentions) == 2


def test_apply_mention_resolutions_respects_word_boundaries_and_no_cascade() -> None:
    """mention 置換は ASCII 語境界を守り、置換結果が別の mention に化けない。"""
    text = "With it, She said she is here. Alice likes Alice."

    resolved = apply_mention_resolutions(
        text,
        [("it", "ITEM"), ("She", "Alice"), ("Alice", "Person"), ("here", "place")],
    )

    assert resolved == "With ITEM, Alice said she is place. Person likes Person."
    assert apply_mention_resolutions("", [("a", "b")]) == ""
    assert apply_mention_resolutions("abc", []) == "abc"


def test_coreference_output_token_bound_fits_1024_for_8000_char_japanese_text() -> None:
    """日本語 8,000 文字チャンクでも新形式の出力上限は max_tokens_per_call 1024 以下。"""
    japanese = ("これは合成の説明文です。短い文も含みます。" * 400)[:8000]
    extraction = extract_blocks(japanese)
    llm = _ScriptedLLMClient([json.dumps({"mentions": []})] * 4)
    config = QiGeoConfig(chunk_chars=8000, chunk_overlap_chars=500, max_tokens_per_call=1024)

    chunks = chunk_text(
        japanese,
        chunk_chars=config.chunk_chars,
        chunk_overlap_chars=config.chunk_overlap_chars,
    )
    assert chunks and len(chunks[0].text) == 8000
    resolve_coreferences(extraction.blocks, llm=llm, config=config, context=_make_context())

    worst_case = {
        "mentions": [
            {"mention": "あ" * 24, "entity": "い" * 48} for _ in range(MAX_COREF_MENTIONS_PER_CHUNK)
        ]
    }
    serialized = json.dumps(worst_case, ensure_ascii=False, separators=(",", ":"))
    assert len(serialized) == estimate_coref_output_chars()
    assert estimate_coref_output_chars() == 806
    assert estimate_token_count(serialized) <= config.max_tokens_per_call
    assert len(llm.calls[0]["prompt"]) > 8000
    assert llm.calls[0]["max_tokens"] == 1024


def test_coreference_ignores_unknown_anchor_and_empty_resolution() -> None:
    """未知のアンカーや空の解決テキストは適用しない。"""
    blocks = _extracted_blocks()
    payload = json.dumps(
        {
            "blocks": [
                {"anchor_id": "b9999", "resolved_text": "Hallucinated block."},
                {"anchor_id": "b0002", "resolved_text": "   "},
            ],
            "mentions": [],
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = resolve_coreferences(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    assert result.chunk_records[0].status == "skipped"
    assert result.chunk_records[0].error == "empty_payload"
    assert [block.resolved_text for block in result.resolved_blocks] == [
        block.text for block in blocks
    ]


def _resolved_blocks() -> tuple[ResolvedBlock, ...]:
    coref_llm = _ScriptedLLMClient([COREF_OK])
    coref_result = resolve_coreferences(
        _extracted_blocks(),
        llm=coref_llm,
        config=QiGeoConfig(),
        context=_make_context(),
    )
    assert isinstance(coref_result, CoreferenceResult)
    return coref_result.resolved_blocks


def test_relation_extraction_returns_entities_relations_and_anchors() -> None:
    """03 正常系: エンティティと主語・述語・目的語・根拠アンカーを JSON で得る。"""
    blocks = _resolved_blocks()
    llm = _ScriptedLLMClient([REL_OK])
    config = QiGeoConfig(max_tokens_per_call=222)

    result = extract_relations(blocks, llm=llm, config=config, context=_make_context())

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["max_tokens"] == 222
    assert call["n"] == 1
    assert call["system"]
    assert "b0002" in call["prompt"]
    assert blocks[1].resolved_text in call["prompt"]
    assert "Extract entities" in call["prompt"]
    assert result.chunk_records[0].status == "ok"
    assert [entity.name for entity in result.entities] == ["Alice", "synthetic sample"]
    assert result.entities[0].entity_type == "person"
    assert result.entities[1].entity_type is None
    assert result.entities[0].anchor_id == "b0002"
    assert result.entities[0].chunk_index == 0
    assert len(result.relations) == 1
    relation = result.relations[0]
    assert relation.subject == "Alice"
    assert relation.predicate == "placed"
    assert relation.object == "synthetic sample"
    assert relation.anchor_id == "b0002"
    assert relation.chunk_index == 0
    json.dumps(result.to_dict(), ensure_ascii=False)


def test_relation_extraction_accepts_fenced_json() -> None:
    """```json フェンス付きの関係抽出応答も解釈する。"""
    blocks = _resolved_blocks()
    llm = _ScriptedLLMClient([f"```json\n{REL_OK}\n```"])

    result = extract_relations(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    assert result.chunk_records[0].status == "ok"
    assert len(result.relations) == 1


def test_relation_extraction_compact_schema_resolves_ids_and_skips_bad_refs() -> None:
    """03 新形式: E# 参照を実体名に解決し、未知の参照や不正要素はスキップする。"""
    blocks = _resolved_blocks()
    payload = json.dumps(
        {
            "entities": [
                ["Alice", "person", "b0002"],
                ["synthetic sample", "concept", "b0002"],
            ],
            "relations": [
                ["E1", "placed", "E2", "b0002"],
                ["E9", "placed", "E2", "b0002"],
                ["Alice", "holds", "synthetic sample"],
            ],
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = extract_relations(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    assert result.chunk_records[0].status == "ok"
    assert [relation.subject for relation in result.relations] == ["Alice", "Alice"]
    assert [relation.object for relation in result.relations] == [
        "synthetic sample",
        "synthetic sample",
    ]
    assert result.relations[1].anchor_id is None
    prompt = llm.calls[0]["prompt"]
    assert '{"entities": [["name", "type", "b0001"]],' in prompt
    assert '"relations": [["E1", "predicate", "E2", "b0001"]]}' in prompt
    assert "E1" in prompt
    assert "Return at most" in prompt


@pytest.mark.parametrize(
    "raw, expected_error",
    [
        ("", "empty_response"),
        ("   ", "empty_response"),
        ("```\n```", "empty_response"),
        (None, "empty_response"),
        ("{}", "empty_payload"),
        ("[]", "invalid_payload"),
        ('{"entities": "bad"}', "invalid_payload"),
        ('{"relations": "bad"}', "invalid_payload"),
        ("not json", "invalid_json"),
    ],
)
def test_relation_failed_chunk_is_skipped_and_recorded(
    raw: str | None, expected_error: str
) -> None:
    """03 失敗系: 空出力・不正 JSON・不正ペイロードはチャンクをスキップする。"""
    blocks = _resolved_blocks()
    llm = _ScriptedLLMClient([raw])

    result = extract_relations(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    record = result.chunk_records[0]
    assert record.status == "skipped"
    assert record.error == expected_error
    assert result.entities == ()
    assert result.relations == ()


def test_relation_output_token_bound_fits_1024_for_8000_char_japanese_text() -> None:
    """日本語 8,000 文字チャンクでも新形式の出力上限は max_tokens_per_call 1024 以下。"""
    japanese = ("これは合成の説明文です。短い文も含みます。" * 400)[:8000]
    extraction = extract_blocks(japanese)
    compact = json.dumps(
        {
            "entities": [["合成エンティティ", "概念", "b0001"]],
            "relations": [["E1", "説明する", "E1", "b0001"]],
        },
        ensure_ascii=False,
    )
    llm = _ScriptedLLMClient([compact] * 4)
    config = QiGeoConfig(chunk_chars=8000, chunk_overlap_chars=500, max_tokens_per_call=1024)

    chunks = chunk_text(
        japanese,
        chunk_chars=config.chunk_chars,
        chunk_overlap_chars=config.chunk_overlap_chars,
    )
    assert chunks and len(chunks[0].text) == 8000
    resolved = tuple(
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
    result = extract_relations(resolved, llm=llm, config=config, context=_make_context())

    assert result.chunk_records[0].status == "ok"
    assert len(llm.calls) >= 1
    assert len(llm.calls[0]["prompt"]) > 8000
    assert llm.calls[0]["max_tokens"] == 1024

    worst_case = {
        "entities": [["あ" * 24, "い" * 12, "b0001"] for _ in range(10)],
        "relations": [
            [f"E{(index % 10) + 1}", "う" * 20, f"E{((index + 1) % 10) + 1}", "b0001"]
            for index in range(14)
        ],
    }
    serialized = json.dumps(worst_case, ensure_ascii=False, separators=(",", ":"))
    assert len(serialized) == estimate_relation_output_chars()
    assert estimate_token_count(serialized) <= config.max_tokens_per_call


def test_relation_llm_exception_is_recorded_and_skipped() -> None:
    """03 LLM 例外: 伝播させず llm_error を記録してそのチャンクをスキップする。"""
    blocks = _resolved_blocks()
    llm = _ScriptedLLMClient([ValueError("synthetic relation failure")])

    result = extract_relations(blocks, llm=llm, config=QiGeoConfig(), context=_make_context())

    record = result.chunk_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic relation failure" in (record.detail or "")
    assert result.entities == ()
    assert result.relations == ()


def test_optimizer_analyze_returns_serializable_diagnostics_and_does_not_write(
    tmp_path: Path,
) -> None:
    """optimize は 01〜06 を実行し、診断はまだ書き出さず空で受理する。"""
    document = Document(text=TEXT, source_id="test:0:source:4")
    context = _make_context()
    llm = _ScriptedLLMClient([COREF_OK, REL_OK, MAP_OK, EXPANSION_OK, INTENTS_OK, GAPS_OK])
    optimizer = get_optimizer(
        "qi_geo", llm=llm, config={"max_tokens_per_call": 256}, diagnostics_dir=tmp_path
    )

    diagnostics = optimizer.analyze(document, context)

    assert optimizer.diagnostics_dir == tmp_path
    assert len(llm.calls) == 6
    assert "Resolve coreferences" in llm.calls[0]["prompt"]
    assert "Extract entities" in llm.calls[1]["prompt"]
    assert "Map each entity" in llm.calls[2]["prompt"]
    assert "Expand the document knowledge graph" in llm.calls[3]["prompt"]
    assert "Infer the search intents" in llm.calls[4]["prompt"]
    assert "Identify informational gaps" in llm.calls[5]["prompt"]
    assert diagnostics.source_id == "test:0:source:4"
    assert diagnostics.text_chars == len(TEXT)
    assert diagnostics.extraction_fallback is False
    assert len(diagnostics.extraction.blocks) == 2
    assert len(diagnostics.coreference.mentions) == 1
    assert len(diagnostics.relations.relations) == 1
    assert len(diagnostics.mapping.nodes) == 2
    assert len(diagnostics.expansion.terms) == 1
    assert len(diagnostics.intents.intents) == 1
    assert diagnostics.intents.intents[0].query == "synthetic sample storage conditions"
    assert len(diagnostics.gaps.gaps) == 1
    serialized = diagnostics.to_json(indent=2)
    parsed = json.loads(serialized)
    assert parsed["extraction_fallback"] is False
    assert parsed["config"]["max_tokens_per_call"] == 256
    assert parsed["extraction"]["blocks"][0]["anchor_id"] == "b0001"
    assert parsed["coreference"]["chunk_records"][0]["status"] == "ok"
    assert parsed["relations"]["relations"][0]["object"] == "synthetic sample"
    assert parsed["mapping"]["nodes"][0]["kg_id"] == "kg:person:alice"
    assert parsed["expansion"]["terms"][0]["concept"] == "storage conditions"
    assert parsed["intents"]["intents"][0]["query"] == "synthetic sample storage conditions"
    assert parsed["gaps"]["gaps"][0]["anchor_id"] == "b0002"
    assert list(tmp_path.iterdir()) == []

    result = optimizer.optimize(document, context)
    assert result is document


def test_optimizer_records_extraction_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """段階 01 のフォールバックは診断の extraction_fallback に記録される。"""

    def _boom(_: str) -> list[Any]:
        raise RuntimeError("synthetic extraction failure")

    monkeypatch.setattr(blocks_module, "_parse_blocks", _boom)
    document = Document(text=TEXT, source_id="test:0:source:5")
    llm = _ScriptedLLMClient(["", "", "", ""])
    optimizer = get_optimizer("qi_geo", llm=llm)

    diagnostics = optimizer.analyze(document, _make_context())

    assert diagnostics.extraction_fallback is True
    assert diagnostics.intents.intents == ()
    assert diagnostics.intents.call_records[0].error == "empty_response"
    assert "synthetic extraction failure" in (
        diagnostics.extraction.extraction_fallback_reason or ""
    )
    assert len(diagnostics.extraction.blocks) == 1
    assert diagnostics.extraction.blocks[0].text == TEXT
    assert json.loads(diagnostics.to_json())["extraction_fallback"] is True
