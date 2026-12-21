"""Tests for the reimplemented G-Eval subjective metrics (T4-5).

Every test runs with sockets blocked. LLM clients are local stubs or
``FakeLLMClient`` subclasses, and cache files live under ``tmp_path`` so
nothing is written inside the repository.
"""

from __future__ import annotations

import json
import math
import socket
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from benchmarks.datasets.geobench import BenchItem, Source
from benchmarks.metrics import (
    LogprobUnsupportedError,
    TokenLogprobs,
    average_subjective_score,
    build_geval_prompt,
    expected_score_from_logprobs,
    parse_score,
    score,
    subjective_impression,
)
from qigeo.adapters.upstream_prompts import GEVAL_PROMPT_NAMES, load_geval_prompt
from qigeo.llm import FakeLLMClient, LLMResponse, Usage

EXPECTED_METRICS = {
    "diversity_detailed",
    "follow_detailed",
    "influence_detailed",
    "relevance_detailed",
    "subjcount_detailed",
    "subjpos_detailed",
    "uniqueness_detailed",
}


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_item(query: str = "Which synthetic sport is most popular?") -> BenchItem:
    sources = tuple(
        Source(
            url=f"https://example.invalid/source/{index}",
            raw_text=f"SYNTHETIC RAW {index}",
            cleaned_text=f"SYNTHETIC CLEANED {index}",
        )
        for index in range(5)
    )
    return BenchItem(
        item_id="test:0",
        query=query,
        tags=("synthetic-tag",),
        sources=sources,
        target_index=0,
        dataset_revision="synthetic-revision",
    )


class _FixedFakeLLMClient(FakeLLMClient):
    """FakeLLMClient returning configured replies and recording calls."""

    def __init__(self, replies: str | Sequence[str] = "4") -> None:
        self._replies = [replies] if isinstance(replies, str) else list(replies)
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
        reply = self._replies[min(len(self.calls) - 1, len(self._replies) - 1)]
        return LLMResponse(
            texts=(reply,),
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )


class _LogprobStub:
    """Client stub implementing the optional logprob capability."""

    provider = "logprob-stub"

    def __init__(
        self,
        top_logprobs: Mapping[str, float],
        *,
        parse_reply: str | None = None,
    ) -> None:
        self._top_logprobs = dict(top_logprobs)
        self._parse_reply = parse_reply
        self.parse_calls: list[dict[str, Any]] = []
        self.logprob_calls: list[dict[str, Any]] = []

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
        self.parse_calls.append(
            {
                "prompt": prompt,
                "system": system,
                "model": model,
                "temperature": temperature,
                "n": n,
                "max_tokens": max_tokens,
            }
        )
        if self._parse_reply is None:
            raise AssertionError("complete() must not be called in logprob mode")
        return LLMResponse(
            texts=(self._parse_reply,),
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )

    def complete_with_logprobs(
        self,
        *,
        prompt: str,
        model: str,
        temperature: float,
        max_tokens: int,
        top_logprobs: int,
    ) -> TokenLogprobs:
        self.logprob_calls.append(
            {
                "prompt": prompt,
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "top_logprobs": top_logprobs,
            }
        )
        return TokenLogprobs(top_logprobs=dict(self._top_logprobs))


def test_score_parses_four_from_fake_client() -> None:
    """Fake クライアントが "4" を返すとき score は 4.0 を返す。"""
    item = _make_item()
    answer = "Synthetic answer text."
    client = _FixedFakeLLMClient("4")

    result = score(
        item,
        answer,
        source_index=0,
        metric="relevance_detailed",
        llm=client,
        model="stub-model-a",
    )

    assert result == 4.0
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["prompt"] == build_geval_prompt(
        "relevance_detailed",
        query=item.query,
        answer=answer,
        source_index=0,
    )
    assert call["model"] == "stub-model-a"
    assert call["temperature"] == 0.0
    assert call["n"] == 1
    assert call["max_tokens"] == 64


