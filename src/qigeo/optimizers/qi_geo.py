"""QI-GEO optimizer stub (T5-5).

QI-GEO is the treatment method of this benchmark, but its algorithm is not
implemented in Phase 5 (``documents/plan.md`` §9). The class exists so the
registry and runner can address the method by name, and it keeps the
data-leak boundary explicit: :class:`QiGeoOptimizer` has no method, parameter,
or field that accepts an evaluation query.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.registry import register_optimizer

if TYPE_CHECKING:
    from qigeo.llm.base import LLMClient

_NOT_IMPLEMENTED_MESSAGE = "QI-GEO is out of scope for this phase"


class QiGeoOptimizer:
    """Stub for Query-Implied GEO (T5-5).

    ``optimize`` always raises :class:`NotImplementedError`; the QI-GEO
    algorithm is out of scope for this phase (``documents/plan.md`` §9).
    """

    name = "qi_geo"

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Raise :class:`NotImplementedError` for the out-of-scope QI-GEO method."""
        raise NotImplementedError(_NOT_IMPLEMENTED_MESSAGE)


def _make_qi_geo_factory(*, llm: LLMClient | None = None) -> QiGeoOptimizer:
    """Create a :class:`QiGeoOptimizer`, accepting and ignoring an LLM client.

    Accepting ``llm`` lets the runner construct every optimizer through the
    same call shape (``get_optimizer("qi_geo", llm=client)``) while
    ``get_optimizer("qi_geo")`` still works with no arguments.
    """
    return QiGeoOptimizer()


register_optimizer("qi_geo")(_make_qi_geo_factory)


__all__ = ["QiGeoOptimizer"]
