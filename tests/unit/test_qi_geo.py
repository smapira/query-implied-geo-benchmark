"""Tests for the QI-GEO optimizer entry points (issue #8).

Covers registry construction with and without an LLM client/config, the
no-op optimize behaviour while stages 01-03 are implemented, the absence of
any query-accepting member or field, and evaluation-query non-mixing in both
optimize arguments and LLM prompts. Every test runs offline with sockets
blocked and uses only synthetic data.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import socket
from typing import Any

import pytest

from benchmarks.datasets.geobench import BenchItem, Source
from qigeo.llm import FakeLLMClient, LLMResponse
from qigeo.optimizers import (
    Document,
    OptimizationContext,
    Optimizer,
    QiGeoConfig,
    QiGeoOptimizer,
    get_optimizer,
    list_optimizers,
    make_context,
    make_document,
)
from qigeo.optimizers.qi_geo import QiGeoDiagnostics, QiGeoLLMRequiredError

SECRET_QUERY = "secret evaluation query qigeo-4f8a"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _PromptCapturingLLMClient:
    """Wrap FakeLLMClient and record every request sent through it."""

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


def _make_document(text: str = "Synthetic source document.") -> Document:
    return Document(text=text, source_id="test:0:source:3")


def _make_context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.7, seed=42)


def _make_item(*, query: str = SECRET_QUERY) -> BenchItem:
    sources = tuple(
        Source(
            url=f"https://example.invalid/source/{index}",
            raw_text=f"SYNTHETIC RAW {index}",
            cleaned_text=f"SYNTHETIC CLEANED {index}",
        )
        for index in range(4)
    )
    return BenchItem(
        item_id="test:0",
        query=query,
        tags=("synthetic-tag",),
        sources=sources,
        target_index=0,
        dataset_revision="synthetic-revision",
    )


def test_qi_geo_optimize_returns_original_document_unchanged() -> None:
    """Given QiGeoOptimizer、When optimize、Then 段階 01〜06 を実行し元の Document を返す。"""
    llm = _PromptCapturingLLMClient()
    optimizer = QiGeoOptimizer(llm=llm)
    document = _make_document("Synthetic source paragraph for optimize.")
    context = _make_context()

    result = optimizer.optimize(document, context)

    assert optimizer.name == "qi_geo"
    assert isinstance(optimizer, Optimizer)
    assert result is document
    assert result == document
    # FakeLLMClient returns non-JSON, so stage 02/03 yield no entities/relations
    # (stages 04/05 skip without an LLM call) and stages 05.5 and 06 still run
    # on blocks.
    assert len(llm.calls) == 4
    assert all(call["model"] == "test-model" for call in llm.calls)


def test_qi_geo_optimize_without_llm_raises_clear_error() -> None:
    """llm なしの QiGeoOptimizer は LLM が必要な段階で明確なエラーを送出する。"""
    optimizer = get_optimizer("qi_geo")
    document = _make_document("Synthetic non-empty source body.")

    with pytest.raises(QiGeoLLMRequiredError, match="LLM client"):
        optimizer.optimize(document, _make_context())


def test_qi_geo_without_llm_accepts_empty_document() -> None:
    """空文書は LLM 呼び出しなしでそのまま返る。"""
    optimizer = QiGeoOptimizer()
    document = _make_document("")

    result = optimizer.optimize(document, _make_context())

    assert result is document


def test_qi_geo_class_and_config_have_no_query_accepting_member() -> None:
    """Given QiGeoOptimizer と設定/診断モデル、Then query を受け取るメンバ・フィールドがない。"""
    signature = inspect.signature(QiGeoOptimizer.optimize)
    assert list(signature.parameters) == ["self", "document", "context"]
    class_parameters = inspect.signature(QiGeoOptimizer).parameters
    assert all("query" not in name.lower() for name in class_parameters)

    for member_name, member in inspect.getmembers(QiGeoOptimizer):
        assert "query" not in member_name.lower()
        if inspect.isfunction(member) or inspect.ismethod(member):
            for parameter in inspect.signature(member).parameters:
                assert "query" not in parameter.lower()

    assert "query" not in vars(QiGeoOptimizer)
    assert not hasattr(QiGeoOptimizer(), "query")
    for model in (QiGeoConfig, QiGeoDiagnostics):
        for field in dataclasses.fields(model):
            assert "query" not in field.name.lower()


def test_qi_geo_is_registered_without_arguments() -> None:
    """get_optimizer("qi_geo") が引数なしで QiGeoOptimizer を返す。"""
    optimizer = get_optimizer("qi_geo")

    assert isinstance(optimizer, QiGeoOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == "qi_geo"
    assert optimizer.config == QiGeoConfig()


def test_qi_geo_registry_accepts_llm_and_config_keywords() -> None:
    """get_optimizer("qi_geo", llm=..., config=...) で設定付きで生成できる。"""
    llm = FakeLLMClient()
    config = QiGeoConfig(chunk_chars=128, chunk_overlap_chars=16, max_tokens_per_call=64)
    optimizer = get_optimizer("qi_geo", llm=llm, config=config)

    assert isinstance(optimizer, QiGeoOptimizer)
    assert optimizer.config == config
    result = optimizer.optimize(_make_document(), _make_context())
    assert result.source_id == "test:0:source:3"

    mapping_optimizer = get_optimizer(
        "qi_geo", llm=llm, config={"chunk_chars": 256, "chunk_overlap_chars": 0}
    )
    assert isinstance(mapping_optimizer, QiGeoOptimizer)
    assert mapping_optimizer.config.chunk_chars == 256
    assert mapping_optimizer.config.chunk_overlap_chars == 0


def test_list_optimizers_still_has_twelve_including_qi_geo() -> None:
    """list_optimizers() は 12 件で qi_geo を含む。"""
    names = list_optimizers()

    assert len(names) == 12
    assert "qi_geo" in names


def test_evaluation_query_is_absent_from_optimize_arguments_and_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """評価クエリ文字列が optimize の引数と LLM 呼び出しプロンプトに混入しない。"""
    item = _make_item(query=SECRET_QUERY)
    document = make_document(item, 0)
    document = Document(
        text="Synthetic source body for query leak test.", source_id=document.source_id
    )
    context = make_context(model="fake-test-model", temperature=0.7, seed=42)
    llm = _PromptCapturingLLMClient()
    optimizer = get_optimizer("qi_geo", llm=llm)

    captured_arguments: list[tuple[Document, OptimizationContext]] = []
    original_optimize = QiGeoOptimizer.optimize

    def _spy(self: QiGeoOptimizer, doc: Document, ctx: OptimizationContext) -> Document:
        captured_arguments.append((doc, ctx))
        return original_optimize(self, doc, ctx)

    monkeypatch.setattr(QiGeoOptimizer, "optimize", _spy)

    optimized = optimizer.optimize(document, context)

    assert captured_arguments == [(document, context)]
    serialized_arguments = json.dumps(
        {
            "call": [
                dataclasses.asdict(captured_arguments[0][0]),
                dataclasses.asdict(captured_arguments[0][1]),
            ]
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    assert SECRET_QUERY not in serialized_arguments
    assert SECRET_QUERY not in repr(captured_arguments)
    assert len(llm.calls) == 4
    for call in llm.calls:
        assert SECRET_QUERY not in call["prompt"]
        assert document.text in call["prompt"]
        assert call["model"] == "fake-test-model"
        assert call["temperature"] == 0.7
        assert call["n"] == 1
        assert call["max_tokens"] == QiGeoConfig().max_tokens_per_call
    assert SECRET_QUERY not in json.dumps(llm.calls, ensure_ascii=False, sort_keys=True)
    assert optimized.source_id == document.source_id
    assert SECRET_QUERY not in optimized.text