def test_second_identical_call_is_served_from_cache(tmp_path: Path) -> None:
    """同一入力の 2 回目はキャッシュから返り、LLM 呼び出しは 0 回になる。"""
    cache_path = tmp_path / "subjective_cache.jsonl"
    item = _make_item()
    answer = "Synthetic answer text."
    client = _FixedFakeLLMClient("4")
    kwargs: dict[str, Any] = {
        "source_index": 1,
        "metric": "influence_detailed",
        "model": "cache-model",
        "cache_path": cache_path,
    }

    first = score(item, answer, llm=client, **kwargs)
    second = score(item, answer, llm=client, **kwargs)

    assert first == second == 4.0
    assert len(client.calls) == 1
    lines = [
        json.loads(line) for line in cache_path.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(lines) == 1
    assert lines[0]["score"] == 4.0
    assert lines[0]["request"]["metric"] == "influence_detailed"
    assert lines[0]["request"]["scoring"] == "parse"
    assert lines[0]["request"]["model"] == "cache-model"

    # A new client instance reuses the persisted entry without an LLM call.
    other = _FixedFakeLLMClient("4")
    assert score(item, answer, llm=other, **kwargs) == 4.0
    assert other.calls == []

    # A different model is a different cache entry.
    other_model = _FixedFakeLLMClient("4")
    assert score(item, answer, llm=other_model, **{**kwargs, "model": "other-model"}) == 4.0
    assert len(other_model.calls) == 1


def test_invalid_output_retries_once_then_returns_none() -> None:
    """数値でない出力は 1 回再試行し、それでも失敗なら None で平均から除外。"""
    item = _make_item()
    client = _FixedFakeLLMClient(["not a score", "still not a score", "4"])

    result = score(
        item,
        "Synthetic answer text.",
        source_index=0,
        metric="follow_detailed",
        llm=client,
        model="stub-model",
    )

    assert result is None
    assert len(client.calls) == 2
    assert client.calls[0]["prompt"] == client.calls[1]["prompt"]
    assert average_subjective_score({"follow_detailed": result}) is None
    assert (
        average_subjective_score(
            {
                "follow_detailed": result,
                "relevance_detailed": 4.0,
                "influence_detailed": 2.0,
            }
        )
        == 3.0
    )


def test_invalid_then_valid_output_returns_retry_score() -> None:
    """1 回目が不正でも 2 回目が 1〜5 の数値ならその値を返す。"""
    client = _FixedFakeLLMClient(["I cannot rate this.", "3"])

    result = score(
        _make_item(),
        "Synthetic answer text.",
        source_index=0,
        metric="uniqueness_detailed",
        llm=client,
        model="stub-model",
    )

    assert result == 3.0
    assert len(client.calls) == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("4", 4.0),
        (" 4.0\n", 4.0),
        ("Score: 2", 2.0),
        ("2.5", 2.5),
        ("3/5", 3.0),
        ("1", 1.0),
        ("5", 5.0),
        ("- Relevance for Source [1]: 4", 4.0),
        ("- Uniqueness for Source [4]: 3", 3.0),
        ("- Diversity for Source [1]: 5", 5.0),
        ("- Follow-Up Likelihood for Source [1]: 2", 2.0),
        ("- Influence for Source [1]:", None),
        ("- Subjective Count/Rememberance for Source [1]: ", None),
        ("- Follow-Up Likelihood for Source", None),
        ("no number here", None),
        ("6", None),
        ("0.5", None),
        ("-1", None),
        ("", None),
    ],
)
def test_parse_score_accepts_only_one_to_five(text: str, expected: float | None) -> None:
    """parse_score は 1〜5 の数値だけを受け付け、範囲外や非数値は None。"""
    assert parse_score(text) == expected


def test_subjective_impression_uses_all_seven_geval_prompts() -> None:
    """7 観点すべての G-Eval プロンプトが使われる。"""
    item = _make_item(query="Which synthetic sport is most popular?")
    answer = "Synthetic answer citing sources [1] and [2]."
    client = _FixedFakeLLMClient("4")

    scores = subjective_impression(
        item,
        answer,
        source_index=0,
        llm=client,
        model="stub-model",
    )

    assert list(GEVAL_PROMPT_NAMES) and set(GEVAL_PROMPT_NAMES) == EXPECTED_METRICS
    assert list(scores) == list(GEVAL_PROMPT_NAMES)
    assert set(scores) == EXPECTED_METRICS
    assert all(value == 4.0 for value in scores.values())
    assert len(client.calls) == 7

    expected_prompts = [
        build_geval_prompt(metric, query=item.query, answer=answer, source_index=0)
        for metric in GEVAL_PROMPT_NAMES
    ]
    actual_prompts = [call["prompt"] for call in client.calls]
    assert actual_prompts == expected_prompts
    assert len(set(actual_prompts)) == 7
    assert average_subjective_score(scores) == 4.0


