"""QI-GEO optimizer package (stages 01-08 implemented in issues #8-#10)."""

from qigeo.optimizers.qi_geo._common import LLMCallTotals
from qigeo.optimizers.qi_geo.blocks import (
    Block,
    BlockKind,
    DocumentExtraction,
    extract_blocks,
)
from qigeo.optimizers.qi_geo.chunks import (
    Chunk,
    ChunkBlockSlice,
    ChunkProcessingRecord,
    chunk_text,
    slice_spans_to_chunks,
)
from qigeo.optimizers.qi_geo.config import (
    QiGeoConfig,
    QiGeoConfigError,
    load_config,
    parse_config,
)
from qigeo.optimizers.qi_geo.coref import (
    CoreferenceResult,
    MentionResolution,
    ResolvedBlock,
    resolve_coreferences,
)
from qigeo.optimizers.qi_geo.diagnostics import (
    QiGeoDiagnostics,
    diagnostics_path,
    sanitize_source_id,
    write_diagnostics,
)
from qigeo.optimizers.qi_geo.edits import (
    AnchoredEditResult,
    EditAttempt,
    build_edit_prompt,
    perform_anchored_edits,
)
from qigeo.optimizers.qi_geo.expansion import (
    CoverageEntry,
    ExpansionTerm,
    GraphExpansionResult,
    build_coverage_map,
    expand_graph,
)
from qigeo.optimizers.qi_geo.gaps import (
    InformationGap,
    InformationGapResult,
    detect_information_gaps,
)
from qigeo.optimizers.qi_geo.guardrails import (
    MIN_REPLACEMENT_LENGTH_RATIO,
    PROTECTED_SECTION_KEYWORDS,
    ClaimCheckResult,
    GuardrailCheck,
    check_preserve_citations,
    check_preserve_numbers,
    check_protected_section,
    run_claim_check,
    verify_locality,
)
from qigeo.optimizers.qi_geo.mapping import (
    KgNodeMapping,
    KgRelationMapping,
    KgVocabulary,
    KgVocabularyError,
    KnowledgeGraphMappingResult,
    VocabularyEntry,
    load_kg_vocabulary,
    map_knowledge_graph,
)
from qigeo.optimizers.qi_geo.optimizer import QiGeoLLMRequiredError, QiGeoOptimizer
from qigeo.optimizers.qi_geo.ranking import GapRankingResult, RankedGap, rank_gaps
from qigeo.optimizers.qi_geo.relations import (
    Entity,
    Relation,
    RelationExtractionResult,
    extract_relations,
)

__all__ = [
    "AnchoredEditResult",
    "Block",
    "BlockKind",
    "Chunk",
    "ChunkBlockSlice",
    "ChunkProcessingRecord",
    "ClaimCheckResult",
    "CoreferenceResult",
    "CoverageEntry",
    "DocumentExtraction",
    "EditAttempt",
    "Entity",
    "ExpansionTerm",
    "GapRankingResult",
    "GraphExpansionResult",
    "GuardrailCheck",
    "InformationGap",
    "InformationGapResult",
    "KgNodeMapping",
    "KgRelationMapping",
    "KgVocabulary",
    "KgVocabularyError",
    "KnowledgeGraphMappingResult",
    "LLMCallTotals",
    "MIN_REPLACEMENT_LENGTH_RATIO",
    "MentionResolution",
    "PROTECTED_SECTION_KEYWORDS",
    "QiGeoConfig",
    "QiGeoConfigError",
    "QiGeoDiagnostics",
    "QiGeoLLMRequiredError",
    "QiGeoOptimizer",
    "Relation",
    "RankedGap",
    "RelationExtractionResult",
    "ResolvedBlock",
    "VocabularyEntry",
    "build_coverage_map",
    "build_edit_prompt",
    "check_preserve_citations",
    "check_preserve_numbers",
    "check_protected_section",
    "chunk_text",
    "detect_information_gaps",
    "diagnostics_path",
    "expand_graph",
    "extract_blocks",
    "extract_relations",
    "load_config",
    "load_kg_vocabulary",
    "map_knowledge_graph",
    "parse_config",
    "perform_anchored_edits",
    "rank_gaps",
    "resolve_coreferences",
    "run_claim_check",
    "sanitize_source_id",
    "slice_spans_to_chunks",
    "verify_locality",
    "write_diagnostics",
]
