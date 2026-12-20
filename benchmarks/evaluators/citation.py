"""Corrected citation extraction for generated answers (T4-3).

This module replaces the vendored upstream ``extract_citations_new`` parser
with a deterministic, rule-based extractor that keeps one record per sentence.
It fixes the upstream defects recorded in ``docs/upstream-audit.md`` §12.2:

- B9: ``[1, 2, 3]`` bracket-comma citations are recognized; every number in
  the bracket group is extracted instead of only the first.
- B7: citation ``0`` is always invalid and is never mapped to the last source.
- Out-of-range citations (``< 1`` or ``> n_sources``) are recorded as invalid
  and ignored by evaluation instead of raising or subtracting an index.

Supported citation forms are ``[1]``, ``[2][3]`` and ``[1, 2, 3]`` (ASCII
square brackets, integers separated by commas, optional whitespace). Every
valid/invalid number keeps its order of appearance and duplicates are kept.
Only ASCII square brackets are recognized: full-width brackets such as
``【1】`` are a known limitation and are ignored (future work).

Sentence splitting is deliberately independent of nltk data: paragraphs are
split on blank lines, internal whitespace is collapsed, and sentences are
split at ``.``, ``!`` or ``?`` followed by whitespace. Sentence indices are
zero-based and continue across paragraphs so order is preserved. Unlike
``nltk.sent_tokenize``, abbreviations and closing quotes are not special-cased.

The vendored upstream parser remains available unchanged through
:func:`extract_citations_legacy` for differential tests. Calling it requires
the nltk ``punkt_tab`` English data package.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from qigeo.adapters.upstream_metrics import extract_citations_new

_CITATION_GROUP_RE = re.compile(r"\[(\s*\d+(?:\s*,\s*\d+)*\s*)\]")
_DIGITS_RE = re.compile(r"\d+")
_PARAGRAPH_SEPARATOR_RE = re.compile(r"\n\s*\n")
_SENTENCE_SEPARATOR_RE = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class SentenceCitation:
    """Citations found in one sentence of a generated answer.

    Attributes:
        index: Zero-based sentence index in document order across paragraphs.
        text: Sentence text with surrounding whitespace stripped.
        citations: Valid citation numbers in order of appearance. Duplicates
            are preserved (for example ``[1][1]`` yields ``(1, 1)``).
        invalid_citations: Invalid citation numbers in order of appearance.
            ``0`` is always invalid; when ``n_sources`` is given, numbers
            greater than ``n_sources`` are invalid as well.
    """

    index: int
    text: str
    citations: tuple[int, ...]
    invalid_citations: tuple[int, ...]


def _split_sentences(text: str) -> list[str]:
    """Split *text* into normalized sentences without using nltk data."""
    if not text or not text.strip():
        return []
    sentences: list[str] = []
    for paragraph in _PARAGRAPH_SEPARATOR_RE.split(text):
        normalized = _WHITESPACE_RE.sub(" ", paragraph).strip()
        if not normalized:
            continue
        for sentence in _SENTENCE_SEPARATOR_RE.split(normalized):
            stripped = sentence.strip()
            if stripped:
                sentences.append(stripped)
    return sentences


def _extract_numbers(sentence: str, n_sources: int | None) -> tuple[list[int], list[int]]:
    """Return ``(valid, invalid)`` citation numbers found in *sentence*."""
    valid: list[int] = []
    invalid: list[int] = []
    for match in _CITATION_GROUP_RE.finditer(sentence):
        for digits in _DIGITS_RE.findall(match.group(1)):
            number = int(digits)
            if number == 0 or (n_sources is not None and number > n_sources):
                invalid.append(number)
            else:
                valid.append(number)
    return valid, invalid


def extract_citations(text: str, *, n_sources: int | None = None) -> tuple[SentenceCitation, ...]:
    """Extract citations per sentence from a generated answer.

    Args:
        text: Answer text to parse.
        n_sources: Number of sources in the item's fixed pool. When given,
            citation numbers outside ``1..n_sources`` are recorded in
            ``invalid_citations`` instead of ``citations``. ``None`` applies
            no upper bound, but ``0`` is still invalid.

    Returns:
        A tuple of :class:`SentenceCitation` in answer order. Sentences with
        no citations are retained with empty tuples so their indices stay
        aligned with the answer. Empty or whitespace-only text returns ``()``.

    Raises:
        ValueError: If *n_sources* is negative.

    Known limitation:
        Full-width brackets (``【1】``) are not recognized.
    """
    if n_sources is not None and n_sources < 0:
        raise ValueError("n_sources must be non-negative")
    results: list[SentenceCitation] = []
    for index, sentence in enumerate(_split_sentences(text)):
        valid, invalid = _extract_numbers(sentence, n_sources)
        results.append(
            SentenceCitation(
                index=index,
                text=sentence,
                citations=tuple(valid),
                invalid_citations=tuple(invalid),
            )
        )
    return tuple(results)


def extract_citations_legacy(text: str) -> list[list[tuple[list[str], str, list[int]]]]:
    """Run the vendored upstream parser unchanged for differential tests.

    Wraps ``qigeo.adapters.upstream_metrics.extract_citations_new``, which
    returns ``[[(tokens, sentence, citation_numbers), ...], ...]`` grouped by
    paragraph. It requires the nltk ``punkt_tab`` English data package.

    Upstream behavior differs from :func:`extract_citations` in the ways
    listed in the module docstring (for example ``[1, 2, 3]`` yields ``[]``
    and citation ``0`` is returned as ``0``).
    """
    return extract_citations_new(text)


__all__ = [
    "SentenceCitation",
    "extract_citations",
    "extract_citations_legacy",
]
