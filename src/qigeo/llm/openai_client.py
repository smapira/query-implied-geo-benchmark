"""OpenAI-compatible chat completions client.

Uses the current ``openai`` SDK (``OpenAI().chat.completions.create``) and
works with any endpoint implementing the OpenAI chat completions API. The
endpoint is selected by the ``base_url`` argument or the ``OPENAI_BASE_URL``
environment variable; the model name is never hardcoded.

API keys are validated when the client is constructed, not at import time.
Only HTTP 429, 5xx, and timeout failures are retried with exponential
backoff, up to ``max_attempts`` total attempts. Other 4xx responses fail
immediately.

Completion token budget field
-----------------------------

The :class:`~qigeo.llm.base.LLMClient` protocol always uses ``max_tokens`` as
the budget argument (and as part of the cache key). The JSON field sent to
the OpenAI-compatible API is controlled by ``max_tokens_param``:

- ``"max_completion_tokens"``: always send the budget as
  ``max_completion_tokens`` (required by current OpenAI models).
- ``"max_tokens"``: always send the legacy ``max_tokens`` field (for
  endpoints that do not accept ``max_completion_tokens``).
- ``"auto"`` (default): start with ``max_completion_tokens``. If the endpoint
  answers with HTTP 400 whose message names both fields (the
  "Unsupported parameter ... use ... instead" case), retry once with the
  other field, remember that choice for the model, and keep using it for
  later requests. The fallback does not consume one of ``max_attempts``.

Explicit modes never fall back: a 400 with a violating parameter name fails
immediately. A 400 that does not name both budget fields also fails
immediately in every mode.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

import openai
from openai import OpenAI

from qigeo.llm.base import LLMRequestError, LLMResponse, MissingApiKeyError, Usage

PROVIDER_NAME = "openai_compatible"
DEFAULT_TIMEOUT = 120.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE = 1.0
API_KEY_ENV = "OPENAI_API_KEY"
BASE_URL_ENV = "OPENAI_BASE_URL"
AUTO_MAX_TOKENS_PARAM = "auto"
MAX_COMPLETION_TOKENS_PARAM = "max_completion_tokens"
MAX_TOKENS_PARAM = "max_tokens"
DEFAULT_MAX_TOKENS_PARAM = AUTO_MAX_TOKENS_PARAM
SUPPORTED_MAX_TOKENS_PARAMS = frozenset(
    {AUTO_MAX_TOKENS_PARAM, MAX_COMPLETION_TOKENS_PARAM, MAX_TOKENS_PARAM}
)


class OpenAICompatibleClient:
    """LLM client for OpenAI-compatible chat completions endpoints."""

    provider = PROVIDER_NAME

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        max_tokens_param: str = DEFAULT_MAX_TOKENS_PARAM,
        sleep: Callable[[float], None] = time.sleep,
        client: Any | None = None,
    ) -> None:
        resolved_api_key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
        if not resolved_api_key or not resolved_api_key.strip():
            raise MissingApiKeyError(
                f"{API_KEY_ENV} is not set; export {API_KEY_ENV} or pass api_key explicitly."
            )
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if max_tokens_param not in SUPPORTED_MAX_TOKENS_PARAMS:
            supported = ", ".join(sorted(SUPPORTED_MAX_TOKENS_PARAMS))
            raise ValueError(
                f"max_tokens_param must be one of ({supported}), got {max_tokens_param!r}"
            )

        resolved_base_url = base_url if base_url is not None else os.environ.get(BASE_URL_ENV)
        if resolved_base_url is not None:
            resolved_base_url = resolved_base_url.strip() or None

        self._timeout = timeout
        self._max_attempts = max_attempts
        self._backoff_base = backoff_base
        self._sleep = sleep
        self._max_tokens_param = max_tokens_param
        # Auto mode remembers the fallback field per model.
        self._auto_token_fields: dict[str, str] = {}

        if client is None:
            sdk_kwargs: dict[str, Any] = {
                "api_key": resolved_api_key,
                "timeout": timeout,
                # Our retry loop is the single retry policy (C4).
                "max_retries": 0,
            }
            if resolved_base_url is not None:
                sdk_kwargs["base_url"] = resolved_base_url
            client = OpenAI(**sdk_kwargs)
        self._client = client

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
        messages: list[dict[str, str]] = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        token_field = self._token_field_for(model)
        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "n": n,
            token_field: max_tokens,
        }

        last_error: Exception | None = None
        fallback_attempted = False
        attempt = 0
        while attempt < self._max_attempts:
            attempt += 1
            try:
                raw = self._client.chat.completions.create(**request_kwargs)
            except (openai.APIError, TimeoutError) as exc:
                if (
                    self._max_tokens_param == AUTO_MAX_TOKENS_PARAM
                    and not fallback_attempted
                    and _is_token_parameter_400(exc)
                ):
                    fallback_attempted = True
                    other_field = (
                        MAX_TOKENS_PARAM
                        if token_field == MAX_COMPLETION_TOKENS_PARAM
                        else MAX_COMPLETION_TOKENS_PARAM
                    )
                    self._auto_token_fields[model] = other_field
                    del request_kwargs[token_field]
                    token_field = other_field
                    request_kwargs[token_field] = max_tokens
                    # Parameter adaptation is not a transient retry attempt.
                    attempt -= 1
                    continue
                last_error = exc
                if not _is_retryable(exc):
                    raise LLMRequestError(
                        f"LLM request failed with non-retryable error: {exc}"
                    ) from exc
                if attempt < self._max_attempts:
                    self._sleep(self._backoff_base * (2 ** (attempt - 1)))
                    continue
            else:
                return _to_llm_response(raw, model=model, provider=self.provider)

        raise LLMRequestError(
            f"LLM request failed after {self._max_attempts} attempts: {last_error}"
        ) from last_error

    def _token_field_for(self, model: str) -> str:
        if self._max_tokens_param != AUTO_MAX_TOKENS_PARAM:
            return self._max_tokens_param
        return self._auto_token_fields.get(model, MAX_COMPLETION_TOKENS_PARAM)


def _is_token_parameter_400(exc: Exception) -> bool:
    """Return True for a 400 error naming both budget parameter fields."""
    if getattr(exc, "status_code", None) != 400:
        return False
    message = str(exc).lower()
    return "max_tokens" in message and "max_completion_tokens" in message


def _is_retryable(exc: Exception) -> bool:
    """Return True only for 429, 5xx, and timeout failures."""
    if isinstance(exc, (openai.APITimeoutError, TimeoutError)):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code == 429 or 500 <= status_code <= 599
    return isinstance(exc, (openai.RateLimitError, openai.InternalServerError))


def _to_llm_response(raw: Any, *, model: str, provider: str) -> LLMResponse:
    """Convert an SDK chat completion object into an :class:`LLMResponse`."""
    choices = getattr(raw, "choices", None) or []
    if not choices:
        raise LLMRequestError("LLM response contained no choices")

    texts = tuple(_choice_text(choice) for choice in choices)

    raw_usage = getattr(raw, "usage", None)
    if raw_usage is None:
        usage = Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    else:
        prompt_tokens = int(getattr(raw_usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(raw_usage, "completion_tokens", 0) or 0)
        total_tokens = getattr(raw_usage, "total_tokens", None)
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens
        usage = Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=int(total_tokens),
        )

    return LLMResponse(
        texts=texts,
        usage=usage,
        model=getattr(raw, "model", None) or model,
        provider=provider,
    )


def _choice_text(choice: Any) -> str:
    message = getattr(choice, "message", None)
    content = getattr(message, "content", None) if message is not None else None
    if content is None:
        return ""
    return content if isinstance(content, str) else str(content)


__all__ = [
    "API_KEY_ENV",
    "AUTO_MAX_TOKENS_PARAM",
    "BASE_URL_ENV",
    "DEFAULT_BACKOFF_BASE",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_MAX_TOKENS_PARAM",
    "DEFAULT_TIMEOUT",
    "MAX_COMPLETION_TOKENS_PARAM",
    "MAX_TOKENS_PARAM",
    "PROVIDER_NAME",
    "SUPPORTED_MAX_TOKENS_PARAMS",
    "OpenAICompatibleClient",
]
