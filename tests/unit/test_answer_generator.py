"""Tests for answer generation over the fixed source pool (T4-2).

Every test runs with sockets blocked and uses synthetic items and Fake LLM
clients so no GEO-Bench data or network access is needed.
"""

from __future__ import annotations

import ast
import socket
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from benchmarks.datasets.geobench import BenchItem, Source
from benchmarks.evaluators import answer_generator
from benchmarks.evaluators.answer_generator import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TEMPERATURE,
    GeneratedAnswer,
    build_answer_prompt,
    generate_answers,
)
from qigeo.adapters.upstream_prompts import load_answer_prompt
from qigeo.llm import FakeLLMClient, LLMResponse, Usage

SEARCH_LIBRARIES = {"requests", "trafilatura", "readabilipy", "bs4"}


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_item(
    *,
    item_id: str = "test:0",
    query: str = "What is query-implied GEO?",
    source_count: int = 5,
    target_index: int = 2,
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


class _StubLLMClient:
    """LLM client that records calls and returns fixed texts."""

    provider = "stub"

    def __init__(self, texts: tuple[str, ...]) -> None:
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
            texts=self._texts,
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )


class _ImportCollector(ast.NodeVisitor):
    """Collect root module names from every import statement in a source file."""

    def __init__(self) -> None:
        self.modules: set[str] = set()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.modules.add(alias.name.split(".", 1)[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module is not None and node.level == 0:
            self.modules.add(node.module.split(".", 1)[0])


def test_build_answer_prompt_fills_query_and_five_sources() -> None:
    """5 文書の item で ### Source 1:〜5: が各 1 回現れ、query が埋まる。"""
    item = _make_item(query="Which synthetic sports are famous?", source_count=5)

    prompt = build_answer_prompt(item)

    assert item.query in prompt
    assert "{query}" not in prompt
    assert "{source_text}" not in prompt
    for index in range(1, 6):
        assert prompt.count(f"### Source {index}:") == 1, index
    assert "### Source 6:" not in prompt
    for source in item.sources:
        assert source.cleaned_text in prompt
        assert source.raw_text not in prompt
    expected_source_text = "\n\n".join(
        f"### Source {index}:\n{source.cleaned_text}\n\n\n"
        for index, source in enumerate(item.sources, start=1)
    )
    assert prompt == load_answer_prompt().format(
        query=item.query,
        source_text=expected_source_text,
    )


def test_build_answer_prompt_stops_at_three_sources() -> None:
    """3 文書の item（test:988 相当）では Source 1〜3 のみで Source 4 は現れない。"""
    item = _make_item(item_id="test:988", source_count=3, target_index=2)

    prompt = build_answer_prompt(item)

    for index in range(1, 4):
        assert prompt.count(f"### Source {index}:") == 1, index
    assert "### Source 4:" not in prompt
    assert "### Source 5:" not in prompt
    for source in item.sources:
        assert source.cleaned_text in prompt


def test_generate_answers_returns_five_answers_with_fake_client() -> None:
    """n=5 で generate_answers を呼ぶと 5 本の回答が返る。"""
    item = _make_item()

    answers = generate_answers(item, llm=FakeLLMClient(), model="fake-test-model", n=5)

    assert len(answers) == 5
    assert all(isinstance(answer, GeneratedAnswer) for answer in answers)
    assert [answer.answer_index for answer in answers] == [0, 1, 2, 3, 4]
    assert len({answer.text for answer in answers}) == 5
    assert all(answer.model == "fake-test-model" for answer in answers)
    assert all(answer.provider == "fake" for answer in answers)


def test_generated_answers_keep_item_id_and_target_index() -> None:
    """回答が元の item_id と target_index を保持し、frozen である。"""
    item = _make_item(item_id="test:988", source_count=3, target_index=2)

    answers = generate_answers(item, llm=FakeLLMClient(), model="fake-test-model", n=3)

    assert len(answers) == 3
    assert all(answer.item_id == "test:988" for answer in answers)
    assert all(answer.target_index == 2 for answer in answers)
    with pytest.raises(FrozenInstanceError):
        answers[0].text = "changed"  # type: ignore[misc]


def test_answer_generator_does_not_import_search_libraries() -> None:
    """モジュールが requests / trafilatura / readabilipy / bs4 を import しない。"""
    module_path = Path(answer_generator.__file__)
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    collector = _ImportCollector()
    collector.visit(tree)

    assert collector.modules & SEARCH_LIBRARIES == set()
    assert {"benchmarks", "qigeo"} <= collector.modules


def test_uncited_answers_are_preserved_verbatim() -> None:
    """LLM が引用なしの回答を返してもそのまま保持する。"""
    item = _make_item(query="What is the capital of France?")
    uncited = (
        "Paris is the capital of France.",
        "France's capital city is Paris.",
    )
    client = _StubLLMClient(uncited)

    answers = generate_answers(item, llm=client, model="stub-model", n=2)

    assert [answer.text for answer in answers] == list(uncited)
    assert all("[" not in answer.text for answer in answers)
    assert client.calls == [
        {
            "prompt": build_answer_prompt(item),
            "system": None,
            "model": "stub-model",
            "temperature": DEFAULT_TEMPERATURE,
            "n": 2,
            "max_tokens": DEFAULT_MAX_TOKENS,
        }
    ]
