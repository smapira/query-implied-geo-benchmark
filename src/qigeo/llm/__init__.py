"""LLM client abstractions and implementations."""

from qigeo.llm.base import (
    LLMClient,
    LLMError,
    LLMRequestError,
    LLMResponse,
    MissingApiKeyError,
    Usage,
)
from qigeo.llm.cache import CachedLLMClient
from qigeo.llm.fake import FakeLLMClient
from qigeo.llm.openai_client import OpenAICompatibleClient
from qigeo.llm.web_search import (
    OpenAIWebSearchClient,
    WebCitation,
    WebSearchAnswer,
    normalize_url,
)

__all__ = [
    "CachedLLMClient",
    "FakeLLMClient",
    "LLMClient",
    "LLMError",
    "LLMRequestError",
    "LLMResponse",
    "MissingApiKeyError",
    "OpenAICompatibleClient",
    "OpenAIWebSearchClient",
    "Usage",
    "WebCitation",
    "WebSearchAnswer",
    "normalize_url",
]
