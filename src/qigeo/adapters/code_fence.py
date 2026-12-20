"""Extract the updated document from an LLM response (T5-4).

This module ports the fence-extraction logic of the nested ``get_summary``
helper in upstream ``src/geo_functions.py:call_gpt`` (commit
``c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888``). The upstream helper is embedded
in the OpenAI cache loop, so only the text-extraction rules are reproduced.
"""

from __future__ import annotations

_FENCE = "```"


def extract_code_fence(text: str) -> str:
    """Return the optimized text contained in *text*.

    Behaviour:

    - When *text* contains a fenced block (```` ``` ```` ... ```` ``` ````),
      the content of the last fenced block is returned with surrounding
      whitespace stripped.
    - A single fence marker without a closing marker is treated as an opening
      fence; the text after it is stripped and used as the extracted content.
    - When *text* has no fence marker, it is returned unchanged (no strip).
    - If the extracted text starts with ``updated`` (case-insensitive), its
      first line is removed. When removing that line would leave nothing, the
      extracted text is kept as is, so ``"```\\nUpdated text\\n```"`` yields
      ``"Updated text"``.
    - Empty or whitespace-only input, or an empty extracted block, returns
      ``""``. Callers such as
      :class:`qigeo.optimizers.original_geo.OriginalGeoOptimizer` treat an empty
      result as a failed optimization and return the original document.

    Differences from upstream ``get_summary``:

    - Upstream applies the ``b - a < 50`` heuristic to short fenced blocks,
      which can drop the closing fence and leave fence markers in the result.
      This port always extracts a paired fenced block as a block.
    - Upstream strips unfenced responses (``tex[a:].strip()`` with ``a = 0``);
      this port returns unfenced responses unchanged.
    - Upstream returns the raw response when extraction produces no text; this
      port returns ``""`` so the optimizer can substitute the original document.
    - Upstream collapses ``"```\\n```"`` before scanning; here an empty fenced
      block simply produces ``""``.
    """
    if not text.strip():
        return ""

    closing_index = text.rfind(_FENCE)
    if closing_index == -1:
        extracted = text
    else:
        opening_index = text.rfind(_FENCE, 0, closing_index)
        if opening_index == -1:
            extracted = text[closing_index + len(_FENCE) :].strip()
        else:
            extracted = text[opening_index + len(_FENCE) : closing_index].strip()

    if extracted.lower().startswith("updated"):
        remaining = "\n".join(extracted.splitlines()[1:])
        if remaining:
            extracted = remaining

    return extracted
