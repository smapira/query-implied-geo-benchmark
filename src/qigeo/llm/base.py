"""Provider-independent LLM client interfaces and error hierarchy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Usage:
    """Token usage reported by an LLM provider."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class LLMResponse:
    """Text completions and metadata returned by an LLM client."""

    texts: tuple[str, ...]
    usage: Usage
    model: str
    provider: str


@runtime_checkable
class LLMClient(Protocol):
    """Common interface implemented by every LLM client."""

    def complete(
        self,
        *,
        prompt: str,
        system: str | None = None,
        model: str,
        temperature: float,
        n: int,
        max_tokens: int,
    ) -> LLMResponse: ...


class LLMError(Exception):
    """Base class for LLM client errors."""


class MissingApiKeyError(LLMError):
    """Raised when an API key required by a client is not configured."""


class LLMRequestError(LLMError):
    """Raised when a request to an LLM provider fails."""
