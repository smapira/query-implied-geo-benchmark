"""Tests for the original GEO optimizers (T5-4).

Covers the six scenarios in docs/implementation-plan.md T5-4 plus the LLM
call parameters, registry registration, and the upstream prompt comparison
for ``seo_optimize_mine2``. Every test runs offline with sockets blocked and
uses only ``FakeLLMClient`` or a local recording stub.
"""

from __future__ import annotations

import ast
import socket
from pathlib import Path
from typing import Any

import pytest

from qigeo.adapters.upstream_prompts import (
    GEO_METHOD_PROMPT_NAMES,
    load_geo_method_prompt,
    load_geo_method_system_prompt,
)
from qigeo.llm import FakeLLMClient, LLMResponse, Usage
from qigeo.optimizers import (
    Document,
    OptimizationContext,
    Optimizer,
    OriginalGeoOptimizer,
    get_optimizer,
    list_optimizers,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GEOPTIM_DIR = REPO_ROOT / "third_party" / "geo_optim"
GEO_METHODS_DIR = GEOPTIM_DIR / "prompts" / "geo_methods"
REFERENCE_GEO_FUNCTIONS = GEOPTIM_DIR / "reference" / "geo_functions.py"

UPSTREAM_FUNCTION_BY_METHOD = {
    "fluency_optimization": "fluent_optimization_gpt",
    "unique_words": "unique_words_optimization_gpt",
    "authoritative": "authoritative_optimization_mine",
    "quotation_addition": "more_quotes_mine",
    "cite_sources": "citing_credible_sources_mine",
    "easy_to_understand": "simple_language_mine",
    "technical_terms": "technical_terms_mine",
    "statistics_addition": "stats_optimization_mine",
    "keyword_stuffing": "seo_optimize_mine2",
}

UNSTRIPPED_METHODS = frozenset({"fluency_optimization", "unique_words"})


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


def _render_fstring(node: ast.JoinedStr, summary: str) -> str:
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif (
            isinstance(value, ast.FormattedValue)
            and isinstance(value.value, ast.Name)
            and value.value.id == "summary"
        ):
            parts.append(summary)
        else:
            raise AssertionError(f"unexpected f-string part: {ast.dump(value)}")
    return "".join(parts)


def _render_upstream_user_prompt(function_name: str, summary: str) -> str:
    """Reconstruct the upstream ``user_prompt`` from reference source via AST."""
    tree = ast.parse(REFERENCE_GEO_FUNCTIONS.read_text(encoding="utf-8"))
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name == function_name):
            continue
        for statement in ast.walk(node):
            if not isinstance(statement, ast.Assign):
                continue
            if not any(
                isinstance(target, ast.Name) and target.id == "user_prompt"
                for target in statement.targets
            ):
                continue
            value = statement.value
            stripped = False
            formatted = False
            while isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
                if value.func.attr == "strip":
                    stripped = True
                elif value.func.attr == "format":
                    formatted = True
                else:
                    break
                value = value.func.value
            if isinstance(value, ast.JoinedStr):
                text = _render_fstring(value, summary)
            elif isinstance(value, ast.Constant) and isinstance(value.value, str):
                text = value.value
            else:
                raise AssertionError(f"unsupported user_prompt expression: {ast.dump(value)}")
            if formatted:
                text = text.format(summary=summary)
            if stripped:
                text = text.strip()
            return text
    raise AssertionError(f"user_prompt assignment not found in {function_name}")


