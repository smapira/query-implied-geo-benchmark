"""Tests for the unmodified upstream objective metrics (T2-2).

Every behavior fixed here is a record of upstream behavior, not a claim that
the upstream implementation is correct.
"""

from __future__ import annotations

import ast
from pathlib import Path

from qigeo.adapters.upstream_metrics import (
    extract_citations_new,
    impression_wordpos_count_simple,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VENDORED_METRICS = REPO_ROOT / "third_party" / "geo_optim" / "metrics_objective.py"
REFERENCE_UTILS = REPO_ROOT / "third_party" / "geo_optim" / "reference" / "utils.py"

FIXTURE_A = (
    "Alpha beta gamma delta[1]. Epsilon zeta eta theta[2][3]. "
    "Iota kappa lambda[1].\n\nMu nu xi omicron[1, 2, 3]."
)

TARGET_FUNCTIONS = (
    "get_num_words",
    "extract_citations_new",
    "impression_wordpos_count_simple",
    "impression_word_count_simple",
    "impression_pos_count_simple",
    "impression_para_based",
)


def test_wordpos_count_matches_upstream_golden_values() -> None:
    """上流挙動の記録であり、正しさの主張ではない。audit §7.3 のゴールデン値を固定する。"""
    assert impression_wordpos_count_simple(extract_citations_new(FIXTURE_A), 5) == [
        0.6590534330210551,
        0.1704732834894724,
        0.1704732834894724,
        0.0,
        0.0,
    ]


def test_no_citations_returns_uniform_distribution() -> None:
    """上流挙動の記録であり、正しさの主張ではない。引用なし応答は一様分布になる。"""
    parsed = extract_citations_new("Alpha beta gamma delta. Epsilon zeta eta theta.")
    assert impression_wordpos_count_simple(parsed, 5) == [0.2, 0.2, 0.2, 0.2, 0.2]


def test_citation_zero_is_added_to_last_document() -> None:
    """上流挙動の記録であり、正しさの主張ではない。引用番号 0 は末尾要素に加算される。"""
    parsed = extract_citations_new("Alpha beta gamma delta[0].")
    scores = impression_wordpos_count_simple(parsed, 5)
    assert scores[4] == 1.0
    assert scores == [0.0, 0.0, 0.0, 0.0, 1.0]


def test_bracket_comma_citations_are_not_recognized() -> None:
    """上流挙動の記録であり、正しさの主張ではない。`[1, 2, 3]` 形式は引用と認識されない。"""
    parsed = extract_citations_new("Alpha beta gamma delta[1, 2, 3].")
    citations = [sentence[2] for paragraph in parsed for sentence in paragraph]
    assert citations == [[]]


def test_out_of_range_citation_returns_uniform_distribution() -> None:
    """上流挙動の記録であり、正しさの主張ではない。`[7]` (n=5) でも例外にならず一様分布を返す。"""
    parsed = extract_citations_new("Alpha beta gamma delta[7].")
    assert impression_wordpos_count_simple(parsed, 5) == [0.2, 0.2, 0.2, 0.2, 0.2]


def _top_level_functions(path: Path) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def test_function_nodes_match_upstream_reference_ast() -> None:
    """上流挙動の記録であり、正しさの主張ではない。6 関数の AST が参照ファイルと一致する。"""
    vendored = _top_level_functions(VENDORED_METRICS)
    reference = _top_level_functions(REFERENCE_UTILS)
    assert set(vendored) == set(TARGET_FUNCTIONS)
    for name in TARGET_FUNCTIONS:
        assert name in reference
        assert ast.dump(vendored[name]) == ast.dump(reference[name])
