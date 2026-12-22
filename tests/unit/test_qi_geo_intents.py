"""Tests for QI-GEO stage 05.5 search intent inference (2026-12-22).

Every test uses a scripted local LLM client and synthetic text only; sockets
are blocked and no real article or evaluation query data is used.
"""

from __future__ import annotations

import json
import socket
from typing import Any

import pytest

from qigeo.llm import LLMResponse, Usage
from qigeo.optimizers import OptimizationContext, QiGeoConfig
from qigeo.optimizers.qi_geo import (
    Block,
    BlockKind,
    CoverageEntry,
    Entity,
    ExpansionTerm,
    GraphExpansionResult,
    Relation,
    RelationExtractionResult,
    SearchIntent,
    SearchIntentResult,
    build_intent_prompt,
    infer_search_intents,
)
from qigeo.optimizers.qi_geo.intents import SEARCH_INTENT_SYSTEM_PROMPT

SECRET_QUERY = "secret evaluation query qigeo-5f03"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _blocks() -> tuple[Block, ...]:
    texts = (
        ("b0001", BlockKind.HEADING, "# Synthetic Topic"),
        ("b0002", BlockKind.PARAGRAPH, "Alice placed the synthetic sample on the shelf."),
        ("b0003", BlockKind.PARAGRAPH, "The sample is kept dry."),
    )
    blocks: list[Block] = []
    cursor = 0
    for anchor_id, kind, text in texts:
        blocks.append(
            Block(
                anchor_id=anchor_id,
                start=cursor,
                end=cursor + len(text),
                kind=kind,
                text=text,
            )
        )
        cursor += len(text)
    return tuple(blocks)


def _relations() -> RelationExtractionResult:
    return RelationExtractionResult(
        chunks=(),
        chunk_records=(),
        entities=(
            Entity(name="Alice", entity_type="person", anchor_id="b0002", chunk_index=0),
            Entity(
                name="synthetic sample",
                entity_type=None,
                anchor_id="b0002",
                chunk_index=1,
            ),
        ),
        relations=(
            Relation(
                subject="Alice",
                predicate="placed",
                object="synthetic sample",
                anchor_id="b0002",
                chunk_index=0,
            ),
        ),
    )


def _expansion() -> GraphExpansionResult:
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


def _context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.2, seed=7)


class _ScriptedLLMClient:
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


VALID_PAYLOAD = json.dumps(
    {
        "intents": [
            [
                "How the synthetic sample is stored",
                "synthetic sample storage conditions",
                "b0002",
                0.8,
                "The block mentions the sample is kept dry.",
            ],
            [
                "Where Alice placed the sample",
                "Alice placed synthetic sample shelf",
                "b0002",
                0.5,
                "The paragraph states where Alice placed it.",
            ],
        ]
    }
)


def test_infer_search_intents_normal_returns_fields_and_records_ok() -> None:
    """05.5 正常系: 意図・検索クエリ・アンカー・信頼度・根拠を返し ok を記録。"""
    llm = _ScriptedLLMClient([VALID_PAYLOAD])
    config = QiGeoConfig(max_intents=5, max_tokens_per_call=777)

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=config,
        context=_context(),
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["model"] == "test-model"
    assert call["temperature"] == 0.2
    assert call["n"] == 1
    assert call["max_tokens"] == 777
    assert call["system"] == SEARCH_INTENT_SYSTEM_PROMPT
    assert "Infer the search intents" in call["prompt"]
    assert "# Synthetic Topic" in call["prompt"]
    assert "Alice placed the synthetic sample on the shelf." in call["prompt"]
    assert "Alice" in call["prompt"]
    assert "synthetic sample" in call["prompt"]
    assert "storage conditions" in call["prompt"]
    assert "synthetic one-hop rationale" in call["prompt"]
    assert "Return at most 5 search intents." in call["prompt"]
    assert SECRET_QUERY not in call["prompt"]
    assert SECRET_QUERY not in (call["system"] or "")

    assert isinstance(result, SearchIntentResult)
    assert result.call_records[0].ok is True
    assert [intent.query for intent in result.intents] == [
        "synthetic sample storage conditions",
        "Alice placed synthetic sample shelf",
    ]
    assert result.intents[0] == SearchIntent(
        intent="How the synthetic sample is stored",
        query="synthetic sample storage conditions",
        anchor_id="b0002",
        confidence=0.8,
        rationale="The block mentions the sample is kept dry.",
    )
    payload = result.to_dict()
    assert payload["intents"][0]["intent"] == "How the synthetic sample is stored"
    assert payload["call_records"][0]["status"] == "ok"
    json.dumps(payload, ensure_ascii=False)


