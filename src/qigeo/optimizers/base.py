"""Optimizer interface and data-leak prevention (T5-1).

Optimizers transform one source document at a time and receive only the
source text and run settings. The evaluation query for a benchmark item is
held by the runner (``benchmarks/runner.py``) and is used solely for answer
generation and scoring; it is never part of :class:`Document`,
:class:`OptimizationContext`, or the :class:`Optimizer` signature. This keeps
evaluation queries from leaking into optimization (``documents/plan.md`` §9).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from benchmarks.datasets.geobench import BenchItem


@dataclass(frozen=True)
class Document:
    """One source document passed to an optimizer.

    Attributes:
        text: The document body to optimize. :func:`make_document` fills this
            with the dataset source's ``cleaned_text``.
        source_id: Stable identifier in ``"<item_id>:source:<index>"`` form,
            for example ``"test:0:source:3"``. The identifier locates the
            document without carrying the evaluation query.
    """

    text: str
    source_id: str


@dataclass(frozen=True)
class OptimizationContext:
    """Run settings available to an optimizer.

    This model deliberately has no ``query`` field. The evaluation query is
    kept by the runner only and must not be reachable from optimization code
    (data-leak prevention, ``documents/plan.md`` §9).

    Attributes:
        model: Model identifier the optimizer should use.
        temperature: Sampling temperature for LLM calls.
        seed: Optional deterministic seed; ``None`` leaves sampling unseeded.
    """

    model: str
    temperature: float
    seed: int | None = None


@runtime_checkable
class Optimizer(Protocol):
    """Common interface for document optimization algorithms.

    Implementations expose a stable ``name`` and transform a single
    :class:`Document` using an :class:`OptimizationContext`. The ``optimize``
    signature has no parameter for the benchmark's evaluation query; do not add
    one (T5-1 data-leak prevention).
    """

    name: str

    def optimize(self, document: Document, context: OptimizationContext) -> Document: ...


def make_document(item: BenchItem, source_index: int) -> Document:
    """Build the optimization target document for one source of *item*.

    The returned :class:`Document` copies only ``cleaned_text`` and the source
    identifier ``"<item_id>:source:<index>"``. ``item.query`` is intentionally
    excluded so the evaluation query cannot flow into optimization.

    Raises:
        ValueError: If ``source_index`` is outside ``item.sources``.
    """
    if not 0 <= source_index < len(item.sources):
        raise ValueError(
            f"source_index {source_index} outside the {len(item.sources)} sources "
            f"of {item.item_id!r}"
        )
    return Document(
        text=item.sources[source_index].cleaned_text,
        source_id=f"{item.item_id}:source:{source_index}",
    )


def make_context(
    *,
    model: str,
    temperature: float,
    seed: int | None = None,
) -> OptimizationContext:
    """Create an :class:`OptimizationContext` from explicit run settings only."""
    return OptimizationContext(model=model, temperature=temperature, seed=seed)


__all__ = [
    "Document",
    "OptimizationContext",
    "Optimizer",
    "make_context",
    "make_document",
]
