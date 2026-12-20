"""Tests for the generic LLM optimizer (T5-5).

Covers the rewrite scenario in docs/implementation-plan.md T5-5 plus the LLM
call parameters, prompt contents, empty-extraction fallback, and registry
registration. Every test runs offline with sockets blocked and uses only
``FakeLLMClient`` or a local recording stub.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from qigeo.llm import FakeLLMClient, LLMResponse, Usage
from qigeo.optimizers import (
    Document,
    GenericLlmOptimizer,
    OptimizationContext,
    Optimizer,
    get_optimizer,
)
from qigeo.optimizers.generic_llm import MAX_TOKENS, PROMPT_TEMPLATE, build_prompt


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _RecordingLLMClient:
    """Local LLM stub that records requests and returns fixed texts."""

    provider = "recording-stub"

    def __init__(self, *texts: str) -> None:
        self._texts = texts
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
        return LLMResponse(
            texts=self._texts[:n],
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )


def _make_document(text: str = "Synthetic source document.\nSecond paragraph.") -> Document:
    return Document(text=text, source_id="test:0:source:3")


def _make_context(
    *,
    model: str = "test-model",
    temperature: float = 0.7,
    seed: int | None = 42,
) -> OptimizationContext:
    return OptimizationContext(model=model, temperature=temperature, seed=seed)


def test_generic_llm_rewrites_document_with_generic_prompt() -> None:
    """Given GenericLlmOptimizer、Then 一般的な LLM 最適化プロンプトで文書を書き換える。"""
    llm = _RecordingLLMClient("```\nImproved synthetic document.\n```")
    optimizer = GenericLlmOptimizer(llm=llm)
    document = _make_document("SYNTHETIC DOCUMENT BODY 123")
    context = _make_context()

    result = optimizer.optimize(document, context)

    assert optimizer.name == "generic_llm"
    assert len(llm.calls) == 1
    sent_prompt = llm.calls[0]["prompt"]
    assert sent_prompt == build_prompt(document.text)
    assert sent_prompt == PROMPT_TEMPLATE.format(document=document.text)
    assert document.text in sent_prompt
    assert "clarity" in sent_prompt
    assert "structure" in sent_prompt
    assert "completeness" in sent_prompt
    assert result == Document(text="Improved synthetic document.", source_id=document.source_id)


def test_unfenced_response_is_returned_unchanged() -> None:
    """フェンスなしの出力は extract_code_fence によりそのまま採用される。"""
    llm = _RecordingLLMClient("Improved synthetic document.")
    optimizer = GenericLlmOptimizer(llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result == Document(text="Improved synthetic document.", source_id=document.source_id)


@pytest.mark.parametrize(
    "texts",
    [
        (),
        ("",),
        ("   ",),
        ("```\n```",),
    ],
)
def test_empty_extraction_returns_original_document(texts: tuple[str, ...]) -> None:
    """抽出結果が空のときは元の Document をそのまま返す。"""
    llm = _RecordingLLMClient(*texts)
    optimizer = GenericLlmOptimizer(llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result is document
    assert result == document


def test_llm_call_receives_model_temperature_and_generation_parameters() -> None:
    """llm.complete に model・temperature・n=1・max_tokens が渡る。"""
    llm = _RecordingLLMClient("Improved synthetic document.")
    optimizer = GenericLlmOptimizer(llm=llm)
    context = _make_context(model="test-model-x", temperature=0.3, seed=7)

    optimizer.optimize(_make_document(), context)

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["model"] == "test-model-x"
    assert call["temperature"] == 0.3
    assert call["n"] == 1
    assert call["max_tokens"] == MAX_TOKENS


def test_generic_llm_is_registered_and_created_with_llm() -> None:
    """get_optimizer("generic_llm", llm=...) で生成できる。"""
    llm = _RecordingLLMClient("```\nImproved registered output.\n```")
    optimizer = get_optimizer("generic_llm", llm=llm)

    assert isinstance(optimizer, GenericLlmOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == "generic_llm"

    document = _make_document()
    result = optimizer.optimize(document, _make_context())
    assert result == Document(text="Improved registered output.", source_id=document.source_id)


def test_generic_llm_works_with_fake_llm_client() -> None:
    """FakeLLMClient を使った決定論的な書き換えがネットワークなしで動く。"""
    optimizer = get_optimizer("generic_llm", llm=FakeLLMClient())
    document = _make_document("Synthetic document for FakeLLMClient.")
    context = _make_context(model="fake-test-model", temperature=0.0)

    result = optimizer.optimize(document, context)

    assert result.text.startswith("[fake:fake-test-model:1] ")
    assert result.source_id == document.source_id