def test_infer_search_intents_filters_anchors_dedupes_clamps_and_caps() -> None:
    """未知アンカー除外・クエリ重複排除・信頼度 clamp・max_intents 上限・順序維持。"""
    payload = json.dumps(
        {
            "intents": [
                ["Unknown anchor", "unknown anchor query", "b9999", 0.9, "unused"],
                ["Upper confidence", "query one", "b0002", 1.7, "clamped high"],
                ["Duplicate query", " Query   One ", "b0003", 0.4, "duplicate"],
                ["Lower confidence", "query two", "b0003", -0.3, "clamped low"],
                ["Third kept", "query three", "b0002", 0.5, "third"],
                ["Fourth capped", "query four", "b0002", 0.5, "fourth"],
                {
                    "intent": "Legacy object",
                    "query": "query three",
                    "anchor_id": "b0002",
                    "confidence": 0.9,
                    "rationale": "duplicate of query three",
                },
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(max_intents=3),
        context=_context(),
    )

    assert [intent.query for intent in result.intents] == [
        "query one",
        "query two",
        "query three",
    ]
    assert result.intents[0].anchor_id == "b0002"
    assert result.intents[0].confidence == 1.0
    assert result.intents[1].confidence == 0.0
    assert result.intents[2].confidence == 0.5
    assert result.call_records[0].ok is True


def test_infer_search_intents_accepts_object_entries_and_invalid_confidence_drops() -> None:
    """旧オブジェクト形式を受理し、信頼度が数値でない項目は捨てる。"""
    payload = json.dumps(
        {
            "intents": [
                {
                    "intent": "Legacy object intent",
                    "query": "legacy query",
                    "anchor_id": "b0002",
                    "confidence": 0.6,
                    "rationale": "legacy rationale",
                },
                {
                    "intent": "Bad confidence bool",
                    "query": "bad query",
                    "anchor_id": "b0002",
                    "confidence": True,
                    "rationale": "invalid confidence",
                },
                {
                    "intent": "Missing rationale",
                    "query": "missing rationale query",
                    "anchor_id": "b0002",
                    "confidence": 0.5,
                },
            ]
        }
    )
    llm = _ScriptedLLMClient([payload])

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert [intent.query for intent in result.intents] == ["legacy query"]
    assert result.intents[0].rationale == "legacy rationale"


def test_infer_search_intents_all_unknown_anchors_records_skipped() -> None:
    """全件が存在しないアンカーなら空結果で invalid_payload を記録する。"""
    payload = json.dumps({"intents": [["Intent", "query", "b9999", 0.5, "r"]]})
    llm = _ScriptedLLMClient([payload])

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.intents == ()
    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == "invalid_payload"
    assert "anchors" in (record.detail or "")


@pytest.mark.parametrize(
    ("raw", "expected_error"),
    [
        ("", "empty_response"),
        (None, "empty_response"),
        ("not json", "invalid_json"),
        ("[]", "invalid_payload"),
        (json.dumps({"intents": "nope"}), "invalid_payload"),
        (json.dumps({"intents": []}), "empty_payload"),
        (json.dumps({"intents": [["only intent"]]}), "empty_payload"),
    ],
)
def test_infer_search_intents_failures_record_and_return_empty(
    raw: str | None, expected_error: str
) -> None:
    """空・不正 JSON・不正 payload は空結果と StageCallRecord になる。"""
    llm = _ScriptedLLMClient([raw])

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.intents == ()
    assert len(result.call_records) == 1
    assert result.call_records[0].status == "skipped"
    assert result.call_records[0].error == expected_error
    assert result.call_records[0].ok is False


def test_infer_search_intents_llm_exception_records_and_returns_empty() -> None:
    """LLM 例外は伝播させず llm_error を記録して空結果で続行する。"""
    llm = _ScriptedLLMClient([ValueError("synthetic intent failure")])

    result = infer_search_intents(
        _blocks(),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result.intents == ()
    record = result.call_records[0]
    assert record.status == "skipped"
    assert record.error == "llm_error"
    assert "synthetic intent failure" in (record.detail or "")


def test_infer_search_intents_empty_document_makes_no_call() -> None:
    """空文書・ブロック無しは LLM を呼ばず空結果を返す。"""
    llm = _ScriptedLLMClient([])

    result = infer_search_intents(
        (),
        _relations(),
        _expansion(),
        llm=llm,
        config=QiGeoConfig(),
        context=_context(),
    )

    assert result == SearchIntentResult(intents=(), call_records=())
    assert llm.calls == []


def test_infer_search_intents_prompt_uses_excerpts_and_max_intents() -> None:
    """プロンプトはブロック抜粋と固定指示だけを使い、評価クエリを含まない。"""
    long_block = Block(
        anchor_id="b0001",
        start=0,
        end=400,
        kind=BlockKind.PARAGRAPH,
        text=("Synthetic sentence about a sample. " * 12).strip(),
    )
    prompt = build_intent_prompt(
        (long_block,),
        _relations(),
        _expansion(),
        max_intents=2,
    )

    assert "Return at most 2 search intents." in prompt
    assert "b0001" in prompt
    assert "…" in prompt
    assert "Synthetic sentence about a sample." in prompt
    assert "Do not invent facts" in prompt
    assert "Do not add intents the document does not address" in prompt
    assert SECRET_QUERY not in prompt
    assert "evaluation query" not in prompt.lower()
