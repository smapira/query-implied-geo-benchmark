"""Tests for the optimizer interface and data-leak prevention (T5-1).

Every test runs offline with sockets blocked. Synthetic benchmark items stand
in for GEO-Bench rows, and Fake LLM clients stand in for real model calls.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import socket
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from benchmarks.datasets.geobench import BenchItem, Source
from qigeo.llm import FakeLLMClient, LLMResponse
from qigeo.optimizers import (
    Document,
    OptimizationContext,
    Optimizer,
    make_context,
    make_document,
)

SECRET_QUERY = "secret evaluation query 4f8a"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_item(
    *,
    item_id: str = "test:0",
    query: str = SECRET_QUERY,
    source_count: int = 5,
    target_index: int = 3,
) -> BenchItem:
    sources = tuple(
        Source(
            url=f"https://example.invalid/{item_id}/source/{index}",
            raw_text=f"SYNTHETIC RAW {item_id} {index}",
            cleaned_text=f"SYNTHETIC CLEANED {item_id} {index}",
        )
        for index in range(source_count)
    )
    return BenchItem(
        item_id=item_id,
        query=query,
        tags=("synthetic-tag",),
        sources=sources,
        target_index=target_index,
        dataset_revision="synthetic-revision",
    )


class _CapturingOptimizer:
    """Optimizer stub that records the arguments passed to ``optimize``."""

    name = "capturing"

    def __init__(self) -> None:
        self.calls: list[tuple[Document, OptimizationContext]] = []

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        self.calls.append((document, context))
        return Document(
            text=f"{document.text} [optimized]",
            source_id=document.source_id,
        )


class _PromptCapturingLLMClient:
    """Wrap FakeLLMClient and record every prompt sent through it."""

    provider = "capturing-fake"

    def __init__(self) -> None:
        self._inner = FakeLLMClient()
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
        return self._inner.complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )


class _LLMOptimizer:
    """Optimizer stub shaped like a real LLM-backed optimizer."""

    name = "llm_stub"

    def __init__(self, llm: _PromptCapturingLLMClient) -> None:
        self._llm = llm
        self.prompts: list[str] = []

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        prompt = f"Rewrite the document to be clearer.\n\n{document.text}"
        self.prompts.append(prompt)
        response = self._llm.complete(
            prompt=prompt,
            model=context.model,
            temperature=context.temperature,
            n=1,
            max_tokens=64,
        )
        return Document(text=response.texts[0], source_id=document.source_id)


def test_optimizer_optimize_signature_has_no_evaluation_query_argument() -> None:
    """optimize は document と context だけを受け取り、query 引数を持たない。"""
    signature = inspect.signature(Optimizer.optimize)
    parameters = list(signature.parameters.values())

    assert [parameter.name for parameter in parameters] == ["self", "document", "context"]
    assert all(
        parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for parameter in parameters
    )
    assert all("query" not in parameter.name.lower() for parameter in parameters)
    assert not any(
        parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        for parameter in parameters
    )


def test_optimization_context_fields_exclude_query() -> None:
    """OptimizationContext のフィールドに query という名前は存在しない。"""
    field_names = [field.name for field in dataclasses.fields(OptimizationContext)]

    assert field_names == ["model", "temperature", "seed"]
    assert "query" not in field_names
    assert all("query" not in name.lower() for name in field_names)
    assert "query" not in OptimizationContext.__annotations__
    assert make_context(model="test-model", temperature=0.7, seed=7) == OptimizationContext(
        model="test-model", temperature=0.7, seed=7
    )


def test_optimizer_call_arguments_do_not_contain_evaluation_query() -> None:
    """runner 相当が Optimizer を呼んだとき、引数に評価クエリ文字列が含まれない。"""
    item = _make_item(item_id="test:0", query=SECRET_QUERY, source_count=5)
    source_index = 3
    document = make_document(item, source_index)
    context = make_context(model="test-model", temperature=0.7, seed=42)
    optimizer = _CapturingOptimizer()

    result = optimizer.optimize(document, context)

    assert optimizer.calls == [(document, context)]
    assert isinstance(optimizer, Optimizer)
    captured_document, captured_context = optimizer.calls[0]
    assert captured_document.source_id == "test:0:source:3"
    assert captured_document.text == item.sources[source_index].cleaned_text
    assert captured_context == OptimizationContext(model="test-model", temperature=0.7, seed=42)
    serialized = json.dumps(
        {
            "call": [
                dataclasses.asdict(captured_document),
                dataclasses.asdict(captured_context),
            ]
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    assert SECRET_QUERY not in serialized
    assert SECRET_QUERY not in repr(optimizer.calls)
    assert result.source_id == "test:0:source:3"
    assert SECRET_QUERY not in repr(result)


def test_llm_optimizer_prompt_does_not_contain_evaluation_query() -> None:
    """実 LLM 相当の Optimizer が送るプロンプトに評価クエリ文字列が含まれない。"""
    item = _make_item(item_id="test:0", query=SECRET_QUERY)
    document = make_document(item, 3)
    context = make_context(model="fake-test-model", temperature=0.7, seed=42)
    llm = _PromptCapturingLLMClient()
    optimizer = _LLMOptimizer(llm)

    optimized = optimizer.optimize(document, context)

    assert len(llm.calls) == 1
    sent = llm.calls[0]
    assert sent["prompt"] == optimizer.prompts[0]
    assert SECRET_QUERY not in sent["prompt"]
    assert SECRET_QUERY not in json.dumps(llm.calls, ensure_ascii=False, sort_keys=True)
    assert document.text in sent["prompt"]
    assert sent["model"] == "fake-test-model"
    assert sent["temperature"] == 0.7
    assert sent["n"] == 1
    assert sent["max_tokens"] == 64
    assert optimized.source_id == document.source_id
    assert SECRET_QUERY not in optimized.text


def test_make_document_uses_cleaned_text_and_source_id_format() -> None:
    """make_document は cleaned_text と "<item_id>:source:<index>" を使う。"""
    item = _make_item(item_id="test:988", source_count=3, target_index=2)

    document = make_document(item, 2)

    assert document == Document(
        text="SYNTHETIC CLEANED test:988 2",
        source_id="test:988:source:2",
    )
    assert item.query not in document.text


@pytest.mark.parametrize("source_index", [-1, 3, 5])
def test_make_document_rejects_out_of_range_source_index(source_index: int) -> None:
    """範囲外の source_index は ValueError になる（負数も許さない）。"""
    item = _make_item(source_count=3, target_index=2)

    with pytest.raises(ValueError, match="source_index"):
        make_document(item, source_index)


def test_document_and_context_are_frozen() -> None:
    """Document と OptimizationContext は frozen dataclass である。"""
    document = Document(text="synthetic document", source_id="test:0:source:0")
    context = OptimizationContext(model="test-model", temperature=0.7)

    with pytest.raises(FrozenInstanceError):
        document.text = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        context.temperature = 0.0  # type: ignore[misc]
    assert context.seed is None
