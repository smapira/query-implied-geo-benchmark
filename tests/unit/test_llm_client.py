"""Tests for the LLM client abstraction (T3-2).

Every test runs offline: SDK clients are replaced with local fakes and an
autouse fixture blocks socket connections.
"""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Any

import httpx2
import openai
import pytest

from qigeo.llm import (
    FakeLLMClient,
    LLMClient,
    LLMRequestError,
    MissingApiKeyError,
    OpenAICompatibleClient,
    Usage,
)
from qigeo.llm import openai_client as openai_client_module


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _completion(
    texts: list[str],
    *,
    model: str = "test-model",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
) -> SimpleNamespace:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=text)) for text in texts],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


class _FakeCompletions:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _FakeSDKClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.completions = _FakeCompletions(outcomes)
        self.chat = SimpleNamespace(completions=self.completions)


def _api_error(
    error_cls: type[openai.APIStatusError],
    status_code: int,
    message: str = "simulated error",
) -> Exception:
    request = httpx2.Request("POST", "https://llm.example.test/v1/chat/completions")
    response = httpx2.Response(status_code, request=request)
    return error_cls(message, response=response, body=None)


def _make_client(
    outcomes: list[Any],
    sleeps: list[float] | None = None,
    max_tokens_param: str = "auto",
) -> tuple[OpenAICompatibleClient, _FakeSDKClient]:
    sdk = _FakeSDKClient(outcomes)
    sleep = sleeps.append if sleeps is not None else (lambda _: None)
    client = OpenAICompatibleClient(
        api_key="test-key",
        client=sdk,
        sleep=sleep,
        max_tokens_param=max_tokens_param,
    )
    return client, sdk


def _complete(client: LLMClient, **overrides: Any) -> Any:
    kwargs: dict[str, Any] = {
        "prompt": "What is GEO?",
        "model": "test-model",
        "temperature": 0.7,
        "n": 1,
        "max_tokens": 64,
    }
    kwargs.update(overrides)
    return client.complete(**kwargs)


def test_fake_client_is_deterministic_for_same_prompt() -> None:
    """同じプロンプトで 2 回呼ぶと同一の出力になる。"""
    client = FakeLLMClient()
    assert isinstance(client, LLMClient)

    first = _complete(client, n=3)
    second = _complete(client, n=3)

    assert first == second
    assert first.texts == second.texts


def test_fake_client_returns_n_outputs() -> None:
    """n=5 なら 5 本の出力を返し、Usage の型を満たす。"""
    response = _complete(FakeLLMClient(), n=5)

    assert len(response.texts) == 5
    assert len(set(response.texts)) == 5
    assert response.usage == Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    assert response.provider == "fake"
    assert response.model == "test-model"


def test_openai_compatible_client_passes_base_url_to_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """任意の OpenAI 互換エンドポイントの base_url を SDK に渡す。"""
    captured: dict[str, Any] = {}
    sdk = _FakeSDKClient([_completion(["hello"])])

    def fake_openai(**kwargs: Any) -> _FakeSDKClient:
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(openai_client_module, "OpenAI", fake_openai)
    client = OpenAICompatibleClient(
        api_key="test-key",
        base_url="https://llm.example.test/v1",
        sleep=lambda _: None,
    )

    response = _complete(client, prompt="hi", system="be brief", max_tokens=32)

    assert isinstance(client, LLMClient)
    assert captured["api_key"] == "test-key"
    assert captured["base_url"] == "https://llm.example.test/v1"
    assert captured["timeout"] == 120.0
    assert captured["max_retries"] == 0
    assert sdk.completions.calls == [
        {
            "model": "test-model",
            "messages": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hi"},
            ],
            "temperature": 0.7,
            "n": 1,
            "max_completion_tokens": 32,
        }
    ]
    assert response.texts == ("hello",)
    assert response.provider == "openai_compatible"


def test_openai_compatible_client_reads_env_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API キーと base_url は環境変数からも読める。"""
    captured: dict[str, Any] = {}
    sdk = _FakeSDKClient([_completion(["ok"])])

    def fake_openai(**kwargs: Any) -> _FakeSDKClient:
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(openai_client_module, "OpenAI", fake_openai)
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://env.example.test/v1")

    client = OpenAICompatibleClient(sleep=lambda _: None)
    _complete(client)

    assert captured["api_key"] == "env-key"
    assert captured["base_url"] == "https://env.example.test/v1"


def test_missing_api_key_raises_on_client_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OPENAI_API_KEY 未設定時は生成時に MissingApiKeyError。"""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(MissingApiKeyError) as excinfo:
        OpenAICompatibleClient()

    assert "OPENAI_API_KEY" in str(excinfo.value)


