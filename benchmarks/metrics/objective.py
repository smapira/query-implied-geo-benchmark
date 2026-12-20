"""Paper-faithful objective metrics for generated answers (T4-4).

Implements the two objective impression metrics defined in Aggarwal et al.
(KDD 2024, arXiv:2311.09735v3, Section 2.2.1):

    Imp_wc(c_i, r)  = (sum_{s in S_ci} |s|) / (sum_{s in S_r} |s|)        (2)
    Imp_pwc(c_i, r) = (sum_{s in S_ci} |s| * exp(-pos(s) / |S|))
                      / (sum_{s in S_r} |s|)                               (3)

where ``S_r`` is all sentences of answer ``r``, ``|S|`` is the number of
sentences, and ``|s|`` is the token count of sentence ``s``. Sentence
splitting and citation extraction use the corrected E9 extractor
(:func:`benchmarks.evaluators.citation.extract_citations`), so ``[1, 2, 3]``
is recognized as three citations and invalid citation numbers are ignored.

Design choices where the paper is not explicit:

- A sentence citing multiple valid sources splits its weight equally:
  each cited source receives ``|s| / len(valid_citations)``. Duplicate
  citation numbers count separately, matching the citation occurrences.
- A sentence with no valid citation contributes 0 to every source.
- An answer with no valid citations returns all zeros, not a uniform
  distribution (contrast with the upstream fallback). A zero denominator
  (no token counts) also returns all zeros.
- ``pos(s)`` is zero-based by default (``pos_index_base=0``); pass
  ``pos_index_base=1`` to use the 1-based sentence position instead. When
  ``|S| == 1`` and ``pos=0``, ``exp(0) = 1`` so there is no decay.
- ``|s|`` defaults to the full token count from
  ``nltk.word_tokenize(sentence.text)``, including punctuation and citation
  brackets. Pass ``word_count_definition="length_ge_3"`` to count only
  tokens with length >= 3, which matches upstream ``get_num_words``
  (``len(token) > 2``). The same definition is used for the denominator.

Two modes are provided:

- ``mode="paper"`` (default) computes equations (2) and (3) as above using
  the corrected E9 extractor.
- ``mode="legacy_upstream"`` calls the vendored upstream
  ``impression_word_count_simple`` / ``impression_wordpos_count_simple``
  with the vendored ``extract_citations_new`` and returns upstream values
  unchanged (documented upstream behavior, not a claim of correctness). In
  this mode the upstream definitions are fixed: its own citation parser,
  ``get_num_words`` (tokens of length >= 3), a 0-based position with
  denominator ``|S| - 1`` when ``|S| > 1``, and the uniform fallback when
  there are no citations. ``word_count_definition`` and ``pos_index_base``
  therefore do not affect ``legacy_upstream`` results.

Paper mode calls ``nltk.word_tokenize`` and requires the ``punkt_tab``
English package. It fails with an actionable error if the local NLTK data is
missing instead of downloading it.
"""

from __future__ import annotations

import math
from typing import Literal

import nltk

from benchmarks.evaluators.citation import extract_citations
from qigeo.adapters.upstream_metrics import (
    extract_citations_new,
    impression_word_count_simple,
    impression_wordpos_count_simple,
)

ObjectiveMode = Literal["paper", "legacy_upstream"]
WordCountDefinition = Literal["all_tokens", "length_ge_3"]


def _validate_n_sources(n_sources: int) -> None:
    if n_sources < 0:
        raise ValueError("n_sources must be non-negative")


def _validate_mode(mode: str) -> None:
    if mode not in ("paper", "legacy_upstream"):
        raise ValueError(f"mode must be 'paper' or 'legacy_upstream', got {mode!r}")


def _validate_pos_index_base(pos_index_base: int) -> None:
    if pos_index_base not in (0, 1):
        raise ValueError(f"pos_index_base must be 0 or 1, got {pos_index_base}")


def _validate_word_count_definition(word_count_definition: str) -> None:
    if word_count_definition not in ("all_tokens", "length_ge_3"):
        raise ValueError(
            "word_count_definition must be 'all_tokens' or 'length_ge_3', "
            f"got {word_count_definition!r}"
        )


def _token_count(sentence: str, word_count_definition: WordCountDefinition) -> int:
    """Count tokens of *sentence* under the selected word-count definition."""
    try:
        tokens = nltk.word_tokenize(sentence)
    except LookupError as exc:
        raise RuntimeError(
            "nltk punkt_tab data (English) is required by the paper objective "
            "metrics but was not found. Install it beforehand without network "
            'access, for example: uv run python -c "import nltk; '
            "nltk.download('punkt_tab')\""
        ) from exc
    if word_count_definition == "all_tokens":
        return len(tokens)
    return sum(1 for token in tokens if len(token) >= 3)


def _paper_scores(
    text: str,
    n_sources: int,
    *,
    positional_decay: bool,
    pos_index_base: int,
    word_count_definition: WordCountDefinition,
) -> list[float]:
    """Compute normalized paper scores for equations (2) or (3)."""
    sentences = extract_citations(text, n_sources=n_sources)
    word_counts = [_token_count(sentence.text, word_count_definition) for sentence in sentences]
    total_words = sum(word_counts)
    scores = [0.0] * n_sources
    if total_words == 0:
        return scores

    sentence_count = len(sentences)
    for sentence, word_count in zip(sentences, word_counts, strict=True):
        if word_count == 0 or not sentence.citations:
            continue
        share = word_count / len(sentence.citations)
        if positional_decay:
            position = sentence.index + pos_index_base
            share *= math.exp(-position / sentence_count)
        for citation in sentence.citations:
            scores[citation - 1] += share
    return [score / total_words for score in scores]


