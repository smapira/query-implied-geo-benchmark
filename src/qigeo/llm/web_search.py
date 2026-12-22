"""OpenAI Responses API ``web_search`` client for live GSE answers.

Calls ``OpenAI().responses.create(model=..., input=...,
tools=[{"type": "web_search"}])`` and converts the response into a
:class:`WebSearchAnswer`:

- ``answer_text``: text of the ``message`` output items.
- ``citations``: ``url_citation`` annotations in response order, each with the
  raw URL, a normalized URL, title, and character offsets.
- ``search_queries``: queries the model issued through ``web_search_call``
  items, in order (duplicates are kept, see
  ``docs/live-validation-protocol.md`` §3).
- ``web_search_calls`` / ``web_search_calls_source``: hosted ``web_search``
  tool-call count for billing. A usage count (for example
  ``web_search_calls`` or ``prompt_tokens_details.web_search_requests``) is
  used first; otherwise ``web_search_call`` output items whose action is a
  search are counted (``source = "response"``). If the response has neither,
  the number of ``search_queries`` is used as a proxy
  (``source = "search_queries_proxy"``). A missing output field yields
  ``None`` / ``None`` (unknown).
- ``usage`` and ``model``: response metadata.

API keys are validated when the client is constructed, not at import time.
Only HTTP 429, 5xx, and timeout failures are retried with exponential backoff,
up to ``max_attempts`` total attempts. Other 4xx responses fail immediately.
The SDK's own retry is disabled (``max_retries=0``) so this loop is the single
retry policy.

``normalize_url`` (defined in :mod:`qigeo.urls` and re-exported here) drops
fragments and tracking query parameters, lowercases the scheme and host, and
drops a default port, so article and citation URLs compare deterministically.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import openai
from openai import OpenAI

from qigeo.llm._retry import is_retryable
from qigeo.llm.base import LLMRequestError, MissingApiKeyError, Usage
from qigeo.urls import TRACKING_QUERY_PARAMS, TRACKING_QUERY_PREFIXES, normalize_url

PROVIDER_NAME = "openai_web_search"
CALLS_SOURCE_RESPONSE = "response"
CALLS_SOURCE_PROXY = "search_queries_proxy"
DEFAULT_TIMEOUT = 120.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE = 1.0
API_KEY_ENV = "OPENAI_API_KEY"

# Tracking query parameters removed by :func:`normalize_url` are defined in
# :mod:`qigeo.urls` and re-exported here for callers of this module.


@dataclass(frozen=True)
class WebCitation:
    """One ``url_citation`` annotation from a web search answer."""

    url: str
    normalized_url: str
    title: str
    start_index: int | None = None
    end_index: int | None = None


@dataclass(frozen=True)
class WebSearchAnswer:
    """A web search answer with citations, issued queries, and usage."""

    answer_text: str
    citations: tuple[WebCitation, ...]
    search_queries: tuple[str, ...]
    usage: Usage
    model: str
    provider: str = PROVIDER_NAME
    web_search_calls: int | None = None
    web_search_calls_source: str | None = None


class OpenAIWebSearchClient:
    """Client for OpenAI Responses API web search answers."""

    provider = PROVIDER_NAME

    def __init__(
        self,
        api_key: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        sleep: Callable[[float], None] = time.sleep,
        client: Any | None = None,
        force_search: bool = False,
    ) -> None:
        resolved_api_key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
        if not resolved_api_key or not resolved_api_key.strip():
            raise MissingApiKeyError(
                f"{API_KEY_ENV} is not set; export {API_KEY_ENV} or pass api_key explicitly."
            )
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")

        self._max_attempts = max_attempts
        self._backoff_base = backoff_base
        self._sleep = sleep
        self._force_search = bool(force_search)

        if client is None:
            client = OpenAI(
                api_key=resolved_api_key,
                timeout=timeout,
                # Our retry loop is the single retry policy.
                max_retries=0,
            )
        self._client = client

    def answer(self, query: str, *, model: str) -> WebSearchAnswer:
        request_kwargs: dict[str, Any] = {
            "model": model,
            "input": query,
            "tools": [{"type": "web_search"}],
        }
        if self._force_search:
            # The model may answer from its own knowledge without searching
            # (issue #36); tool_choice targets the web_search tool so it is
            # called before the answer is written.
            request_kwargs["tool_choice"] = {"type": "web_search"}

        last_error: Exception | None = None
        attempt = 0
        while attempt < self._max_attempts:
            attempt += 1
            try:
                raw = self._client.responses.create(**request_kwargs)
            except (openai.APIError, TimeoutError) as exc:
                last_error = exc
                if not is_retryable(exc):
                    raise LLMRequestError(
                        f"web search request failed with non-retryable error: {exc}"
                    ) from exc
                if attempt < self._max_attempts:
                    self._sleep(self._backoff_base * (2 ** (attempt - 1)))
                    continue
            else:
                return _to_web_search_answer(raw, model=model, provider=self.provider)

        raise LLMRequestError(
            f"web search request failed after {self._max_attempts} attempts: {last_error}"
        ) from last_error


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` from an SDK object or a plain mapping."""
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_web_search_answer(raw: Any, *, model: str, provider: str) -> WebSearchAnswer:
    text_parts: list[str] = []
    citations: list[WebCitation] = []
    search_queries: list[str] = []
    web_search_call_items = 0
    search_action_items = 0
    raw_output = _field(raw, "output")

    for item in raw_output or []:
        item_type = _field(item, "type")
        if item_type == "web_search_call":
            web_search_call_items += 1
            if _is_search_action(item):
                search_action_items += 1
            search_queries.extend(_search_queries(item))
        elif item_type == "message":
            for part in _field(item, "content") or []:
                if _field(part, "type") != "output_text":
                    continue
                text = _field(part, "text")
                if isinstance(text, str):
                    text_parts.append(text)
                for annotation in _field(part, "annotations") or []:
                    citation = _citation(annotation)
                    if citation is not None:
                        citations.append(citation)

    answer_text = "".join(text_parts)
    if not answer_text:
        fallback_text = _field(raw, "output_text")
        if isinstance(fallback_text, str):
            answer_text = fallback_text

    raw_usage = _field(raw, "usage")
    web_search_calls, calls_source = _web_search_calls(
        raw_usage=raw_usage,
        output_present=raw_output is not None,
        web_search_call_items=web_search_call_items,
        search_action_items=search_action_items,
        search_queries=search_queries,
    )

    return WebSearchAnswer(
        answer_text=answer_text,
        citations=tuple(citations),
        search_queries=tuple(search_queries),
        usage=_usage(raw_usage),
        model=_field(raw, "model") or model,
        provider=provider,
        web_search_calls=web_search_calls,
        web_search_calls_source=calls_source,
    )


