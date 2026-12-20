"""Tests for the vendored upstream prompt assets (T2-3)."""

from __future__ import annotations

import hashlib
import string
from pathlib import Path

import pytest

from qigeo.adapters.upstream_prompts import (
    GEO_METHOD_PROMPT_NAMES,
    GEVAL_PROMPT_NAMES,
    load_answer_prompt,
    load_geo_method_prompt,
    load_geo_method_system_prompt,
    load_geval_prompt,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GEOPTIM_DIR = REPO_ROOT / "third_party" / "geo_optim"
GEO_METHODS_DIR = GEOPTIM_DIR / "prompts" / "geo_methods"
GEVAL_DIR = GEOPTIM_DIR / "prompts" / "geval"
ANSWER_PROMPT_PATH = GEOPTIM_DIR / "prompts" / "answer_prompt.txt"
GEO_METHOD_SYSTEM_PROMPT_PATH = GEOPTIM_DIR / "prompts" / "geo_methods_system_prompt.txt"
REFERENCE_GEO_FUNCTIONS = GEOPTIM_DIR / "reference" / "geo_functions.py"

EXPECTED_GEO_METHODS = (
    "fluency_optimization",
    "unique_words",
    "authoritative",
    "quotation_addition",
    "cite_sources",
    "easy_to_understand",
    "technical_terms",
    "statistics_addition",
    "keyword_stuffing",
)

# Expected values from docs/upstream-audit.md section 18.1.
EXPECTED_GEVAL_SHA256 = {
    "diversity_detailed": "9f7c664ef92919ff1eb3a9e45962344b2748e8e1c6b1245b2ddd92a2992bac51",
    "follow_detailed": "91010d2ab645de7b3027035084c58f0d545345cb5254193ac70fdde0c66b14eb",
    "influence_detailed": "e58e0ed8cf12a97fda4e5b7d119682615e6229f8d6bd082edb745dd680ea53fb",
    "relevance_detailed": "c8ad9b0d906fd04ab1f35f33fac93eed07547f0b99d899a60f826e3452ce7dbe",
    "subjcount_detailed": "15914f0653a1e9628cd753d9bbe65a094427e06e6deed3979de86875054aa5a6",
    "subjpos_detailed": "bc60ddb54c62f185a66b4a06afe0ce91ed0043a1daf53a6a04f350127c4b4d60",
    "uniqueness_detailed": "d811eae1d099c4e002d47a3640adc876cbefb1bbea3be13a7b4ce3dc99208228",
}

EXPECTED_REFERENCE_SHA256 = {
    "reference/geo_functions.py": (
        "215917e99aa5c30669168130e67a8cfc4bc2200708a04b3cf5d6247d39a83811"
    ),
    "reference/generative_le.py": (
        "1a2a1c6654934e8d4fe64da016f753f506533d483831396df89bc042b230a601"
    ),
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_geo_method_prompts_exist_and_have_single_summary_placeholder() -> None:
    """9 手法のプロンプトが存在し、それぞれに {summary} が 1 回だけ含まれる。"""
    assert GEO_METHOD_PROMPT_NAMES == EXPECTED_GEO_METHODS
    files = sorted(path.name for path in GEO_METHODS_DIR.glob("*.txt"))
    assert files == sorted(f"{name}.txt" for name in EXPECTED_GEO_METHODS)
    for name in EXPECTED_GEO_METHODS:
        prompt = (GEO_METHODS_DIR / f"{name}.txt").read_text(encoding="utf-8")
        assert prompt.count("{summary}") == 1, name
        assert load_geo_method_prompt(name) == prompt


def test_geo_method_prompts_are_verbatim_substrings_of_upstream_source() -> None:
    """抽出ミスがない: 各プロンプト全文が上流 reference/geo_functions.py に存在する。"""
    upstream_source = REFERENCE_GEO_FUNCTIONS.read_text(encoding="utf-8")
    for name in EXPECTED_GEO_METHODS:
        prompt = (GEO_METHODS_DIR / f"{name}.txt").read_text(encoding="utf-8")
        assert prompt
        assert prompt in upstream_source, name


def test_geo_method_system_prompt_is_verbatim_substring_of_upstream_source() -> None:
    """COMMON_SYSTEM_PROMPT の抽出ファイルが上流ソースの部分文字列と一致する。"""
    upstream_source = REFERENCE_GEO_FUNCTIONS.read_text(encoding="utf-8")
    prompt = load_geo_method_system_prompt()

    assert prompt
    assert prompt == GEO_METHOD_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
    assert prompt in upstream_source
    assert prompt.startswith("You are an expert ml researcher")
    assert prompt.strip().endswith("Language Engine.")


def test_geval_prompts_match_upstream_sha256() -> None:
    """7 観点の G-Eval プロンプトが上流とバイト一致（SHA-256 比較）。"""
    assert GEVAL_PROMPT_NAMES == tuple(EXPECTED_GEVAL_SHA256)
    files = sorted(path.name for path in GEVAL_DIR.glob("*.txt"))
    assert files == sorted(f"{name}.txt" for name in EXPECTED_GEVAL_SHA256)
    for name, expected in EXPECTED_GEVAL_SHA256.items():
        path = GEVAL_DIR / f"{name}.txt"
        assert _sha256(path) == expected, name
        assert load_geval_prompt(name) == path.read_text(encoding="utf-8")


def test_answer_prompt_has_query_and_source_text_placeholders() -> None:
    """answer_prompt.txt は {query} と {source_text} の 2 プレースホルダを持つ。"""
    prompt = load_answer_prompt()
    assert prompt == ANSWER_PROMPT_PATH.read_text(encoding="utf-8")
    fields = [field for _, field, _, _ in string.Formatter().parse(prompt) if field is not None]
    assert fields == ["query", "source_text"]
    formatted = prompt.format(query="What is tested?", source_text="### Source 1:\nText")
    assert "What is tested?" in formatted
    assert "### Source 1:\nText" in formatted


def test_unknown_geo_method_prompt_raises_key_error_with_available_names() -> None:
    """未知名は KeyError になり、メッセージに利用可能な手法名の一覧を含む。"""
    with pytest.raises(KeyError) as exc_info:
        load_geo_method_prompt("unknown")
    message = exc_info.value.args[0]
    assert "unknown" in message
    for name in EXPECTED_GEO_METHODS:
        assert name in message


def test_unknown_geval_prompt_raises_key_error_with_available_names() -> None:
    """未知名は KeyError になり、メッセージに利用可能な G-Eval 観点名の一覧を含む。"""
    with pytest.raises(KeyError) as exc_info:
        load_geval_prompt("unknown")
    message = exc_info.value.args[0]
    assert "unknown" in message
    for name in EXPECTED_GEVAL_SHA256:
        assert name in message


@pytest.mark.parametrize(("relative_path", "expected"), sorted(EXPECTED_REFERENCE_SHA256.items()))
def test_reference_copies_match_upstream_sha256(relative_path: str, expected: str) -> None:
    """参照コピーが上流（audit §18.1 の SHA-256）とバイト一致する。"""
    assert _sha256(GEOPTIM_DIR / relative_path) == expected


def test_prompt_loaders_are_independent_of_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """プロンプト読み込みが CWD に依存しない。"""
    monkeypatch.chdir(tmp_path)
    assert load_answer_prompt()
    assert load_geo_method_system_prompt()
    for name in GEO_METHOD_PROMPT_NAMES:
        assert load_geo_method_prompt(name)
    for name in GEVAL_PROMPT_NAMES:
        assert load_geval_prompt(name)
