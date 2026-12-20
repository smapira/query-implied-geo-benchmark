"""Tests for Citation Rate (T4-8).

Every test runs with sockets blocked and uses synthetic answer texts only.
"""

from __future__ import annotations

import socket
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from benchmarks.evaluators.answer_generator import GeneratedAnswer
from benchmarks.metrics import CitationRateResult, citation_rate


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_answers(
    texts: list[str],
    *,
    item_id: str = "test:0",
    target_index: int = 2,
) -> list[GeneratedAnswer]:
    return [
        GeneratedAnswer(
            item_id=item_id,
            target_index=target_index,
            answer_index=index,
            text=text,
            model="stub-model",
            provider="stub",
        )
        for index, text in enumerate(texts)
    ]


@pytest.mark.parametrize("use_generated_answers", [False, True])
def test_citation_rate_is_proportional_over_five_answers(use_generated_answers: bool) -> None:
    """5 本中 3 本で対象文書が引用されていれば 0.6。"""
    texts = [
        "Alpha cites source three[3].",
        "Beta cites source two[2].",
        "Gamma cites source three[3] and one[1].",
        "Delta has no citation.",
        "Epsilon cites source three[3].",
    ]
    answers: list[GeneratedAnswer] | list[str] = (
        _make_answers(texts, target_index=2) if use_generated_answers else texts
    )

    result = citation_rate(answers, target_index=2, n_sources=5)

    assert result == CitationRateResult(rate=0.6, cited=3, total=5, skipped=False)


def test_generated_answers_infer_target_index_when_omitted() -> None:
    """GeneratedAnswer を渡すと target_index を省略できる。"""
    answers = _make_answers(
        ["Cites target[3].", "Cites other[1]."],
        item_id="test:988",
        target_index=2,
    )

    result = citation_rate(answers, n_sources=5)

    assert result == CitationRateResult(rate=0.5, cited=1, total=2, skipped=False)


def test_citation_rate_is_zero_when_target_is_never_cited() -> None:
    """どの回答でも対象文書が引用されていなければ 0.0。"""
    answers = ["Alpha cites one[1].", "Beta cites two[2].", "Gamma has no citation."]

    result = citation_rate(answers, target_index=4, n_sources=5)

    assert result == CitationRateResult(rate=0.0, cited=0, total=3, skipped=False)


def test_citation_rate_is_one_when_all_answers_cite_target() -> None:
    """5 本すべてで対象文書が引用されていれば 1.0。"""
    answers = [f"Answer {index} cites target[2]." for index in range(5)]

    result = citation_rate(answers, target_index=1, n_sources=5)

    assert result == CitationRateResult(rate=1.0, cited=5, total=5, skipped=False)


def test_invalid_citations_only_do_not_count_as_cited() -> None:
    """不正番号 `[0]`・`[7]` のみの回答は引用されていない扱いになる。"""
    answers = [
        "Zero only[0].",
        "Out of range only[7].",
        "Another out of range[9].",
    ]

    result = citation_rate(answers, target_index=4, n_sources=5)

    assert result == CitationRateResult(rate=0.0, cited=0, total=3, skipped=False)


@pytest.mark.parametrize("target_index", [0, 1, 2])
def test_three_source_item_target_index_maps_to_one_based_citation(target_index: int) -> None:
    """3 文書の行（test:988 相当）で target_index 0〜2 を正しく判定する。"""
    target_citation = target_index + 1
    other_citation = (target_index + 1) % 3 + 1
    citing = _make_answers(
        [f"Answer {index} cites[{target_citation}]." for index in range(3)],
        item_id="test:988",
        target_index=target_index,
    )
    not_citing = _make_answers(
        [f"Answer {index} cites[{other_citation}]." for index in range(3)],
        item_id="test:988",
        target_index=target_index,
    )

    citing_result = citation_rate(citing, n_sources=3)
    other_result = citation_rate(not_citing, n_sources=3)

    assert citing_result == CitationRateResult(rate=1.0, cited=3, total=3, skipped=False)
    assert other_result == CitationRateResult(rate=0.0, cited=0, total=3, skipped=False)


def test_empty_answers_are_skipped_without_zero_division() -> None:
    """回答が空なら 0 除算せず skipped として記録する。"""
    result = citation_rate([], target_index=0, n_sources=5)

    assert result == CitationRateResult(rate=0.0, cited=0, total=0, skipped=True)
    assert citation_rate([]) == CitationRateResult(rate=0.0, cited=0, total=0, skipped=True)


def test_empty_answer_text_counts_in_denominator() -> None:
    """空文字列の回答は未引用の 1 本として分母に数える。"""
    result = citation_rate(["[1].", ""], target_index=0, n_sources=5)

    assert result == CitationRateResult(rate=0.5, cited=1, total=2, skipped=False)


def test_result_is_frozen_dataclass() -> None:
    """CitationRateResult は不変である。"""
    result = citation_rate([], target_index=0)

    with pytest.raises(FrozenInstanceError):
        result.rate = 1.0  # type: ignore[misc]


def test_conflicting_target_index_raises_value_error() -> None:
    """明示 target_index と GeneratedAnswer.target_index の不一致はエラー。"""
    answers = _make_answers(["Cites[1]."], target_index=0)

    with pytest.raises(ValueError, match="target_index"):
        citation_rate(answers, target_index=1, n_sources=3)


def test_out_of_range_target_index_raises_value_error() -> None:
    """n_sources の範囲外の target_index は ValueError。"""
    with pytest.raises(ValueError, match="target_index"):
        citation_rate(["Cites[4]."], target_index=3, n_sources=3)
    with pytest.raises(ValueError, match="target_index"):
        citation_rate(["Cites[1]."], target_index=-1)


def test_plain_text_answers_require_target_index() -> None:
    """テキストのみの回答で target_index が無ければ ValueError。"""
    with pytest.raises(ValueError, match="target_index"):
        citation_rate(["Cites[1]."])


def test_unknown_answer_type_raises_type_error() -> None:
    """GeneratedAnswer でも str でもない要素は TypeError。"""
    with pytest.raises(TypeError):
        citation_rate([123], target_index=0)  # type: ignore[list-item]
