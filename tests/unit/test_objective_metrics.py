"""Tests for the paper-faithful objective metrics (T4-4).

Every test runs with sockets blocked. The fixture is synthetic, following the
data rule in ``docs/implementation-plan.md`` Section 7.2. ``legacy_upstream``
tests call the vendored upstream parser and therefore rely on the local nltk
``punkt_tab`` English data, matching ``tests/unit/test_upstream_metrics.py``.
"""

from __future__ import annotations

import math
import socket
from typing import Any

import pytest

from benchmarks.metrics import pawc, word_count_impression

# |S| = 4, sum |s| = 38 with nltk.word_tokenize (sentence token counts
# 8, 11, 7, 12). Sentence 4 ``[1, 2, 3]`` is three valid citations under the
# corrected E9 extractor.
FIXTURE_A = (
    "Alpha beta gamma delta[1]. Epsilon zeta eta theta[2][3]. "
    "Iota kappa lambda[1].\n\nMu nu xi omicron[1, 2, 3]."
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def test_word_count_impression_matches_paper_equation() -> None:
    """論文式 (2) の値を fixture A で固定する。"""
    result = word_count_impression(FIXTURE_A, n_sources=5)

    assert result == [0.5, 0.25, 0.25, 0.0, 0.0]


def test_pawc_matches_paper_equation() -> None:
    """論文式 (3) の値を fixture A で固定する。"""
    result = pawc(FIXTURE_A, n_sources=5)

    assert result == [
        0.37197844286717086,
        0.16244396099623123,
        0.16244396099623123,
        0.0,
        0.0,
    ]


def test_legacy_upstream_mode_returns_upstream_values() -> None:
    """legacy_upstream は上流の値をそのまま返し、論文式と異なる。"""
    paper_wc = word_count_impression(FIXTURE_A, n_sources=5)
    paper_pawc = pawc(FIXTURE_A, n_sources=5)

    legacy_wc = word_count_impression(FIXTURE_A, n_sources=5, mode="legacy_upstream")
    legacy_pawc = pawc(FIXTURE_A, n_sources=5, mode="legacy_upstream")

    assert legacy_wc == [
        0.6363636363636364,
        0.18181818181818182,
        0.18181818181818182,
        0.0,
        0.0,
    ]
    assert legacy_pawc == [
        0.6590534330210551,
        0.1704732834894724,
        0.1704732834894724,
        0.0,
        0.0,
    ]
    # 上流値と論文準拠値が同じにならないことを明示的に固定する。
    assert legacy_wc != paper_wc
    assert legacy_pawc != paper_pawc


def test_no_citations_returns_all_zeros_in_paper_mode() -> None:
    """引用なしの応答は一様分布にせず、論文準拠モードでは全 0 を返す。"""
    text = "Alpha beta gamma delta. Epsilon zeta eta theta."

    assert word_count_impression(text, n_sources=5) == [0.0, 0.0, 0.0, 0.0, 0.0]
    assert pawc(text, n_sources=5) == [0.0, 0.0, 0.0, 0.0, 0.0]
    # 上流挙動の記録（正しさの主張ではない）: legacy は一様分布を返す。
    assert pawc(text, n_sources=5, mode="legacy_upstream") == [0.2] * 5


def test_single_sentence_answer_has_no_positional_decay() -> None:
    """1 文だけの応答は |S|=1・pos=0 なので e^0 = 1 で減衰しない。"""
    text = "Alpha beta gamma[1]."

    assert word_count_impression(text, n_sources=3) == [1.0, 0.0, 0.0]
    assert pawc(text, n_sources=3) == [1.0, 0.0, 0.0]


def test_multi_source_sentence_splits_weight_equally() -> None:
    """複数文書を同時に引用する文は語数を有効引用数で等分する。"""
    single_text = "Alpha beta gamma[1]."
    multi_text = "Alpha beta gamma[1][2]."

    assert word_count_impression(single_text, n_sources=3) == [1.0, 0.0, 0.0]
    assert word_count_impression(multi_text, n_sources=3) == [0.5, 0.5, 0.0]
    assert pawc(multi_text, n_sources=3) == [0.5, 0.5, 0.0]


def test_pos_index_base_one_starts_position_index_at_one() -> None:
    """pos_index_base=1 で指数の分子が 1 始まりになる。"""
    default = pawc(FIXTURE_A, n_sources=5)
    one_based = pawc(FIXTURE_A, n_sources=5, pos_index_base=1)

    assert one_based == [
        0.2896971025906345,
        0.1265114840290856,
        0.1265114840290856,
        0.0,
        0.0,
    ]
    assert one_based != default

    single_sentence = pawc(
        "Alpha beta gamma[1].",
        n_sources=3,
        pos_index_base=1,
    )
    assert single_sentence == pytest.approx([math.exp(-1), 0.0, 0.0])


def test_word_count_definition_switches_between_all_tokens_and_length_ge_3() -> None:
    """全トークン数（既定）と長さ 3 以上のトークンのみで値が変わる。"""
    default_wc = word_count_impression(FIXTURE_A, n_sources=5)
    length_ge_3_wc = word_count_impression(
        FIXTURE_A,
        n_sources=5,
        word_count_definition="length_ge_3",
    )
    assert length_ge_3_wc == [
        0.611111111111111,
        0.19444444444444445,
        0.19444444444444445,
        0.0,
        0.0,
    ]
    assert length_ge_3_wc != default_wc

    default_pawc = pawc(FIXTURE_A, n_sources=5)
    length_ge_3_pawc = pawc(
        FIXTURE_A,
        n_sources=5,
        word_count_definition="length_ge_3",
    )
    assert length_ge_3_pawc == [
        0.4980872913931866,
        0.14292142364359567,
        0.14292142364359567,
        0.0,
        0.0,
    ]
    assert length_ge_3_pawc != default_pawc


def test_invalid_options_raise_value_error() -> None:
    """不正なオプションは ValueError にする。"""
    with pytest.raises(ValueError, match="n_sources"):
        word_count_impression(FIXTURE_A, n_sources=-1)
    with pytest.raises(ValueError, match="mode"):
        word_count_impression(FIXTURE_A, mode="unknown")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="pos_index_base"):
        pawc(FIXTURE_A, pos_index_base=2)
    with pytest.raises(ValueError, match="word_count_definition"):
        pawc(FIXTURE_A, word_count_definition="unknown")  # type: ignore[arg-type]