def test_subjective_impression_excludes_none_from_average() -> None:
    """失敗した観点は None として記録され、平均からは除外される。"""
    client = _FixedFakeLLMClient(["bad", "bad", "4"])

    scores = subjective_impression(
        _make_item(),
        "Synthetic answer text.",
        source_index=0,
        llm=client,
        model="stub-model",
    )

    failed_metric = GEVAL_PROMPT_NAMES[0]
    assert scores[failed_metric] is None
    assert all(scores[name] == 4.0 for name in GEVAL_PROMPT_NAMES[1:])
    assert len(client.calls) == 8  # 2 attempts for the failed metric + 6 x 1
    assert average_subjective_score(scores) == 4.0


def test_build_geval_prompt_replaces_source_placeholder_with_source_index() -> None:
    """source_index=2 でプロンプト内の [1] が [3] に置換される。"""
    template = load_geval_prompt("relevance_detailed")
    query = "Which synthetic sport is most popular?"
    answer = "Synthetic answer text."

    prompt = build_geval_prompt(
        "relevance_detailed",
        query=query,
        answer=answer,
        source_index=2,
    )

    assert prompt.count("[3]") == template.count("[1]")
    assert "[1]" not in prompt
    assert query in prompt
    assert answer in prompt
    assert "{query}" not in prompt
    assert "{answer}" not in prompt

    zero_indexed = build_geval_prompt(
        "relevance_detailed",
        query=query,
        answer=answer,
        source_index=0,
    )
    assert zero_indexed.count("[1]") == template.count("[1]")
    assert "[3]" not in zero_indexed

    client = _FixedFakeLLMClient("4")
    score(
        _make_item(query=query),
        answer,
        source_index=2,
        metric="relevance_detailed",
        llm=client,
        model="stub-model",
    )
    assert client.calls[0]["prompt"] == prompt


def test_scoring_parse_and_logprob_can_be_switched() -> None:
    """既定の parse 方式と logprob 方式を切り替えられ、期待値を返す。"""
    item = _make_item()
    answer = "Synthetic answer text."
    parse_client = _FixedFakeLLMClient("2")

    assert (
        score(
            item,
            answer,
            source_index=0,
            metric="relevance_detailed",
            llm=parse_client,
            model="stub-model",
        )
        == 2.0
    )
    assert len(parse_client.calls) == 1

    logprob_stub = _LogprobStub({"4": math.log(0.75), "2": math.log(0.25)})
    result = score(
        item,
        answer,
        source_index=0,
        metric="relevance_detailed",
        llm=logprob_stub,
        model="stub-model",
        scoring="logprob",
    )

    assert result == pytest.approx(3.5)
    assert logprob_stub.parse_calls == []
    assert len(logprob_stub.logprob_calls) == 1
    call = logprob_stub.logprob_calls[0]
    assert call["prompt"] == build_geval_prompt(
        "relevance_detailed",
        query=item.query,
        answer=answer,
        source_index=0,
    )
    assert call["model"] == "stub-model"
    assert call["temperature"] == 0.0
    assert call["top_logprobs"] == 5


def test_logprob_with_unsupported_client_raises_actionable_error() -> None:
    """logprob 非対応クライアントは必要な能力を含む明示エラーになる。"""
    client = FakeLLMClient()

    with pytest.raises(LogprobUnsupportedError) as exc_info:
        score(
            _make_item(),
            "Synthetic answer text.",
            source_index=0,
            metric="relevance_detailed",
            llm=client,
            model="stub-model",
            scoring="logprob",
        )

    message = str(exc_info.value)
    assert "complete_with_logprobs" in message
    assert "TokenLogprobs" in message
    assert "FakeLLMClient" in message
    assert "scoring='parse'" in message


def test_expected_score_from_logprobs_matches_upstream_weighting() -> None:
    """トークン logprob の確率加重平均と上流のクランプ・非数値扱い。"""
    assert expected_score_from_logprobs({"4": 0.0, "5": 0.0}) == pytest.approx(4.5)
    assert expected_score_from_logprobs(
        {"4": math.log(0.75), "2": math.log(0.25)}
    ) == pytest.approx(3.5)
    # 9 clamps to 5; a non-numeric token follows upstream's 1.0 fallback.
    assert expected_score_from_logprobs({"9": 0.0, "not-a-number": 0.0}) == pytest.approx(3.0)
    assert expected_score_from_logprobs({"4": -1e-9}) == pytest.approx(4.0)

    with pytest.raises(ValueError, match="top_logprobs"):
        expected_score_from_logprobs({})
    with pytest.raises(ValueError, match="logprob"):
        expected_score_from_logprobs({"4": float("nan")})


