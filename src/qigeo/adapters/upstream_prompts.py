"""Adapters for the vendored upstream GEO-optim/GEO prompt assets.

The prompt files are copied or extracted from upstream commit
``c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`` and live under
``third_party/geo_optim/prompts/``. Like ``upstream_metrics``, this module
resolves them explicitly from the repository root instead of relying on the
current working directory.

Vendored GEO method prompts (``prompts/geo_methods/{name}.txt``):

The nine upstream ``user_prompt`` templates are saved under the paper method
names. Upstream function names and ``run_geo.GEO_METHODS`` keys differ:

========================  ===============================  ====================
Vendored file stem        Upstream function                GEO_METHODS key
========================  ===============================  ====================
fluency_optimization      fluent_optimization_gpt          fluent_gpt
unique_words              unique_words_optimization_gpt     unique_words_gpt
authoritative             authoritative_optimization_mine   authoritative_mine
quotation_addition        more_quotes_mine                  more_quotes_mine
cite_sources              citing_credible_sources_mine      citing_credible_mine
easy_to_understand        simple_language_mine              simple_language_mine
technical_terms           technical_terms_mine              technical_terms_mine
statistics_addition       stats_optimization_mine           stats_optimization_gpt
keyword_stuffing          seo_optimize_mine2                seo_optimize_mine2
========================  ===============================  ====================

Each file is the exact template literal from ``src/geo_functions.py``
(including its surrounding whitespace), so it remains a verbatim substring of
``reference/geo_functions.py``. Each contains ``{summary}`` exactly once and
can be filled with ``.format(summary=...)``. Upstream applies ``.strip()`` after
formatting for seven methods; ``fluent_optimization_gpt`` and
``unique_words_optimization_gpt`` use f-strings and do not strip.

Other vendored prompts:

- ``prompts/geo_methods_system_prompt.txt``: ``COMMON_SYSTEM_PROMPT`` from
  upstream ``src/geo_functions.py``, shared as the system prompt by all nine
  GEO methods.
- ``prompts/answer_prompt.txt``: ``query_prompt`` from upstream
  ``src/generative_le.py`` with ``{query}`` and ``{source_text}``.
- ``prompts/geval/{name}.txt``: the seven G-Eval prompts copied byte-for-byte
  from upstream ``geval_prompts/``.
"""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PROMPTS_DIR = _REPO_ROOT / "third_party" / "geo_optim" / "prompts"
_GEO_METHODS_DIR = _PROMPTS_DIR / "geo_methods"
_GEVAL_DIR = _PROMPTS_DIR / "geval"
_ANSWER_PROMPT_PATH = _PROMPTS_DIR / "answer_prompt.txt"
_GEO_METHOD_SYSTEM_PROMPT_PATH = _PROMPTS_DIR / "geo_methods_system_prompt.txt"

GEO_METHOD_PROMPT_NAMES: tuple[str, ...] = (
    "fluency_optimization",
    "unique_words",
    "authoritative",
    "quotation_addition",
    "cite_sources",
    "easy_to_understand",
    "technical_terms",
    "statistics_addition",
    "keyword_stuffing",
)

GEVAL_PROMPT_NAMES: tuple[str, ...] = (
    "diversity_detailed",
    "follow_detailed",
    "influence_detailed",
    "relevance_detailed",
    "subjcount_detailed",
    "subjpos_detailed",
    "uniqueness_detailed",
)


def load_geo_method_prompt(name: str) -> str:
    """Return the vendored ``user_prompt`` template for a GEO method.

    Raises:
        KeyError: If *name* is not in ``GEO_METHOD_PROMPT_NAMES``. The message
            lists the available method names.
        FileNotFoundError: If the vendored prompt file is missing.
    """
    if name not in GEO_METHOD_PROMPT_NAMES:
        available = ", ".join(GEO_METHOD_PROMPT_NAMES)
        raise KeyError(f"Unknown GEO method prompt {name!r}; available methods: {available}")
    return (_GEO_METHODS_DIR / f"{name}.txt").read_text(encoding="utf-8")


def load_geo_method_system_prompt() -> str:
    """Return the vendored system prompt shared by the nine GEO methods.

    The file is the verbatim ``COMMON_SYSTEM_PROMPT`` string literal from
    upstream ``src/geo_functions.py`` and keeps its trailing newline.
    """
    return _GEO_METHOD_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")


def load_answer_prompt() -> str:
    """Return the vendored answer-generation prompt from ``generative_le.py``."""
    return _ANSWER_PROMPT_PATH.read_text(encoding="utf-8")


def load_geval_prompt(name: str) -> str:
    """Return a vendored G-Eval prompt by its upstream metric name.

    Raises:
        KeyError: If *name* is not in ``GEVAL_PROMPT_NAMES``. The message
            lists the available metric names.
        FileNotFoundError: If the vendored prompt file is missing.
    """
    if name not in GEVAL_PROMPT_NAMES:
        available = ", ".join(GEVAL_PROMPT_NAMES)
        raise KeyError(f"Unknown G-Eval prompt {name!r}; available names: {available}")
    return (_GEVAL_DIR / f"{name}.txt").read_text(encoding="utf-8")


__all__ = [
    "GEO_METHOD_PROMPT_NAMES",
    "GEVAL_PROMPT_NAMES",
    "load_answer_prompt",
    "load_geo_method_prompt",
    "load_geo_method_system_prompt",
    "load_geval_prompt",
]
