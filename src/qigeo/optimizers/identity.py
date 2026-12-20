"""Identity optimizer (T5-3): the unoptimized baseline."""

from __future__ import annotations

from typing import TYPE_CHECKING

from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.registry import register_optimizer

if TYPE_CHECKING:
    from qigeo.llm.base import LLMClient


class IdentityOptimizer:
    """Return every document unchanged without calling an LLM.

    This is the baseline for measuring optimization gains: the output text is
    identical to the input text and the optimizer never touches an LLM client.
    """

    name = "identity"

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Return *document* unchanged."""
        return document


def _make_identity_factory(*, llm: LLMClient | None = None) -> IdentityOptimizer:
    """Create an :class:`IdentityOptimizer`, accepting and ignoring an LLM client.

    Accepting ``llm`` lets the runner construct every optimizer through the
    same call shape (``get_optimizer("identity", llm=client)``) while
    ``get_optimizer("identity")`` still works with no arguments. The identity
    baseline never calls the LLM.
    """
    return IdentityOptimizer()


register_optimizer("identity")(_make_identity_factory)


__all__ = ["IdentityOptimizer"]
