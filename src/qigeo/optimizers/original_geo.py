"""Original GEO optimizer methods (T5-4).

Each optimizer wraps one of the nine upstream GEO optimization prompts
vendored under ``third_party/geo_optim/prompts/geo_methods/``. The upstream
functions in ``src/geo_functions.py`` call ``call_gpt(user_prompt)`` with
``COMMON_SYSTEM_PROMPT``, ``max_tokens=3192`` and one completion; this module
keeps those settings while taking the model and temperature from
:class:`OptimizationContext` and the LLM client from the constructor.
"""

from __future__ import annotations

from collections.abc import Callable

from qigeo.adapters.code_fence import extract_code_fence
from qigeo.adapters.upstream_prompts import (
    GEO_METHOD_PROMPT_NAMES,
    load_geo_method_prompt,
    load_geo_method_system_prompt,
)
from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.registry import register_optimizer

MAX_TOKENS = 3192

# Upstream builds these two prompts with an f-string and passes them to
# call_gpt without .strip(); the other seven call .format(summary=...).strip().
# The vendored templates preserve the source literals including surrounding
# whitespace, so the strip must follow the upstream call site per method.
_UNSTRIPPED_METHODS = frozenset({"fluency_optimization", "unique_words"})


def _format_user_prompt(method: str, summary: str) -> str:
    """Fill the vendored template for *method* as upstream does."""
    prompt = load_geo_method_prompt(method).format(summary=summary)
    if method in _UNSTRIPPED_METHODS:
        return prompt
    return prompt.strip()


class OriginalGeoOptimizer:
    """One of the nine original GEO optimization methods (T5-4)."""

    def __init__(self, method: str, llm: LLMClient) -> None:
        if method not in GEO_METHOD_PROMPT_NAMES:
            available = ", ".join(GEO_METHOD_PROMPT_NAMES)
            raise ValueError(f"Unknown GEO method {method!r}; available methods: {available}")
        self.method = method
        self.name = f"original_geo_{method}"
        self._llm = llm

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Rewrite *document* with the configured GEO method.

        The prompt contains only the document text and the vendored template;
        the evaluation query is never available to the optimizer. When the
        LLM response contains no extractable text, *document* is returned
        unchanged.
        """
        prompt = _format_user_prompt(self.method, document.text)
        response = self._llm.complete(
            prompt=prompt,
            system=load_geo_method_system_prompt(),
            model=context.model,
            temperature=context.temperature,
            n=1,
            max_tokens=MAX_TOKENS,
        )
        raw_text = response.texts[0] if response.texts else ""
        optimized_text = extract_code_fence(raw_text)
        if not optimized_text:
            return document
        return Document(text=optimized_text, source_id=document.source_id)


def _make_factory(method: str) -> Callable[..., OriginalGeoOptimizer]:
    def factory(*, llm: LLMClient) -> OriginalGeoOptimizer:
        return OriginalGeoOptimizer(method=method, llm=llm)

    return factory


for _method in GEO_METHOD_PROMPT_NAMES:
    register_optimizer(f"original_geo_{_method}")(_make_factory(_method))


__all__ = ["MAX_TOKENS", "OriginalGeoOptimizer"]