def test_rate_limit_is_retried_then_succeeds_with_usage() -> None:
    """429 を 1 回返してもリトライして成功し usage が返る。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [
            _api_error(openai.RateLimitError, 429),
            _completion(["ok"], prompt_tokens=3, completion_tokens=4),
        ],
        sleeps=sleeps,
    )

    response = _complete(client)

    assert len(sdk.completions.calls) == 2
    assert sleeps == [1.0]
    assert response.texts == ("ok",)
    assert response.usage == Usage(prompt_tokens=3, completion_tokens=4, total_tokens=7)


def test_bad_request_fails_immediately_without_retry() -> None:
    """パラメータ名以外の一般的な 400 はリトライせず即エラーになる。"""
    sleeps: list[float] = []
    client, sdk = _make_client([_api_error(openai.BadRequestError, 400)], sleeps=sleeps)

    with pytest.raises(LLMRequestError):
        _complete(client)

    assert len(sdk.completions.calls) == 1
    assert sleeps == []


_FALLBACK_TO_LEGACY_MESSAGE = (
    "Unsupported parameter: 'max_completion_tokens' is not supported with this "
    "model. Use 'max_tokens' instead."
)
_FALLBACK_TO_COMPLETION_MESSAGE = (
    "Unsupported parameter: 'max_tokens' is not supported with this model. "
    "Use 'max_completion_tokens' instead."
)


def test_auto_falls_back_once_to_legacy_max_tokens_for_model() -> None:
    """auto は 400 のパラメータ名エラーで max_tokens に切り替え、モデルごとに記憶する。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [
            _api_error(openai.BadRequestError, 400, _FALLBACK_TO_LEGACY_MESSAGE),
            _completion(["ok"], prompt_tokens=3, completion_tokens=4),
            _completion(["again"], prompt_tokens=1, completion_tokens=1),
            _completion(["other-model"], prompt_tokens=1, completion_tokens=1),
        ],
        sleeps=sleeps,
    )

    response = _complete(client)

    assert response.texts == ("ok",)
    assert len(sdk.completions.calls) == 2
    assert sdk.completions.calls[0]["max_completion_tokens"] == 64
    assert "max_tokens" not in sdk.completions.calls[0]
    assert sdk.completions.calls[1]["max_tokens"] == 64
    assert "max_completion_tokens" not in sdk.completions.calls[1]
    assert sleeps == []

    _complete(client)

    assert len(sdk.completions.calls) == 3
    assert sdk.completions.calls[2]["max_tokens"] == 64
    assert "max_completion_tokens" not in sdk.completions.calls[2]

    _complete(client, model="other-model")

    assert len(sdk.completions.calls) == 4
    assert sdk.completions.calls[3]["max_completion_tokens"] == 64
    assert "max_tokens" not in sdk.completions.calls[3]


def test_auto_fallback_happens_at_most_once_per_request() -> None:
    """フォールバックは 1 回だけ。2 回目のパラメータ 400 は即エラー。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [
            _api_error(openai.BadRequestError, 400, _FALLBACK_TO_LEGACY_MESSAGE),
            _api_error(openai.BadRequestError, 400, _FALLBACK_TO_COMPLETION_MESSAGE),
        ],
        sleeps=sleeps,
    )

    with pytest.raises(LLMRequestError, match="non-retryable"):
        _complete(client)

    assert len(sdk.completions.calls) == 2
    assert sleeps == []


@pytest.mark.parametrize(
    ("max_tokens_param", "message"),
    [
        ("max_tokens", _FALLBACK_TO_COMPLETION_MESSAGE),
        ("max_completion_tokens", _FALLBACK_TO_LEGACY_MESSAGE),
    ],
)
def test_explicit_max_tokens_param_never_falls_back(
    max_tokens_param: str,
    message: str,
) -> None:
    """明示指定では指定フィールドだけを送り、パラメータ 400 でも切り替えない。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [_api_error(openai.BadRequestError, 400, message)],
        sleeps=sleeps,
        max_tokens_param=max_tokens_param,
    )

    with pytest.raises(LLMRequestError, match="non-retryable"):
        _complete(client)

    assert len(sdk.completions.calls) == 1
    other = "max_completion_tokens" if max_tokens_param == "max_tokens" else "max_tokens"
    assert sdk.completions.calls[0][max_tokens_param] == 64
    assert other not in sdk.completions.calls[0]
    assert sleeps == []


def test_unknown_max_tokens_param_raises_value_error() -> None:
    """不正な max_tokens_param は生成時に ValueError。"""
    with pytest.raises(ValueError, match="max_tokens_param"):
        OpenAICompatibleClient(
            api_key="test-key",
            max_tokens_param="other",
            client=_FakeSDKClient([]),
        )


def test_server_error_stops_after_three_attempts() -> None:
    """500 が 3 回連続すると 3 回で打ち切り LLMRequestError。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [_api_error(openai.InternalServerError, 500) for _ in range(3)],
        sleeps=sleeps,
    )

    with pytest.raises(LLMRequestError, match="after 3 attempts"):
        _complete(client)

    assert len(sdk.completions.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_timeout_is_retried() -> None:
    """タイムアウトはリトライ対象に含まれる。"""
    sleeps: list[float] = []
    request = httpx2.Request("POST", "https://llm.example.test/v1/chat/completions")
    client, sdk = _make_client(
        [openai.APITimeoutError(request=request), _completion(["recovered"])],
        sleeps=sleeps,
    )

    response = _complete(client)

    assert len(sdk.completions.calls) == 2
    assert sleeps == [1.0]
    assert response.texts == ("recovered",)
