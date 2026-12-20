"""Diagnostic intermediate representation for QI-GEO stages 01-06 (issues #8-#9).

Diagnostics may include excerpts of the target article, so they are designed
to be written only under ``experiments/`` (protocol §9.2). This module provides
JSON-compatible serialization for all implemented stages; writing to
``diagnostics_dir`` is deferred to issue #10.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from qigeo.optimizers.qi_geo.blocks import DocumentExtraction
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.coref import CoreferenceResult
from qigeo.optimizers.qi_geo.expansion import GraphExpansionResult
from qigeo.optimizers.qi_geo.gaps import InformationGapResult
from qigeo.optimizers.qi_geo.mapping import KnowledgeGraphMappingResult
from qigeo.optimizers.qi_geo.relations import RelationExtractionResult


@dataclass(frozen=True)
class QiGeoDiagnostics:
    """All intermediate results of the implemented QI-GEO stages (01-06)."""

    source_id: str
    text_chars: int
    config: QiGeoConfig
    extraction: DocumentExtraction
    coreference: CoreferenceResult
    relations: RelationExtractionResult
    mapping: KnowledgeGraphMappingResult
    expansion: GraphExpansionResult
    gaps: InformationGapResult

    @property
    def extraction_fallback(self) -> bool:
        """Whether stage 01 used the single-block fallback."""
        return self.extraction.extraction_fallback

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-compatible diagnostics data."""
        return {
            "source_id": self.source_id,
            "text_chars": self.text_chars,
            "config": self.config.to_dict(),
            "extraction_fallback": self.extraction.extraction_fallback,
            "extraction": self.extraction.to_dict(),
            "coreference": self.coreference.to_dict(),
            "relations": self.relations.to_dict(),
            "mapping": self.mapping.to_dict(),
            "expansion": self.expansion.to_dict(),
            "gaps": self.gaps.to_dict(),
        }

    def to_json(self, *, indent: int | None = None) -> str:
        """Serialize diagnostics as JSON for experiment output."""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=indent)


__all__ = ["QiGeoDiagnostics"]
