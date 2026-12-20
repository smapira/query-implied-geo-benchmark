"""Tests for the LLM JSONL cache (T3-3).

Every test runs offline, and cache files are written under a temporary
directory so nothing is left in the repository.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from qigeo.llm import CachedLLMClient, FakeLLMClient, LLMClient, LLMResponse, Usage
from qigeo.llm import cache as cache_module
from qigeo.llm.cache import DEFAULT_CACHE_PATH, cache_key


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _CountingFakeClient(FakeLLMClient):
    """FakeLLMClient that records how often ``complete`` was invoked."""

    def __init__(self) -> None:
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
        return super().complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )


class _StubClient:
    """Minimal client with a configurable provider name."""

    def __init__(self, provider: str, text: str) -> None:
        self.provider = provider
        self.text = text
        self.calls = 0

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
        self.calls += 1
        return LLMResponse(
            texts=(self.text,),
            usage=Usage(prompt_tokens=1, completion_tokens=2, total_tokens=3),
            model=model,
            provider=self.provider,
        )


def _complete(client: LLMClient, **overrides: Any) -> LLMResponse:
    kwargs: dict[str, Any] = {
        "prompt": "What is GEO?",
        "model": "test-model",
        "temperature": 0.7,
        "n": 1,
        "max_tokens": 64,
    }
    kwargs.update(overrides)
    return client.complete(**kwargs)


def _read_cache_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_cache_hit_skips_wrapped_client(tmp_path: Path) -> None:
    """キャッシュ有効で同一パラメータの 2 回呼び出しは 2 回目の API 呼び出しが 0 回。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    inner = _CountingFakeClient()
    client = CachedLLMClient(inner, cache_path)
    assert isinstance(client, LLMClient)
    assert client.provider == "fake"

    first = _complete(client, n=2)
    second = _complete(client, n=2)

    assert len(inner.calls) == 1
    assert second == first
    assert second.texts == first.texts

    lines = _read_cache_lines(cache_path)
    assert len(lines) == 1
    assert lines[0]["request"]["provider"] == "fake"
    assert lines[0]["response"]["texts"] == list(first.texts)
    assert lines[0]["response"]["provider"] == "fake"

    # A new wrapper instance reuses the persisted entry instead of the API.
    other_inner = _CountingFakeClient()
    other_client = CachedLLMClient(other_inner, cache_path)
    third = _complete(other_client, n=2)

    assert third == first
    assert other_inner.calls == []


def test_temperature_change_creates_separate_entry(tmp_path: Path) -> None:
    """temperature だけ変えると別エントリになり、ラップ元呼び出しが増える。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    inner = _CountingFakeClient()
    client = CachedLLMClient(inner, cache_path)

    hot = _complete(client, temperature=0.7)
    cold = _complete(client, temperature=0.2)

    assert len(inner.calls) == 2
    assert hot != cold
    assert len(_read_cache_lines(cache_path)) == 2

    # Repeating both requests is served fully from cache.
    assert _complete(client, temperature=0.7) == hot
    assert _complete(client, temperature=0.2) == cold
    assert len(inner.calls) == 2


def test_truncated_last_line_is_skipped_with_warning(tmp_path: Path) -> None:
    """最終行が途中で切れていても、その行をスキップして続行し警告を出す。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    writer = CachedLLMClient(_CountingFakeClient(), cache_path)
    first = _complete(writer, prompt="first ああああああ")
    _complete(writer, prompt="second いいいいいい")

    raw = cache_path.read_bytes()
    lines = raw.splitlines(keepends=True)
    assert len(lines) == 2
    second_line = lines[1]
    # Cut inside a multi-byte UTF-8 character to exercise byte-level recovery.
    cut = second_line.index("い".encode()) + 1
    cache_path.write_bytes(lines[0] + second_line[:cut])

    inner = _CountingFakeClient()
    with pytest.warns(UserWarning, match="line 2"):
        client = CachedLLMClient(inner, cache_path)

    assert _complete(client, prompt="first ああああああ") == first
    assert inner.calls == []

    # The truncated request is regenerated and the malformed line is dropped.
    restored = _complete(client, prompt="second いいいいいい")
    assert len(inner.calls) == 1
    assert restored.texts != ()
    entries = _read_cache_lines(cache_path)
    assert len(entries) == 2
    assert entries[0]["key"] != entries[1]["key"]