def _is_search_action(item: Any) -> bool:
    """Return True when a ``web_search_call`` item is a billable search."""
    action = _field(item, "action")
    if action is None:
        return True
    action_type = _field(action, "type")
    return action_type is None or action_type == "search"


def _usage_web_search_count(raw_usage: Any) -> int | None:
    if raw_usage is None:
        return None
    containers = (
        raw_usage,
        _field(raw_usage, "server_tool_use"),
        _field(raw_usage, "prompt_tokens_details"),
        _field(raw_usage, "input_tokens_details"),
    )
    for container in containers:
        if container is None:
            continue
        for name in ("web_search_calls", "web_search_requests"):
            value = _field(container, name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
    return None


def _web_search_calls(
    *,
    raw_usage: Any,
    output_present: bool,
    web_search_call_items: int,
    search_action_items: int,
    search_queries: list[str],
) -> tuple[int | None, str | None]:
    usage_count = _usage_web_search_count(raw_usage)
    if usage_count is not None:
        return usage_count, CALLS_SOURCE_RESPONSE
    if web_search_call_items > 0:
        return search_action_items, CALLS_SOURCE_RESPONSE
    if output_present or search_queries:
        return len(search_queries), CALLS_SOURCE_PROXY
    return None, None


def _search_queries(item: Any) -> list[str]:
    action = _field(item, "action")
    if action is None:
        return []
    queries = _field(action, "queries")
    if isinstance(queries, (list, tuple)):
        return [q for q in queries if isinstance(q, str)]
    single = _field(action, "query")
    if isinstance(single, str):
        return [single]
    return []


def _citation(annotation: Any) -> WebCitation | None:
    if _field(annotation, "type") != "url_citation":
        return None
    url = _field(annotation, "url")
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        normalized_url = normalize_url(url)
    except ValueError:
        # Non-http(s) annotation URLs are kept as-is instead of failing the answer.
        normalized_url = url.strip()
    title = _field(annotation, "title")
    return WebCitation(
        url=url,
        normalized_url=normalized_url,
        title=title if isinstance(title, str) else "",
        start_index=_optional_int(_field(annotation, "start_index")),
        end_index=_optional_int(_field(annotation, "end_index")),
    )


def _optional_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _usage(raw_usage: Any) -> Usage:
    if raw_usage is None:
        return Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    prompt_tokens = _token_count(raw_usage, "prompt_tokens", "input_tokens")
    completion_tokens = _token_count(raw_usage, "completion_tokens", "output_tokens")
    total = _field(raw_usage, "total_tokens")
    total_tokens = int(total) if total is not None else prompt_tokens + completion_tokens
    return Usage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
    )


def _token_count(obj: Any, *names: str) -> int:
    for name in names:
        value = _field(obj, name)
        if value is not None:
            return int(value)
    return 0


__all__ = [
    "API_KEY_ENV",
    "CALLS_SOURCE_PROXY",
    "CALLS_SOURCE_RESPONSE",
    "DEFAULT_BACKOFF_BASE",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_TIMEOUT",
    "PROVIDER_NAME",
    "TRACKING_QUERY_PARAMS",
    "TRACKING_QUERY_PREFIXES",
    "OpenAIWebSearchClient",
    "WebCitation",
    "WebSearchAnswer",
    "normalize_url",
]