def test_fenced_response_is_extracted() -> None:
    """Given LLM が ```\nUpdated text\n``` を返す、Then 抽出結果は "Updated text"。"""
    llm = _RecordingLLMClient("```\nUpdated text\n```")
    optimizer = OriginalGeoOptimizer(method="fluency_optimization", llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result == Document(text="Updated text", source_id=document.source_id)


def test_unfenced_response_is_returned_unchanged() -> None:
    """Given フェンスなしの出力、Then そのまま返す。"""
    llm = _RecordingLLMClient("Optimized body text.")
    optimizer = OriginalGeoOptimizer(method="unique_words", llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result == Document(text="Optimized body text.", source_id=document.source_id)


def test_updated_prefix_removes_first_line() -> None:
    """Given "Updated ..." で始まる出力、Then 1 行目を除去（上流挙動）。"""
    llm = _RecordingLLMClient("Updated output\nOptimized body text.")
    optimizer = OriginalGeoOptimizer(method="authoritative", llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result == Document(text="Optimized body text.", source_id=document.source_id)


@pytest.mark.parametrize(
    "texts",
    [
        (),
        ("",),
        ("```\n```",),
        ("   ",),
    ],
)
def test_empty_response_returns_original_document(texts: tuple[str, ...]) -> None:
    """Given 空の出力、Then 元の文書を返す（上流挙動）。"""
    llm = _RecordingLLMClient(*texts)
    optimizer = OriginalGeoOptimizer(method="cite_sources", llm=llm)
    document = _make_document()

    result = optimizer.optimize(document, _make_context())

    assert result is document
    assert result == document


def test_real_fake_llm_client_output_is_returned_without_fence() -> None:
    """FakeLLMClient の決定論的出力（フェンスなし）はそのまま返る。"""
    llm = FakeLLMClient()
    optimizer = OriginalGeoOptimizer(method="statistics_addition", llm=llm)
    document = _make_document()
    context = _make_context()

    result = optimizer.optimize(document, context)

    assert result.text.startswith("[fake:test-model:1] ")
    assert result.source_id == document.source_id


@pytest.mark.parametrize("method", GEO_METHOD_PROMPT_NAMES)
def test_method_uses_vendored_prompt_with_document_summary(method: str) -> None:
    """9 手法のプロンプトが vendored ファイルから読み込まれ {summary} が埋まる。"""
    llm = _RecordingLLMClient("Optimized body.")
    optimizer = OriginalGeoOptimizer(method=method, llm=llm)
    document = _make_document("SYNTHETIC DOCUMENT BODY 123")

    result = optimizer.optimize(document, _make_context())

    assert len(llm.calls) == 1
    sent_prompt = llm.calls[0]["prompt"]
    template = (GEO_METHODS_DIR / f"{method}.txt").read_text(encoding="utf-8")
    expected_from_file = template.format(summary=document.text)
    if method not in UNSTRIPPED_METHODS:
        expected_from_file = expected_from_file.strip()
    assert sent_prompt == expected_from_file
    assert sent_prompt == _render_upstream_user_prompt(
        UPSTREAM_FUNCTION_BY_METHOD[method], document.text
    )
    assert document.text in sent_prompt
    assert "{summary}" not in sent_prompt
    assert optimizer.name == f"original_geo_{method}"
    assert result == Document(text="Optimized body.", source_id=document.source_id)


def test_keyword_stuffing_matches_upstream_seo_optimize_mine2_prompt() -> None:
    """seo_optimize_mine2（method keyword_stuffing）で上流と同じプロンプトが使われる。"""
    document = _make_document("SYNTHETIC SEO SOURCE BODY")
    llm = _RecordingLLMClient("Optimized body.")
    optimizer = OriginalGeoOptimizer(method="keyword_stuffing", llm=llm)

    optimizer.optimize(document, _make_context())

    sent_prompt = llm.calls[0]["prompt"]
    expected = _render_upstream_user_prompt("seo_optimize_mine2", document.text)
    assert sent_prompt == expected
    assert (
        sent_prompt
        == load_geo_method_prompt("keyword_stuffing").format(summary=document.text).strip()
    )
    assert document.text in sent_prompt


def test_llm_call_receives_system_prompt_and_upstream_parameters() -> None:
    """system プロンプト・model・temperature・n・max_tokens が complete に渡る。"""
    llm = _RecordingLLMClient("Optimized body.")
    optimizer = OriginalGeoOptimizer(method="technical_terms", llm=llm)
    document = _make_document()
    context = _make_context(model="test-model-x", temperature=0.3, seed=7)

    optimizer.optimize(document, context)

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["system"] == load_geo_method_system_prompt()
    assert call["model"] == "test-model-x"
    assert call["temperature"] == 0.3
    assert call["n"] == 1
    assert call["max_tokens"] == 3192


def test_nine_original_geo_optimizers_are_registered() -> None:
    """list_optimizers() に identity と original_geo_* 9 件が含まれる。"""
    names = list_optimizers()
    expected = {f"original_geo_{method}" for method in GEO_METHOD_PROMPT_NAMES}

    assert "identity" in names
    assert expected <= set(names)
    assert len([name for name in names if name.startswith("original_geo_")]) == 9


@pytest.mark.parametrize("method", GEO_METHOD_PROMPT_NAMES)
def test_get_optimizer_creates_original_geo_with_llm(method: str) -> None:
    """get_optimizer で llm を渡して original_geo_<method> を生成できる。"""
    llm = _RecordingLLMClient("Optimized body.")
    optimizer = get_optimizer(f"original_geo_{method}", llm=llm)

    assert isinstance(optimizer, OriginalGeoOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == f"original_geo_{method}"
    document = _make_document()
    result = optimizer.optimize(document, _make_context())
    assert result == Document(text="Optimized body.", source_id=document.source_id)


def test_unknown_method_raises_value_error_with_available_methods() -> None:
    """未知名の method は ValueError になり、利用可能な手法名一覧を含む。"""
    with pytest.raises(ValueError) as exc_info:
        OriginalGeoOptimizer(method="unknown", llm=_RecordingLLMClient())

    message = str(exc_info.value)
    assert "unknown" in message
    for method in GEO_METHOD_PROMPT_NAMES:
        assert method in message
