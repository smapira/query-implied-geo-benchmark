"""Deterministic fake LLM client for tests and offline smoke runs."""

from __future__ import annotations

import hashlib
import json

from qigeo.llm.base import LLMResponse, Usage

PROVIDER_NAME = "fake"


class FakeLLMClient:
    """Return outputs derived from the SHA-256 of the request parameters.

    The same request (prompt, system, model, temperature, n, max_tokens)
    always produces the same ``n`` texts, with no network access. Token usage
    is reported as zeros.
    """

    provider = PROVIDER_NAME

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
        payload = json.dumps(
            {
                "prompt": prompt,
                "system": system,
                "model": model,
                "temperature": temperature,
                "n": n,
                "max_tokens": max_tokens,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        texts = tuple(f"[fake:{model}:{index + 1}] {digest}" for index in range(n))
        return LLMResponse(
            texts=texts,
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
            model=model,
            provider=self.provider,
        )


__all__ = ["PROVIDER_NAME", "FakeLLMClient"]
