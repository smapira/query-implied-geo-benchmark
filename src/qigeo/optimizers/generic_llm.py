"""Generic LLM optimizer (T5-5): an untargeted LLM rewrite baseline.

This is Baseline A of ``README.md`` §4.2: a general-purpose LLM rewrite that
uses neither search-query guidance nor the upstream GEO prompt assets. The
prompt is self-authored and receives only the document text; the evaluation
query is unavailable by construction (``documents/plan.md`` §9, T5-1).
"""

from __future__ import annotations

from qigeo.adapters.code_fence import extract_code_fence
from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.registry import register_optimizer

# Same completion budget as the upstream GEO methods
# (``original_geo.MAX_TOKENS``) so every optimizer shares one generation limit.
MAX_TOKENS = 3192

PROMPT_TEMPLATE = """\
You are an expert editor improving a document for clarity, structure, and completeness.

Rewrite the source document below so that:
1. The writing is clear, concise, and easy to understand.
2. The structure and logical flow between sections are improved.
3. The coverage of the existing content is more complete without inventing facts
   or adding unsupported claims.
4. The original meaning and any existing citations are preserved.

Do not add commentary before or after the revised document. Return only the
revised document inside a triple-backtick code block.

--- BEGIN SOURCE DOCUMENT ---
{document}
--- END SOURCE DOCUMENT ---
"""


def build_prompt(document_text: str) -> str:
    """Return the generic optimization prompt with *document_text* embedded."""
    return PROMPT_TEMPLATE.format(document=document_text)


@register_optimizer("generic_llm")
class GenericLlmOptimizer:
    """Rewrite a document with a general-purpose LLM optimization prompt (T5-5)."""

    name = "generic_llm"

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Rewrite *document* using the generic prompt.

        The prompt contains only the generic editing instructions and the
        document text; the evaluation query is never available to the
        optimizer. When the response contains no extractable text, *document*
        is returned unchanged.
        """
        prompt = build_prompt(document.text)
        response = self._llm.complete(
            prompt=prompt,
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


__all__ = ["MAX_TOKENS", "PROMPT_TEMPLATE", "GenericLlmOptimizer", "build_prompt"]