def test_malformed_record_is_skipped_with_warning(tmp_path: Path) -> None:
    """JSON としては読めても必須項目が欠けた行はスキップし警告を出す。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    cache_path.write_text('{"key": "abc", "response": {"texts": []}}\n', encoding="utf-8")

    inner = _CountingFakeClient()
    with pytest.warns(UserWarning, match="line 1"):
        client = CachedLLMClient(inner, cache_path)

    response = _complete(client)

    assert len(inner.calls) == 1
    assert response.texts != ()
    assert len(_read_cache_lines(cache_path)) == 1


@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_failed_write_keeps_existing_cache_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    """書き込み失敗時も一時ファイルを片付け、既存キャッシュを壊さない。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    inner = _CountingFakeClient()
    client = CachedLLMClient(inner, cache_path)
    _complete(client, prompt="first")
    original = cache_path.read_text(encoding="utf-8")

    def _fail(*args: Any, **kwargs: Any) -> None:
        raise OSError("simulated crash during cache write")

    monkeypatch.setattr(cache_module.os, failure_point, _fail)

    with pytest.raises(OSError, match="simulated crash"):
        _complete(client, prompt="second")

    assert cache_path.read_text(encoding="utf-8") == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["llm_cache.jsonl"]


def test_disabled_cache_passes_through_without_creating_file(tmp_path: Path) -> None:
    """enabled=False と cache_path=None は毎回 API を呼びキャッシュを作らない。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    inner = _CountingFakeClient()

    by_flag = CachedLLMClient(inner, cache_path, enabled=False)
    first = _complete(by_flag)
    second = _complete(by_flag)

    assert len(inner.calls) == 2
    assert first == second
    assert not cache_path.exists()

    by_none = CachedLLMClient(inner, None)
    _complete(by_none)
    _complete(by_none)

    assert len(inner.calls) == 4
    assert not cache_path.exists()


def test_second_instance_sees_entries_written_after_construction(tmp_path: Path) -> None:
    """別インスタンスが後から書いたエントリを、先に生成した側もミス時に読める。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    first = CachedLLMClient(_CountingFakeClient(), cache_path)
    second_inner = _CountingFakeClient()
    second = CachedLLMClient(second_inner, cache_path)

    expected = _complete(first)
    assert _complete(second) == expected
    assert second_inner.calls == []


def test_provider_is_part_of_cache_key(tmp_path: Path) -> None:
    """provider が違えば同一パラメータでも別エントリになる。"""
    cache_path = tmp_path / "llm_cache.jsonl"
    first_inner = _StubClient("provider_a", "from a")
    second_inner = _StubClient("provider_b", "from b")
    first_client = CachedLLMClient(first_inner, cache_path)
    second_client = CachedLLMClient(second_inner, cache_path)

    first = _complete(first_client)
    second = _complete(second_client)

    assert first.texts == ("from a",)
    assert second.texts == ("from b",)
    assert first_inner.calls == 1
    assert second_inner.calls == 1
    lines = _read_cache_lines(cache_path)
    assert [line["request"]["provider"] for line in lines] == ["provider_a", "provider_b"]

    assert _complete(first_client) == first
    assert _complete(second_client) == second
    assert first_inner.calls == 1
    assert second_inner.calls == 1


def test_cache_key_covers_every_request_field() -> None:
    """キーは 7 パラメータすべてを含み、1 つでも変わると別キーになる。"""
    base: dict[str, Any] = {
        "provider": "fake",
        "model": "test-model",
        "prompt": "What is GEO?",
        "system": None,
        "temperature": 0.7,
        "n": 1,
        "max_tokens": 64,
    }
    baseline = cache_key(**base)
    assert len(baseline) == 64

    variants = {
        "provider": "openai_compatible",
        "model": "other-model",
        "prompt": "What is GEO? ",
        "system": "be brief",
        "temperature": 0.2,
        "n": 2,
        "max_tokens": 32,
    }
    assert set(variants) == set(base)
    for field, value in variants.items():
        assert cache_key(**{**base, field: value}) != baseline, field

    assert cache_key(**{**base, "temperature": 0}) == cache_key(**{**base, "temperature": 0.0})


def test_default_cache_path_is_under_experiments() -> None:
    """既定のキャッシュパスは gitignore 済みの experiments/ 配下。"""
    assert DEFAULT_CACHE_PATH == Path("experiments/.cache/llm_cache.jsonl")
    assert DEFAULT_CACHE_PATH.parts[0] == "experiments"
