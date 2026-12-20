"""Citation Rate metric for generated answers (T4-8).

Citation Rate is the fraction of answers for a query in which the target
source document is cited.

Specification:
    - ``target_index`` is the zero-based source index from GEO-Bench
      (``BenchItem.target_index``); the corresponding 1-based citation number
      is ``target_index + 1``.
    - ``answers`` accepts :class:`GeneratedAnswer` objects, plain answer
      strings, or a mix. When ``target_index`` is omitted it is inferred from
      the :class:`GeneratedAnswer` entries, which must all agree.
    - An answer is counted as citing the target when at least one sentence
      contains the target citation number as a valid citation after
      :func:`benchmarks.evaluators.citation.extract_citations` filtering.
      Invalid numbers (``0`` or outside ``1..n_sources`` when ``n_sources`` is
      given) never count as citing anything.
    - An empty ``answers`` iterable does not divide by zero: the result has
      ``rate=0.0, cited=0, total=0, skipped=True``.
    - Every non-empty answer, including an empty string, is counted in
      ``total``; empty strings are simply uncited.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from benchmarks.evaluators.answer_generator import GeneratedAnswer
from benchmarks.evaluators.citation import extract_citations


@dataclass(frozen=True)
class CitationRateResult:
    """Result of :func:`citation_rate`.

    Attributes:
        rate: ``cited / total`` when ``total > 0``, otherwise ``0.0``.
        cited: Number of answers whose valid citations include the target.
        total: Number of answers scored (``0`` only when skipped).
        skipped: ``True`` when no answers were provided (``total == 0``).
    """

    rate: float
    cited: int
    total: int
    skipped: bool


def _validate_target_index(target_index: int, n_sources: int | None) -> None:
    if target_index < 0:
        raise ValueError(f"target_index must be non-negative, got {target_index}")
    if n_sources is not None and target_index >= n_sources:
        raise ValueError(
            f"target_index {target_index} is outside n_sources={n_sources} "
            "(expected 0 <= target_index < n_sources)"
        )


def _resolve_target_index(
    answers: list[GeneratedAnswer | str],
    target_index: int | None,
) -> int:
    generated: list[GeneratedAnswer] = []
    for answer in answers:
        if isinstance(answer, GeneratedAnswer):
            generated.append(answer)
        elif not isinstance(answer, str):
            raise TypeError(
                f"answers must contain GeneratedAnswer or str, found {type(answer).__name__}"
            )
    if not generated:
        if target_index is None:
            raise ValueError("target_index is required when answers are plain text")
        return target_index
    indices = {answer.target_index for answer in generated}
    if len(indices) != 1:
        raise ValueError(f"GeneratedAnswer entries disagree on target_index: {sorted(indices)}")
    inferred = indices.pop()
    if target_index is not None and target_index != inferred:
        raise ValueError(
            f"target_index={target_index} does not match GeneratedAnswer.target_index={inferred}"
        )
    return inferred


def citation_rate(
    answers: Iterable[GeneratedAnswer | str],
    *,
    target_index: int | None = None,
    n_sources: int | None = None,
) -> CitationRateResult:
    """Return the fraction of answers that cite the target source document.

    Args:
        answers: Generated answers for one query, either
            :class:`GeneratedAnswer` instances or plain answer strings.
        target_index: Zero-based index of the target source. May be omitted
            when :class:`GeneratedAnswer` entries carry it; required for
            plain strings.
        n_sources: Number of sources in the item's fixed pool. When given,
            citation numbers outside ``1..n_sources`` are treated as invalid
            rather than valid citations.

    Returns:
        :class:`CitationRateResult` with ``rate``, ``cited``, ``total`` and
        ``skipped``. For an empty answer list, ``rate`` is ``0.0`` and
        ``skipped`` is ``True``; no zero-division error is raised.

    Raises:
        ValueError: If ``target_index`` is negative, out of range for
            ``n_sources``, missing when needed, or conflicts with
            ``GeneratedAnswer.target_index``; or if ``n_sources`` is negative.
        TypeError: If an element of ``answers`` is not a
            :class:`GeneratedAnswer` or ``str``.
    """
    if n_sources is not None and n_sources < 0:
        raise ValueError("n_sources must be non-negative")

    answer_list = list(answers)
    if not answer_list:
        if target_index is not None:
            _validate_target_index(target_index, n_sources)
        return CitationRateResult(rate=0.0, cited=0, total=0, skipped=True)

    resolved_target = _resolve_target_index(answer_list, target_index)
    _validate_target_index(resolved_target, n_sources)
    target_citation = resolved_target + 1

    cited = 0
    for answer in answer_list:
        text = answer.text if isinstance(answer, GeneratedAnswer) else answer
        sentences = extract_citations(text, n_sources=n_sources)
        if any(target_citation in sentence.citations for sentence in sentences):
            cited += 1

    total = len(answer_list)
    return CitationRateResult(
        rate=cited / total,
        cited=cited,
        total=total,
        skipped=False,
    )


__all__ = [
    "CitationRateResult",
    "citation_rate",
]
