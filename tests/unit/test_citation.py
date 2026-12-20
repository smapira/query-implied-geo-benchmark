"""Tests for corrected citation extraction (T4-3).

Every test runs with sockets blocked. The corrected extractor is rule-based
and does not depend on nltk data. The legacy comparison tests call the vendored
upstream ``extract_citations_new`` through ``extract_citations_legacy`` and
therefore rely on the local nltk ``punkt_tab`` English data, matching the
existing ``tests/unit/test_upstream_metrics.py``.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from benchmarks.evaluators.citation import (
    SentenceCitation,
    extract_citations,
    extract_citations_legacy,
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _legacy_sentence_citations(text: str) -> list[list[int]]:
    return [sentence[2] for paragraph in extract_citations_legacy(text) for sentence in paragraph]


def test_extract_citations_splits_sentences_and_recognizes_multi_brackets() -> None:
    """文 1 に `[1]`、文 2 に `[2, 3]` を抽出する。"""
    sentences = extract_citations("Alpha beta gamma[1]. Delta epsilon[2][3].")

    assert len(sentences) == 2
    assert all(isinstance(sentence, SentenceCitation) for sentence in sentences)
    assert [sentence.index for sentence in sentences] == [0, 1]
    assert [sentence.text for sentence in sentences] == [
        "Alpha beta gamma[1].",
        "Delta epsilon[2][3].",
    ]
    assert [sentence.citations for sentence in sentences] == [(1,), (2, 3)]
    assert [sentence.invalid_citations for sentence in sentences] == [(), ()]


def test_uncited_answer_has_empty_citation_tuples() -> None:
    """引用なしの応答では引用番号が空になる。"""
    sentences = extract_citations("Alpha beta gamma. Delta epsilon.")

    assert len(sentences) == 2
    assert [sentence.citations for sentence in sentences] == [(), ()]
    assert [sentence.invalid_citations for sentence in sentences] == [(), ()]
    assert extract_citations("") == ()
    assert extract_citations(" \n\n ") == ()


def test_bracket_comma_form_is_recognized_by_corrected_but_not_legacy() -> None:
    """`[1, 2, 3]` 形式は修正版で認識し、レガシー版では `[]` になる。"""
    text = "Alpha beta gamma delta[1, 2, 3]."

    sentences = extract_citations(text)
    legacy = _legacy_sentence_citations(text)

    assert len(sentences) == 1
    assert sentences[0].citations == (1, 2, 3)
    assert legacy == [[]]


def test_zero_citation_is_recorded_invalid_and_ignored() -> None:
    """`[0]` は常に不正引用として記録し評価対象から無視する。"""
    sentences = extract_citations("Alpha beta gamma delta[0].")

    assert len(sentences) == 1
    assert sentences[0].citations == ()
    assert sentences[0].invalid_citations == (0,)
    # レガシー版は 0 をそのまま返す（上流指標では末尾文書に加算される B7）。
    assert _legacy_sentence_citations("Alpha beta gamma delta[0].") == [[0]]


def test_out_of_range_citation_is_invalid_with_n_sources() -> None:
    """n=5 の `[7]` は無視し `invalid_citations` に記録する。"""
    text = "Alpha beta gamma delta[7]."
    bounded = extract_citations(text, n_sources=5)

    assert len(bounded) == 1
    assert bounded[0].citations == ()
    assert bounded[0].invalid_citations == (7,)

    # n_sources を指定しない場合は上限が無いので有効な引用番号になる。
    unbounded = extract_citations(text)
    assert unbounded[0].citations == (7,)
    assert unbounded[0].invalid_citations == ()

    # 境界: [5] は n=5 で有効。
    boundary = extract_citations("Alpha beta gamma delta[5].", n_sources=5)
    assert boundary[0].citations == (5,)


def test_same_document_cited_in_three_sentences_records_every_occurrence() -> None:
    """同一文書が 3 文で引用された場合、3 文分すべてを記録する。"""
    sentences = extract_citations("Alpha[1]. Beta[1]. Gamma[1].")

    assert [sentence.index for sentence in sentences] == [0, 1, 2]
    assert [sentence.citations for sentence in sentences] == [(1,), (1,), (1,)]
    occurrences = [number for sentence in sentences for number in sentence.citations]
    assert occurrences == [1, 1, 1]


def test_sentence_indices_and_order_are_preserved_for_different_positions() -> None:
    """引用位置が異なる 2 応答で文 index が保持され、順序が保存される。"""
    early = extract_citations("Alpha[1]. Beta. Gamma.")
    late = extract_citations("Alpha. Beta. Gamma[1].")

    assert [sentence.index for sentence in early] == [0, 1, 2]
    assert [sentence.index for sentence in late] == [0, 1, 2]
    assert [sentence.text for sentence in early] == ["Alpha[1].", "Beta.", "Gamma."]
    assert [sentence.text for sentence in late] == ["Alpha.", "Beta.", "Gamma[1]."]
    assert [sentence.citations for sentence in early] == [(1,), (), ()]
    assert [sentence.citations for sentence in late] == [(), (), (1,)]


def test_fullwidth_brackets_are_not_recognized() -> None:
    """全角括弧 `【1】` は認識しない（既知の制限）。"""
    sentences = extract_citations("Alpha beta gamma【1】.")

    assert len(sentences) == 1
    assert sentences[0].citations == ()
    assert sentences[0].invalid_citations == ()


def test_supported_forms_match_legacy_citations() -> None:
    """対応形式ではレガシー版と同じ文ごとの引用番号になる。"""
    text = "Alpha beta gamma[1]. Delta epsilon[2][3]."

    corrected = [list(sentence.citations) for sentence in extract_citations(text)]

    assert corrected == [[1], [2, 3]]
    assert _legacy_sentence_citations(text) == corrected


def test_mixed_valid_and_invalid_numbers_are_separated() -> None:
    """同一括弧内の有効・不正番号を分けて記録する。"""
    sentences = extract_citations("Alpha beta[0, 2, 9].", n_sources=5)

    assert sentences[0].citations == (2,)
    assert sentences[0].invalid_citations == (0, 9)


def test_paragraphs_keep_global_sentence_indices() -> None:
    """空行で区切られた段落をまたいで文 index が連続する。"""
    sentences = extract_citations("Alpha[1].\n\nBeta cites[2]. Gamma.\n\nDelta[1].")

    assert [sentence.index for sentence in sentences] == [0, 1, 2, 3]
    assert [sentence.text for sentence in sentences] == [
        "Alpha[1].",
        "Beta cites[2].",
        "Gamma.",
        "Delta[1].",
    ]
    assert [sentence.citations for sentence in sentences] == [(1,), (2,), (), (1,)]


def test_duplicate_citations_are_preserved_in_order() -> None:
    """同じ文内の重複引用番号も出現順に保持する。"""
    sentences = extract_citations("Alpha[2][1][2].")

    assert sentences[0].citations == (2, 1, 2)


def test_negative_n_sources_raises_value_error() -> None:
    """負の n_sources は ValueError にする。"""
    with pytest.raises(ValueError, match="n_sources"):
        extract_citations("Alpha[1].", n_sources=-1)
