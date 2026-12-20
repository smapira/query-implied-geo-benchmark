"""Shared retry classification for the OpenAI-backed LLM clients."""

from __future__ import annotations

import openai


def is_retryable(exc: Exception) -> bool:
    """Return True only for 429, 5xx, and timeout failures."""
    if isinstance(exc, (openai.APITimeoutError, TimeoutError)):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code == 429 or 500 <= status_code <= 599
    return isinstance(exc, (openai.RateLimitError, openai.InternalServerError))
