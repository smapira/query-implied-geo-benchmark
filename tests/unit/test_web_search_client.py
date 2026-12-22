"""Tests for the OpenAI web_search client (issue #2).

Every test runs offline: the SDK client is replaced with a local fake and an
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
    LLMRequestError,
    MissingApiKeyError,
    OpenAIWebSearchClient,
    Usage,
    normalize_url,
)
from qigeo.llm import web_search as web_search_module

ARTICLE_URL = "https://www.thch-vape.shop/guide/substance/cbx"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _FakeResponses:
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
        self.responses = _FakeResponses(outcomes)


def _api_error(
    error_cls: type[openai.APIStatusError],
    status_code: int,
    message: str = "simulated error",
) -> Exception:
    request = httpx2.Request("POST", "https://llm.example.test/v1/responses")
    response = httpx2.Response(status_code, request=request)
    return error_cls(message, response=response, body=None)


def _usage(
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
) -> SimpleNamespace:
    return SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )


def _url_citation(
    url: str = ARTICLE_URL,
    *,
    title: str = "CBX とは？成分・規制・安全性の現状",
    start_index: int | None = 0,
    end_index: int | None = 12,
) -> SimpleNamespace:
    return SimpleNamespace(
        type="url_citation",
        url=url,
        title=title,
        start_index=start_index,
        end_index=end_index,
    )


def _message_item(
    text: str,
    annotations: list[Any] | None = None,
) -> SimpleNamespace:
    part = SimpleNamespace(type="output_text", text=text)
    if annotations is not None:
        part.annotations = annotations
    return SimpleNamespace(type="message", content=[part])


def _web_search_call_item(queries: list[str]) -> SimpleNamespace:
    return SimpleNamespace(
        type="web_search_call",
        action=SimpleNamespace(type="search", queries=queries),
    )


def _response(
    output: list[Any],
    *,
    model: str = "gpt-5.4-mini-2026-03-17",
    usage: Any = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        output=output,
        model=model,
        usage=_usage() if usage is None else usage,
    )


def _make_client(
    outcomes: list[Any],
    sleeps: list[float] | None = None,
) -> tuple[OpenAIWebSearchClient, _FakeSDKClient]:
    sdk = _FakeSDKClient(outcomes)
    sleep = sleeps.append if sleeps is not None else (lambda _: None)
    client = OpenAIWebSearchClient(
        api_key="test-key",
        client=sdk,
        sleep=sleep,
    )
    return client, sdk


# --- normalize_url ---------------------------------------------------------


def test_normalize_url_removes_tracking_parameters_and_fragment() -> None:
    """utm_* 等のトラッキングパラメータとフラグメントを除去する。"""
    url = f"{ARTICLE_URL}?utm_source=openai&utm_medium=x&id=42&gclid=abc#page=2"

    assert normalize_url(url) == f"{ARTICLE_URL}?id=42"


def test_normalize_url_lowercases_host_and_keeps_trailing_slash() -> None:
    """ホストは小文字化し、末尾スラッシュはそのまま保つ。"""
    assert normalize_url("https://EXAMPLE.com/Guide/CBX/#section") == (
        "https://example.com/Guide/CBX/"
    )
    assert normalize_url("HTTPS://WWW.THCH-VAPE.SHOP:443/guide/substance/cbx") == ARTICLE_URL
    assert normalize_url(ARTICLE_URL) == ARTICLE_URL


def test_normalize_url_returns_without_trailing_question_mark() -> None:
    """トラッキングパラメータだけのクエリは ? ごと消える。"""
    assert normalize_url(f"{ARTICLE_URL}?utm_source=openai") == ARTICLE_URL


# --- answer parsing --------------------------------------------------------


def test_answer_extracts_text_citations_queries_and_usage() -> None:
    """回答本文・引用・検索クエリ・usage・モデルを抽出する。"""
    cited = f"{ARTICLE_URL}?utm_source=openai#page=2"
    client, sdk = _make_client(
        [
            _response(
                [
                    _web_search_call_item(["cbx 大麻", "cbx 規制"]),
                    _message_item(
                        "CBX は大麻由来の成分です。",
                        annotations=[_url_citation(cited, start_index=0, end_index=12)],
                    ),
                ],
                usage=_usage(prompt_tokens=20, completion_tokens=30),
            )
        ]
    )

    answer = client.answer("cbx とは 大麻", model="gpt-5.4-mini")

    assert len(sdk.responses.calls) == 1
    assert answer.answer_text == "CBX は大麻由来の成分です。"
    assert answer.search_queries == ("cbx 大麻", "cbx 規制")
    assert len(answer.citations) == 1
    citation = answer.citations[0]
    assert citation.url == cited
    assert citation.normalized_url == ARTICLE_URL
    assert citation.title == "CBX とは？成分・規制・安全性の現状"
    assert (citation.start_index, citation.end_index) == (0, 12)
    assert answer.usage == Usage(prompt_tokens=20, completion_tokens=30, total_tokens=50)
    assert answer.model == "gpt-5.4-mini-2026-03-17"
    assert answer.provider == "openai_web_search"


def test_answer_without_annotations_succeeds_with_empty_citations() -> None:
    """注釈も web_search_call も無い回答は空のタプルで成功する。"""
    client, _ = _make_client([_response([_message_item("引用なしの回答")])])

    answer = client.answer("cbx とは 大麻", model="gpt-5.4-mini")

    assert answer.answer_text == "引用なしの回答"
    assert answer.citations == ()
    assert answer.search_queries == ()


def test_answer_keeps_non_http_citation_url_unmodified() -> None:
    """http(s) でない引用 URL でも回答全体は成功し、URL はそのまま残る。"""
    client, _ = _make_client(
        [
            _response(
                [
                    _message_item(
                        "相対 URL の引用を含む回答",
                        annotations=[_url_citation("/guide/substance/cbx")],
                    )
                ]
            )
        ]
    )

    answer = client.answer("cbx とは 大麻", model="gpt-5.4-mini")

    assert len(answer.citations) == 1
    assert answer.citations[0].normalized_url == "/guide/substance/cbx"


def test_answer_parses_dict_response() -> None:
    """pydantic オブジェクトだけでなく辞書形式の応答も解析できる。"""
    raw = {
        "model": "gpt-5.4-mini-2026-03-17",
        "output": [
            {
                "type": "web_search_call",
                "action": {"type": "search", "queries": ["cbx 成分"]},
            },
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "回答本文",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "url": f"{ARTICLE_URL}?utm_source=openai#faq",
                                "title": "CBX",
                                "start_index": 2,
                                "end_index": 8,
                            }
                        ],
                    }
                ],
            },
        ],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }
    client, _ = _make_client([raw])

    answer = client.answer("cbx 成分", model="gpt-5.4-mini")

    assert answer.answer_text == "回答本文"
    assert answer.search_queries == ("cbx 成分",)
    assert len(answer.citations) == 1
    assert answer.citations[0].normalized_url == ARTICLE_URL
    assert (answer.citations[0].start_index, answer.citations[0].end_index) == (2, 8)
    assert answer.usage == Usage(prompt_tokens=7, completion_tokens=3, total_tokens=10)


def test_answer_falls_back_to_responses_input_output_tokens() -> None:
    """Responses API の input_tokens/output_tokens も usage に写す。"""
    usage = SimpleNamespace(input_tokens=12, output_tokens=8, total_tokens=20)
    client, _ = _make_client([_response([_message_item("回答")], usage=usage)])

    answer = client.answer("cbx とは", model="gpt-5.4-mini")

    assert answer.usage == Usage(prompt_tokens=12, completion_tokens=8, total_tokens=20)


def test_answer_without_usage_is_zero_filled() -> None:
    """usage が無い応答は 0 埋めの Usage になる。"""
    raw = SimpleNamespace(
        output=[_message_item("回答")],
        model="gpt-5.4-mini",
        usage=None,
    )
    client, _ = _make_client([raw])

    answer = client.answer("cbx とは", model="gpt-5.4-mini")

    assert answer.usage == Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)


def test_non_url_citation_annotations_are_ignored() -> None:
    """url_citation 以外の注釈は引用に含めない。"""
    annotations = [
        SimpleNamespace(type="file_citation", file_id="file-1", filename="a.pdf", index=0),
        _url_citation(),
    ]
    client, _ = _make_client([_response([_message_item("回答", annotations=annotations)])])

    answer = client.answer("cbx とは", model="gpt-5.4-mini")

    assert len(answer.citations) == 1
    assert answer.citations[0].normalized_url == ARTICLE_URL


# --- API key and request wiring --------------------------------------------


def test_missing_api_key_raises_on_client_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OPENAI_API_KEY 未設定時は生成時に MissingApiKeyError。"""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(MissingApiKeyError) as excinfo:
        OpenAIWebSearchClient()

    assert "OPENAI_API_KEY" in str(excinfo.value)