def test_logprob_distribution_is_retried_once_then_none() -> None:
    """空の logprob 分布は 1 回再試行し、それでもだめなら None。"""
    stub = _LogprobStub({})

    result = score(
        _make_item(),
        "Synthetic answer text.",
        source_index=0,
        metric="subjpos_detailed",
        llm=stub,
        model="stub-model",
        scoring="logprob",
    )

    assert result is None
    assert len(stub.logprob_calls) == 2


def test_cache_key_includes_scoring(tmp_path: Path) -> None:
    """parse と logprob は同じ prompt/model でも別キャッシュエントリになる。"""
    cache_path = tmp_path / "subjective_cache.jsonl"
    item = _make_item()
    answer = "Synthetic answer text."
    stub = _LogprobStub({"2": 0.0}, parse_reply="4")
    base: dict[str, Any] = {
        "source_index": 0,
        "metric": "relevance_detailed",
        "llm": stub,
        "model": "stub-model",
        "cache_path": cache_path,
    }

    assert score(item, answer, scoring="parse", **base) == 4.0
    assert score(item, answer, scoring="logprob", **base) == 2.0
    assert len(stub.parse_calls) == 1
    assert len(stub.logprob_calls) == 1

    assert score(item, answer, scoring="parse", **base) == 4.0
    assert score(item, answer, scoring="logprob", **base) == 2.0
    assert len(stub.parse_calls) == 1
    assert len(stub.logprob_calls) == 1


def test_failed_score_is_not_cached(tmp_path: Path) -> None:
    """失敗（None）はキャッシュに保存せず、次の呼び出しで再試行できる。"""
    cache_path = tmp_path / "subjective_cache.jsonl"
    item = _make_item()
    answer = "Synthetic answer text."
    client = _FixedFakeLLMClient(["bad", "bad", "4"])
    kwargs: dict[str, Any] = {
        "source_index": 0,
        "metric": "diversity_detailed",
        "llm": client,
        "model": "stub-model",
        "cache_path": cache_path,
    }

    assert score(item, answer, **kwargs) is None
    assert len(client.calls) == 2
    assert not cache_path.exists()

    assert score(item, answer, **kwargs) == 4.0
    assert len(client.calls) == 3
    lines = [
        json.loads(line) for line in cache_path.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(lines) == 1


def test_malformed_cache_line_is_skipped_with_warning(tmp_path: Path) -> None:
    """壊れたキャッシュ行は警告してスキップし、スコアは続けて計算する。"""
    cache_path = tmp_path / "subjective_cache.jsonl"
    cache_path.write_text("not json\n", encoding="utf-8")
    client = _FixedFakeLLMClient("4")

    with pytest.warns(UserWarning, match="line 1"):
        result = score(
            _make_item(),
            "Synthetic answer text.",
            source_index=0,
            metric="subjcount_detailed",
            llm=client,
            model="stub-model",
            cache_path=cache_path,
        )

    assert result == 4.0
    assert len(client.calls) == 1
    lines = [
        json.loads(line) for line in cache_path.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(lines) == 1
    assert lines[0]["score"] == 4.0


def test_unknown_metric_negative_index_and_bad_scoring_raise() -> None:
    """未知名・負の source_index・不正な scoring は明示エラーになる。"""
    item = _make_item()
    client = _FixedFakeLLMClient("4")

    with pytest.raises(KeyError) as exc_info:
        score(
            item,
            "Synthetic answer text.",
            source_index=0,
            metric="unknown_metric",
            llm=client,
            model="stub-model",
        )
    assert "unknown_metric" in exc_info.value.args[0]

    with pytest.raises(ValueError, match="source_index"):
        score(
            item,
            "Synthetic answer text.",
            source_index=-1,
            metric="relevance_detailed",
            llm=client,
            model="stub-model",
        )

    with pytest.raises(ValueError, match="scoring"):
        score(
            item,
            "Synthetic answer text.",
            source_index=0,
            metric="relevance_detailed",
            llm=client,
            model="stub-model",
            scoring="unknown",  # type: ignore[arg-type]
        )
    assert client.calls == []
