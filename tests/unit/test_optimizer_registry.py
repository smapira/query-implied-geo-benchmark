"""Tests for the optimizer registry and identity optimizer (T5-2, T5-3).

Every test runs offline with sockets blocked. Tests that register temporary
optimizers replace the registry mapping with a per-test copy through
``monkeypatch`` so the global registry is left unchanged.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from qigeo.llm import FakeLLMClient, OpenAICompatibleClient
from qigeo.optimizers import (
    Document,
    IdentityOptimizer,
    OptimizationContext,
    Optimizer,
    get_optimizer,
    list_optimizers,
    register_optimizer,
)
from qigeo.optimizers import registry as registry_module


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _isolate_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the current test a private copy of the registry mapping."""
    monkeypatch.setattr(registry_module, "_FACTORIES", dict(registry_module._FACTORIES))


def test_get_optimizer_returns_registered_instance() -> None:
    """登録済みの identity を取得すると IdentityOptimizer のインスタンスが返る。"""
    optimizer = get_optimizer("identity")

    assert isinstance(optimizer, IdentityOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == "identity"


def test_get_optimizer_unknown_name_raises_key_error_with_registered_names() -> None:
    """未登録名は KeyError になり、メッセージに登録済み一覧が含まれる。"""
    with pytest.raises(KeyError) as excinfo:
        get_optimizer("unknown")

    message = str(excinfo.value)
    assert "unknown" in message
    assert "registered optimizers" in message
    for name in list_optimizers():
        assert name in message


def test_registering_same_name_twice_raises_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同じ名前で 2 回登録すると ValueError になる（グローバル状態は汚さない）。"""
    temp_name = "_test_duplicate_optimizer"
    assert temp_name not in list_optimizers()
    _isolate_registry(monkeypatch)

    @register_optimizer(temp_name)
    def _factory() -> IdentityOptimizer:
        return IdentityOptimizer()

    with pytest.raises(ValueError, match=temp_name):
        register_optimizer(temp_name)(_factory)

    assert temp_name in list_optimizers()


def test_get_optimizer_forwards_keyword_arguments_to_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_optimizer はキーワード引数をファクトリへ渡す（LLM 系の将来拡張用）。"""
    _isolate_registry(monkeypatch)
    received: dict[str, Any] = {}

    @register_optimizer("_test_kwarg_optimizer")
    def _factory(*, llm: Any, model: str) -> IdentityOptimizer:
        received["llm"] = llm
        received["model"] = model
        return IdentityOptimizer()

    llm = FakeLLMClient()
    optimizer = get_optimizer("_test_kwarg_optimizer", llm=llm, model="test-model")

    assert isinstance(optimizer, IdentityOptimizer)
    assert received == {"llm": llm, "model": "test-model"}


def test_list_optimizers_contains_identity() -> None:
    """list_optimizers() に identity が含まれる。"""
    names = list_optimizers()

    assert isinstance(names, tuple)
    assert "identity" in names


def test_list_optimizers_matches_complete_expected_set() -> None:
    """list_optimizers() が 12 件の登録済みオプティマイザと完全一致する。"""
    expected = (
        "generic_llm",
        "identity",
        "original_geo_authoritative",
        "original_geo_cite_sources",
        "original_geo_easy_to_understand",
        "original_geo_fluency_optimization",
        "original_geo_keyword_stuffing",
        "original_geo_quotation_addition",
        "original_geo_statistics_addition",
        "original_geo_technical_terms",
        "original_geo_unique_words",
        "qi_geo",
    )

    assert list_optimizers() == expected
    assert len(list_optimizers()) == 12


def test_identity_registry_accepts_llm_keyword_for_runner_uniformity() -> None:
    """get_optimizer("identity", llm=...) も llm を受け流して成功する。"""
    optimizer = get_optimizer("identity", llm=FakeLLMClient())

    assert isinstance(optimizer, IdentityOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == "identity"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Synthetic document body.",
        "見出し\n\n本文 [1] を含む合成文書。\n- 箇条書き",
    ],
)
def test_identity_optimizer_preserves_text_and_source_id(text: str) -> None:
    """任意の文書で出力 text と source_id が入力と完全一致する。"""
    optimizer = IdentityOptimizer()
    document = Document(text=text, source_id="test:0:source:3")
    context = OptimizationContext(model="test-model", temperature=0.7, seed=42)

    result = optimizer.optimize(document, context)

    assert result.text == text
    assert result.source_id == document.source_id
    assert result == document


def test_identity_optimizer_makes_no_llm_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Identity の実行で LLM 呼び出しが 0 回であることを確認する。"""
    calls: list[str] = []

    def _forbidden_complete(self: Any, **kwargs: Any) -> Any:
        calls.append("complete")
        raise AssertionError("identity optimizer must not call an LLM")

    monkeypatch.setattr(FakeLLMClient, "complete", _forbidden_complete)
    monkeypatch.setattr(OpenAICompatibleClient, "complete", _forbidden_complete)

    optimizer = get_optimizer("identity")
    document = Document(text="Synthetic document body.", source_id="test:0:source:0")
    context = OptimizationContext(model="test-model", temperature=0.7)

    result = optimizer.optimize(document, context)

    assert calls == []
    assert result.text == document.text
