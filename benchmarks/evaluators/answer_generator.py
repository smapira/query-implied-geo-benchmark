"""Answer generation over the fixed source pool (T4-2).

Reimplements answer generation for GEO-Bench's fixed ``sources`` pool. The
prompt template is the vendored upstream ``answer_prompt.txt`` loaded through
:func:`qigeo.adapters.upstream_prompts.load_answer_prompt`, and each source
contributes its ``cleaned_text``. No web search, fetching, or page cleaning
happens in this module.

Differences from upstream ``src/generative_le.py`` (``docs/implementation-plan.md``
§3):

- C9: the full source text is passed without the 8,000-character truncation.
- C10: each source body is the dataset's ``cleaned_text``; no GPT-3.5
  ``clean_source_gpt35`` pass is applied.
- C11: the default temperature is 0.7 (paper value) instead of upstream 0.5.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchmarks.datasets.geobench import BenchItem
from qigeo.adapters.upstream_prompts import load_answer_prompt
from qigeo.llm.base import LLMClient

DEFAULT_N = 5
DEFAULT_TEMPERATURE = 0.7
DEFAULT_MAX_TOKENS = 1024


@dataclass(frozen=True)
class GeneratedAnswer:
    """One answer sampled for a benchmark item.

    Attributes:
        item_id: ``item_id`` of the benchmark item that was answered.
        target_index: ``target_index`` of that benchmark item.
        answer_index: Zero-based index of this sample among the requested ``n``.
        text: Answer text exactly as returned by the LLM, including answers
            with no citations (citation scoring treats them as zero).
        model: Model identifier returned by the LLM client.
        provider: Provider name returned by the LLM client.
    """

    item_id: str
    target_index: int
    answer_index: int
    text: str
    model: str
    provider: str


def build_answer_prompt(item: BenchItem) -> str:
    """Fill the upstream answer prompt with an item's query and fixed sources.

    The source block mirrors upstream ``generative_le.generate_answer``:
    ``### Source 1:`` ... ``### Source N:`` where ``N`` is ``len(item.sources)``,
    each followed by the source's ``cleaned_text`` (C10) with no truncation (C9).
    """
    source_text = "\n\n".join(
        f"### Source {index}:\n{source.cleaned_text}\n\n\n"
        for index, source in enumerate(item.sources, start=1)
    )
    return load_answer_prompt().format(query=item.query, source_text=source_text)


def generate_answers(
    item: BenchItem,
    *,
    llm: LLMClient,
    model: str,
    n: int = DEFAULT_N,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> list[GeneratedAnswer]:
    """Generate ``n`` answers for *item* using its fixed source pool.

    The prompt from :func:`build_answer_prompt` is sent to *llm* once with
    ``n=n``. Every returned text is preserved verbatim, including answers
    without citations, alongside the item's ``item_id`` and ``target_index``.
    """
    prompt = build_answer_prompt(item)
    response = llm.complete(
        prompt=prompt,
        model=model,
        temperature=temperature,
        n=n,
        max_tokens=max_tokens,
    )
    return [
        GeneratedAnswer(
            item_id=item.item_id,
            target_index=item.target_index,
            answer_index=answer_index,
            text=text,
            model=response.model,
            provider=response.provider,
        )
        for answer_index, text in enumerate(response.texts)
    ]


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_N",
    "DEFAULT_TEMPERATURE",
    "GeneratedAnswer",
    "build_answer_prompt",
    "generate_answers",
]
