"""Optimizer interfaces, registry, and implementations."""

from qigeo.optimizers.base import (
    Document,
    OptimizationContext,
    Optimizer,
    make_context,
    make_document,
)
from qigeo.optimizers.generic_llm import GenericLlmOptimizer
from qigeo.optimizers.identity import IdentityOptimizer
from qigeo.optimizers.original_geo import OriginalGeoOptimizer
from qigeo.optimizers.qi_geo import QiGeoConfig, QiGeoOptimizer
from qigeo.optimizers.registry import get_optimizer, list_optimizers, register_optimizer

__all__ = [
    "Document",
    "GenericLlmOptimizer",
    "IdentityOptimizer",
    "OptimizationContext",
    "Optimizer",
    "OriginalGeoOptimizer",
    "QiGeoConfig",
    "QiGeoOptimizer",
    "get_optimizer",
    "list_optimizers",
    "make_context",
    "make_document",
    "register_optimizer",
]