def test_request_arguments_and_sdk_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """tools/input/model と SDK の max_retries=0・timeout を検証する。"""
    captured: dict[str, Any] = {}
    sdk = _FakeSDKClient([_response([_message_item("ok")])])

    def fake_openai(**kwargs: Any) -> _FakeSDKClient:
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(web_search_module, "OpenAI", fake_openai)
    client = OpenAIWebSearchClient(api_key="test-key", timeout=30.0, sleep=lambda _: None)

    answer = client.answer("cbx とは 大麻", model="gpt-5.4-mini")

    assert captured == {"api_key": "test-key", "timeout": 30.0, "max_retries": 0}
    assert sdk.responses.calls == [
        {
            "model": "gpt-5.4-mini",
            "input": "cbx とは 大麻",
            "tools": [{"type": "web_search"}],
        }
    ]
    assert answer.answer_text == "ok"


def test_force_search_sets_tool_choice() -> None:
    """force_search=True のときだけ tool_choice で web_search を指定する（issue #36）。"""
    sdk = _FakeSDKClient([_response([_message_item("ok")])])
    client = OpenAIWebSearchClient(
        api_key="test-key",
        sleep=lambda _: None,
        client=sdk,
        force_search=True,
    )

    client.answer("送料はいくら", model="gpt-5.4-mini")

    assert sdk.responses.calls == [
        {
            "model": "gpt-5.4-mini",
            "input": "送料はいくら",
            "tools": [{"type": "web_search"}],
            "tool_choice": {"type": "web_search"},
        }
    ]


