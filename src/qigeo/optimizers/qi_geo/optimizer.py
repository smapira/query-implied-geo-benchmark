"""QI-GEO optimizer stages 01-08 (issues #8-#10).

This implements ``docs/live-validation-protocol.md`` §9.2: stage 01 document
extraction (deterministic, no LLM), stages 02-03 coreference resolution and
relation extraction (one LLM call per chunk), stage 04 KG mapping, stage 05
one-hop graph expansion and coverage mapping, stage 05.5 search intent
inference, stage 06 information gap detection, stage 07 deterministic
convergence/relation-importance gap ranking (zero LLM calls, top ``max_gaps``),
and stage 08 anchored local edits (one LLM call per selected gap, at most
``max_edits``) guarded by the §9.6 checks.

:meth:`QiGeoOptimizer.analyze` runs stages 01-07 and returns in-memory
diagnostics without writing or editing the caller's document.
:meth:`QiGeoOptimizer.optimize` runs stages 01-08, writes diagnostics only
when ``diagnostics_dir`` is configured (one file at
``qi_geo/<sanitized source_id>.json``), and returns the edited
:class:`~qigeo.optimizers.base.Document` when at least one edit passes all
guardrails or the original document object unchanged otherwise. A corrupted
document is never returned; unexpected exceptions propagate to the runner.

All LLM calls in a run go through one :class:`LLMCallTracker`, so call counts
and token usage are aggregated into diagnostics. The class has no member or
field that accepts an evaluation query (T5-1); prompts are built from
document-derived data and fixed instructions only. When no LLM client is
configured, construction still works for backward compatibility with
``get_optimizer("qi_geo")``; entering an LLM-requiring stage raises
:class:`QiGeoLLMRequiredError` explicitly instead of silently skipping work.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import Document, OptimizationContext
from qigeo.optimizers.qi_geo._common import LLMCallTracker
from qigeo.optimizers.qi_geo.blocks import DocumentExtraction, extract_blocks
from qigeo.optimizers.qi_geo.chunks import Chunk, chunk_text
from qigeo.optimizers.qi_geo.config import QiGeoConfig, parse_config
from qigeo.optimizers.qi_geo.coref import CoreferenceResult, ResolvedBlock, resolve_coreferences
from qigeo.optimizers.qi_geo.diagnostics import QiGeoDiagnostics, write_diagnostics
from qigeo.optimizers.qi_geo.edits import empty_edit_result, perform_anchored_edits
from qigeo.optimizers.qi_geo.expansion import (
    GraphExpansionResult,
    expand_graph,
)
from qigeo.optimizers.qi_geo.gaps import (
    InformationGapResult,
    detect_information_gaps,
)
from qigeo.optimizers.qi_geo.intents import (
    SearchIntentResult,
    infer_search_intents,
)
from qigeo.optimizers.qi_geo.mapping import (
    KnowledgeGraphMappingResult,
    map_knowledge_graph,
)
from qigeo.optimizers.qi_geo.ranking import rank_gaps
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
    """Query-Implied GEO optimizer implementing stages 01-08."""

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
        """Optional diagnostics directory; ``None`` writes nothing."""
        return self._diagnostics_dir

    def analyze(self, document: Document, context: OptimizationContext) -> QiGeoDiagnostics:
        """Run stages 01-07 and return diagnostics without writing or editing *document*."""
        diagnostics, _ = self._run(document, context, run_edits=False)
        return diagnostics

    def optimize(self, document: Document, context: OptimizationContext) -> Document:
        """Run stages 01-08 and return the edited document or *document* unchanged.

        Diagnostics are written only when ``diagnostics_dir`` is configured.
        When no edit passes the guardrails, the original document object is
        returned as-is.
        """
        diagnostics, result = self._run(document, context, run_edits=True)
        if self._diagnostics_dir is not None:
            write_diagnostics(diagnostics, self._diagnostics_dir)
        return result

    def _run(
        self,
        document: Document,
        context: OptimizationContext,
        *,
        run_edits: bool,
    ) -> tuple[QiGeoDiagnostics, Document]:
        tracker = LLMCallTracker(self._llm)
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
            mapping = KnowledgeGraphMappingResult(
                nodes=(),
                relations=(),
                vocabulary_path=self._config.kg_vocabulary_path,
                vocabulary_used=False,
                call_records=(),
            )
            expansion = GraphExpansionResult(
                terms=(),
                coverage_map=(),
                filtered_relations=(),
                discarded_concepts=(),
                call_records=(),
            )
            intents = SearchIntentResult(intents=(), call_records=())
            gaps = InformationGapResult(
                gaps=(),
                excluded_covered_concepts=(),
                call_records=(),
            )
        else:
            if self._llm is None:
                raise QiGeoLLMRequiredError(
                    "qi_geo requires an LLM client for stages 02-08 (coreference resolution, "
                    "relation extraction, KG mapping, graph expansion, search intent "
                    "inference, gap detection, and local edit validation); pass llm=... to "
                    "QiGeoOptimizer or get_optimizer('qi_geo', llm=...)."
                )
            coreference = resolve_coreferences(
                extraction.blocks,
                llm=tracker,
                config=self._config,
                context=context,
                document_text=document.text,
                chunks=chunks,
            )
            relations = extract_relations(
                coreference.resolved_blocks,
                llm=tracker,
                config=self._config,
                context=context,
            )
            mapping = map_knowledge_graph(
                relations.entities,
                relations.relations,
                llm=tracker,
                config=self._config,
                context=context,
            )
            expansion = expand_graph(
                mapping,
                llm=tracker,
                config=self._config,
                context=context,
            )
            intents = infer_search_intents(
                extraction.blocks,
                relations,
                expansion,
                llm=tracker,
                config=self._config,
                context=context,
            )
            gaps = detect_information_gaps(
                coreference.resolved_blocks,
                relations,
                expansion,
                llm=tracker,
                config=self._config,
                context=context,
            )

        ranking = rank_gaps(
            gaps.gaps,
            relations=relations,
            expansion=expansion,
            mapping=mapping,
            blocks=extraction.blocks,
            max_gaps=self._config.max_gaps,
        )
        if run_edits and self._llm is not None:
            edits = perform_anchored_edits(
                ranking.selected_gaps,
                extraction.blocks,
                llm=tracker,
                config=self._config,
                context=context,
            )
        else:
            edits = empty_edit_result()

        result_document = document
        if run_edits and edits.has_edits and edits.edited_text is not None:
            result_document = Document(text=edits.edited_text, source_id=document.source_id)

        diagnostics = QiGeoDiagnostics(
            source_id=document.source_id,
            text_chars=len(document.text),
            config=self._config,
            extraction=extraction,
            coreference=coreference,
            relations=relations,
            mapping=mapping,
            expansion=expansion,
            intents=intents,
            gaps=gaps,
            ranking=ranking,
            edits=edits,
            llm_usage=tracker.totals,
        )
        return diagnostics, result_document


__all__ = ["QiGeoLLMRequiredError", "QiGeoOptimizer"]
