"""Diagnostic representation and writer for QI-GEO stages 01-08 (issues #8-#10).

Diagnostics may include excerpts of the target article, so the optimizer writes
them only when a ``diagnostics_dir`` is configured (expected to be under
``experiments/`` per protocol §9.2). ``diagnostics_dir=None`` writes nothing.
Each run writes one JSON file at
``<diagnostics_dir>/qi_geo/<sanitized source_id>.json`` containing blocks,
coreference, relations, KG mapping, expansion, intents, gaps, ranking, edit
attempts and diffs, guardrail checks, discard reasons, and LLM call
counts/usage.
:class:`QiGeoOptimizer.optimize` still returns a
:class:`~qigeo.optimizers.base.Document`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qigeo.optimizers.qi_geo._common import LLMCallTotals
from qigeo.optimizers.qi_geo.blocks import DocumentExtraction
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.coref import CoreferenceResult
from qigeo.optimizers.qi_geo.edits import AnchoredEditResult
from qigeo.optimizers.qi_geo.expansion import GraphExpansionResult
from qigeo.optimizers.qi_geo.gaps import InformationGapResult
from qigeo.optimizers.qi_geo.intents import SearchIntentResult
from qigeo.optimizers.qi_geo.mapping import KnowledgeGraphMappingResult
from qigeo.optimizers.qi_geo.ranking import GapRankingResult
from qigeo.optimizers.qi_geo.relations import RelationExtractionResult

_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MAX_FILENAME_STEM = 200


@dataclass(frozen=True)
class QiGeoDiagnostics:
    """All intermediate results of the implemented QI-GEO stages (01-08)."""

    source_id: str
    text_chars: int
    config: QiGeoConfig
    extraction: DocumentExtraction
    coreference: CoreferenceResult
    relations: RelationExtractionResult
    mapping: KnowledgeGraphMappingResult
    expansion: GraphExpansionResult
    intents: SearchIntentResult
    gaps: InformationGapResult
    ranking: GapRankingResult
    edits: AnchoredEditResult
    llm_usage: LLMCallTotals

    @property
    def extraction_fallback(self) -> bool:
        """Whether stage 01 used the single-block fallback."""
        return self.extraction.extraction_fallback

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-compatible diagnostics data."""
        final_text_chars = (
            len(self.edits.edited_text) if self.edits.edited_text is not None else self.text_chars
        )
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
            "intents": self.intents.to_dict(),
            "gaps": self.gaps.to_dict(),
            "ranking": self.ranking.to_dict(),
            "edits": self.edits.to_dict(),
            "llm_usage": self.llm_usage.to_dict(),
            "finalization": {
                "text_changed": self.edits.has_edits,
                "edited_anchor_ids": list(self.edits.edited_anchor_ids),
                "final_text_chars": final_text_chars,
            },
        }

    def to_json(self, *, indent: int | None = None) -> str:
        """Serialize diagnostics as JSON for experiment output."""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=indent)


def sanitize_source_id(source_id: str) -> str:
    """Return a filename-safe stem for *source_id*.

    Any character outside ASCII letters, digits, ``_`` and ``-`` is replaced
    with ``_`` (slashes, dots, colons, and path traversal components cannot
    survive). Empty results fall back to ``source`` and long stems are capped
    at 200 characters.
    """
    cleaned = _UNSAFE_FILENAME_RE.sub("_", source_id or "")
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "source"
    return cleaned[:_MAX_FILENAME_STEM]


def diagnostics_path(diagnostics_dir: str | os.PathLike[str], source_id: str) -> Path:
    """Return the ``qi_geo/<sanitized source_id>.json`` path under *diagnostics_dir*."""
    return Path(diagnostics_dir) / "qi_geo" / f"{sanitize_source_id(source_id)}.json"


def write_diagnostics(
    diagnostics: QiGeoDiagnostics, diagnostics_dir: str | os.PathLike[str]
) -> Path:
    """Write *diagnostics* as JSON under *diagnostics_dir* and return the path."""
    path = diagnostics_path(diagnostics_dir, diagnostics.source_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(diagnostics.to_json(indent=2) + "\n", encoding="utf-8")
    return path


__all__ = [
    "QiGeoDiagnostics",
    "diagnostics_path",
    "sanitize_source_id",
    "write_diagnostics",
]