def word_count_impression(
    text: str,
    n_sources: int = 5,
    *,
    mode: ObjectiveMode = "paper",
    word_count_definition: WordCountDefinition = "all_tokens",
) -> list[float]:
    """Return the word-count impression ``Imp_wc`` (paper equation (2)).

    Paper mode computes
    ``sum_{s in S_ci} |s| / sum_{s in S_r} |s|`` where each sentence splits
    its ``|s|`` equally across its valid citations from
    :func:`benchmarks.evaluators.citation.extract_citations`.
    Uncited sentences contribute 0; invalid citations are ignored; an answer
    with no valid citations or zero total token count returns all zeros.

    Args:
        text: Generated answer text.
        n_sources: Number of documents in the fixed pool (citation numbers
            must be in ``1..n_sources``). Must be non-negative.
        mode: ``"paper"`` for equation (2), or ``"legacy_upstream"`` to
            return the vendored upstream
            ``impression_word_count_simple`` result unchanged.
        word_count_definition: ``"all_tokens"`` (default) counts all
            ``nltk.word_tokenize`` tokens, including punctuation and brackets.
            ``"length_ge_3"`` counts only tokens of length >= 3, matching
            upstream ``get_num_words``. Ignored in ``legacy_upstream`` mode,
            where upstream always uses ``get_num_words``.

    Returns:
        A list of ``n_sources`` floats summing to 1.0 when paper mode has at
        least one valid citation and a positive denominator, otherwise all
        zeros. ``legacy_upstream`` returns upstream's list unchanged.

    Raises:
        ValueError: If ``n_sources`` is negative or an option is invalid.
        RuntimeError: In paper mode, if NLTK ``punkt_tab`` data is missing.
    """
    _validate_n_sources(n_sources)
    _validate_mode(mode)
    _validate_word_count_definition(word_count_definition)
    if mode == "legacy_upstream":
        parsed = extract_citations_new(text)
        return impression_word_count_simple(parsed, n=n_sources)
    return _paper_scores(
        text,
        n_sources,
        positional_decay=False,
        pos_index_base=0,
        word_count_definition=word_count_definition,
    )


def pawc(
    text: str,
    n_sources: int = 5,
    *,
    mode: ObjectiveMode = "paper",
    pos_index_base: int = 0,
    word_count_definition: WordCountDefinition = "all_tokens",
) -> list[float]:
    """Return the position-weighted impression ``Imp_pwc`` (paper equation (3)).

    Paper mode computes
    ``sum_{s in S_ci} |s| * exp(-pos(s) / |S|) / sum_{s in S_r} |s|`` where
    ``|S|`` is the number of sentences, each sentence splits its weighted
    ``|s|`` equally across its valid citations from
    :func:`benchmarks.evaluators.citation.extract_citations`, and uncited
    sentences contribute 0. Invalid citations are ignored; an answer with no
    valid citations or zero total token count returns all zeros.

    Args:
        text: Generated answer text.
        n_sources: Number of documents in the fixed pool (citation numbers
            must be in ``1..n_sources``). Must be non-negative.
        mode: ``"paper"`` for equation (3), or ``"legacy_upstream"`` to
            return the vendored upstream
            ``impression_wordpos_count_simple`` result unchanged.
        pos_index_base: Starting value for ``pos(s)`` in the exponent
            numerator: ``0`` (default) means ``pos(s) = sentence.index``;
            ``1`` means one-based positions. Must be 0 or 1. Ignored in
            ``legacy_upstream`` mode, where upstream fixes its own indexing.
        word_count_definition: ``"all_tokens"`` (default) counts all
            ``nltk.word_tokenize`` tokens, including punctuation and brackets.
            ``"length_ge_3"`` counts only tokens of length >= 3, matching
            upstream ``get_num_words``. Ignored in ``legacy_upstream`` mode,
            where upstream always uses ``get_num_words``.

    Returns:
        A list of ``n_sources`` floats summing to 1.0 when paper mode has at
        least one valid citation and a positive denominator, otherwise all
        zeros. ``legacy_upstream`` returns upstream's list unchanged.

    Raises:
        ValueError: If ``n_sources`` is negative or an option is invalid.
        RuntimeError: In paper mode, if NLTK ``punkt_tab`` data is missing.
    """
    _validate_n_sources(n_sources)
    _validate_mode(mode)
    _validate_pos_index_base(pos_index_base)
    _validate_word_count_definition(word_count_definition)
    if mode == "legacy_upstream":
        parsed = extract_citations_new(text)
        return impression_wordpos_count_simple(parsed, n=n_sources)
    return _paper_scores(
        text,
        n_sources,
        positional_decay=True,
        pos_index_base=pos_index_base,
        word_count_definition=word_count_definition,
    )


__all__ = [
    "ObjectiveMode",
    "WordCountDefinition",
    "pawc",
    "word_count_impression",
]
