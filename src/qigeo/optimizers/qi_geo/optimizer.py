"""QI-GEO optimizer stages 01-03 (issue #8).

This implements the input side of ``docs/live-validation-protocol.md`` §9.2:
stage 01 document extraction (deterministic, no LLM), stage 02 coreference
resolution (one LLM call per chunk), and stage 03 relation extraction (one LLM
call per chunk). Stages 04-08 are implemented in follow-up issues #9 and #10.
Until then :meth:`QiGeoOptimizer.optimize` runs stages 01-03 and returns the
original :class:`~qigeo.optimizers.base.Document` unchanged; it never returns
a partially edited document.

The class has no member or field that accepts an evaluation query (T5-1). All
prompts are built from block text and fixed instructions only. When no LLM
client is configured, construction still works for backward compatibility with
``get_optimizer("qi_geo")``; entering an LLM-requiring stage raises
:class:`QiGeoLLMRequiredError` explicitly instead of silently skipping work.
Diagnostics are kept in memory as :class:`QiGeoDiagnostics` and writing them
under ``experiments/`` is left to issue #10.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.qi_geo.blocks import DocumentExtraction, extract_blocks
from qigeo.optimizers.qi_geo.chunks import Chunk, chunk_text
from qigeo.optimizers.qi_geo.config import QiGeoConfig, parse_config
from qigeo.optimizers.qi_geo.coref import CoreferenceResult, ResolvedBlock, resolve_coreferences
from qigeo.optimizers.qi_geo.diagnostics import QiGeoDiagnostics
from qigeo.optimizers.qi_geo.relations import RelationExtractionResult, extract_relations
from qigeo.optimizers.registry import register_optimizer


class QiGeoLLMRequiredError(RuntimeError):
    """Raised when QI-GEO needs an LLM client but none was configured."""


def _unchanged_resolved_blocks(
    extraction: DocumentExtraction,
) -> tuple[ResolvedBlock, ...]:
    return tuple(
        ResolvedBlock(
            anchor_id=block.anchor_id,
            start=block.start,
            end=block.end,
            kind=block.kind,
            original_text=block.text,
            resolved_text=block.text,
        )
        for block in extraction.blocks
    )


@register_optimizer("qi_geo")
class QiGeoOptimizer:
    """Query-Implied GEO optimizer implementing stages 01-03 (issue #8)."""

    name = "qi_geo"

    def __init__(
        self,
        llm: LLMClient | None = None,
        config: QiGeoConfig | Mapping[str, Any] | None = None,
        diagnostics_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self._llm = llm
        if config is None:
            self._config = QiGeoConfig()
        elif isinstance(config, QiGeoConfig):
            self._config = config
        elif isinstance(config, Mapping):
            self._config = parse_config(config)
        else:
            raise TypeError(
                f"config must be a QiGeoConfig, a mapping, or None, got {type(config).__name__}"
            )
        if diagnostics_dir is None:
            self._diagnostics_dir: Path | None = None
        else:
            if isinstance(diagnostics_dir, str) and not diagnostics_dir.strip():
                raise ValueError("diagnostics_dir must be a non-empty path")
            self._diagnostics_dir = Path(diagnostics_dir)

    @property
    def config(self) -> QiGeoConfig:
        """Validated QI-GEO configuration used by this optimizer."""
        return self._config

    @property
    def diagnostics_dir(self) -> Path | None:
        """Optional diagnostics destination prepared for issue #10."""
        return self._diagnostics_dir

    def analyze(self, document: Document, context: OptimizationContext) -> QiGeoDiagnostics:
        """Run stages 01-03 and return diagnostics without modifying *document*."""
        extraction = extract_blocks(document.text)
        chunks: tuple[Chunk, ...]
        if not document.text.strip() or not extraction.blocks:
            chunks = ()
        else:
            chunks = chunk_text(
                document.text,
                chunk_chars=self._config.chunk_chars,
                chunk_overlap_chars=self._config.chunk_overlap_chars,
            )

        if not chunks:
            coreference = CoreferenceResult(
                chunks=(),
                chunk_records=(),
                resolved_blocks=_unchanged_resolved_blocks(extraction),
                mentions=(),
            )
            relations = RelationExtractionResult(
                chunks=(),
                chunk_records=(),
                entities=(),
                relations=(),
            )
        else:
            if self._llm is None:
                raise QiGeoLLMRequiredError(
                    "qi_geo requires an LLM client for stage 02 (coreference resolution) and "
                    "stage 03 (relation extraction); pass llm=... to QiGeoOptimizer or "
                    "get_optimizer('qi_geo', llm=...)."
                )
            coreference = resolve_coreferences(
                extraction.blocks,
                llm=self._llm,
                config=self._config,
                context=context,
                document_text=document.text,
                chunks=chunks,
            )
            relations = extract_relations(
                coreference.resolved_blocks,
                llm=self._llm,
                config=self._config,
                context=context,
            )

        return QiGeoDiagnostics(
            source_id=document.source_id,
            text_chars=len(document.text),
            config=self._config,
            extraction=extraction,
            coreference=coreference,
            relations=relations,
        )

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Run stages 01-03 and return *document* unchanged (no edits yet)."""
        self.analyze(document, context)
        return document


__all__ = ["QiGeoLLMRequiredError", "QiGeoOptimizer"]