# --- retry policy ----------------------------------------------------------


def test_rate_limit_is_retried_then_succeeds() -> None:
    """429 を 1 回返してもリトライして成功する。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [
            _api_error(openai.RateLimitError, 429),
            _response([_message_item("recovered")]),
        ],
        sleeps=sleeps,
    )

    answer = client.answer("cbx とは", model="gpt-5.4-mini")

    assert len(sdk.responses.calls) == 2
    assert sleeps == [1.0]
    assert answer.answer_text == "recovered"


def test_bad_request_fails_immediately_without_retry() -> None:
    """400 はリトライせず即エラーになる。"""
    sleeps: list[float] = []
    client, sdk = _make_client([_api_error(openai.BadRequestError, 400)], sleeps=sleeps)

    with pytest.raises(LLMRequestError, match="non-retryable"):
        client.answer("cbx とは", model="gpt-5.4-mini")

    assert len(sdk.responses.calls) == 1
    assert sleeps == []


def test_server_error_stops_after_three_attempts() -> None:
    """500 が 3 回連続すると 3 回で打ち切り LLMRequestError。"""
    sleeps: list[float] = []
    client, sdk = _make_client(
        [_api_error(openai.InternalServerError, 500) for _ in range(3)],
        sleeps=sleeps,
    )

    with pytest.raises(LLMRequestError, match="after 3 attempts"):
        client.answer("cbx とは", model="gpt-5.4-mini")

    assert len(sdk.responses.calls) == 3
    assert sleeps == [1.0, 2.0]


# --- web_search call count (issue #17) -------------------------------------


def test_answer_counts_web_search_calls_from_web_search_items() -> None:
    """web_search_call 項目数から呼び出し回数を数え、source=response にする。"""
    client, _ = _make_client(
        [
            _response(
                [
                    _web_search_call_item(["cbx 大麻"]),
                    _web_search_call_item(["cbx 規制", "cbx 成分"]),
                    _message_item("回答"),
                ]
            )
        ]
    )

    answer = client.answer("cbx とは", model="gpt-5.4-mini")

    assert answer.search_queries == ("cbx 大麻", "cbx 規制", "cbx 成分")
    assert answer.web_search_calls == 2
    assert answer.web_search_calls_source == "response"


def test_answer_prefers_usage_web_search_count() -> None:
    """usage に回数があれば出力項目数より usage を優先する。"""
    usage = SimpleNamespace(
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        web_search_calls=4,
    )
    client, _ = _make_client(
        [_response([_web_search_call_item(["a"]), _message_item("回答")], usage=usage)]
    )

    answer = client.answer("q", model="gpt-5.4-mini")

    assert answer.web_search_calls == 4
    assert answer.web_search_calls_source == "response"


def test_answer_reads_usage_details_web_search_requests() -> None:
    """input_tokens_details.web_search_requests も回数として読む。"""
    usage = SimpleNamespace(
        input_tokens=12,
        output_tokens=8,
        total_tokens=20,
        input_tokens_details=SimpleNamespace(web_search_requests=3),
    )
    client, _ = _make_client([_response([_message_item("回答")], usage=usage)])

    answer = client.answer("q", model="gpt-5.4-mini")

    assert answer.web_search_calls == 3
    assert answer.web_search_calls_source == "response"


def test_answer_without_search_falls_back_to_search_queries_proxy() -> None:
    """ツール項目も usage 回数も無い応答は search_queries 本数を代理値にする。"""
    client, _ = _make_client([_response([_message_item("回答")])])

    answer = client.answer("q", model="gpt-5.4-mini")

    assert answer.search_queries == ()
    assert answer.web_search_calls == 0
    assert answer.web_search_calls_source == "search_queries_proxy"


def test_answer_without_output_or_usage_count_is_unknown() -> None:
    """output も usage も無い壊れた応答は回数不明（None）になる。"""
    raw = SimpleNamespace(model="gpt-5.4-mini", usage=None)
    client, _ = _make_client([raw])

    answer = client.answer("q", model="gpt-5.4-mini")

    assert answer.web_search_calls is None
    assert answer.web_search_calls_source is None
