"""QI-GEO optimizer package (stages 01-06 implemented in issues #8-#9)."""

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
from qigeo.optimizers.qi_geo.diagnostics import QiGeoDiagnostics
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
from qigeo.optimizers.qi_geo.relations import (
    Entity,
    Relation,
    RelationExtractionResult,
    extract_relations,
)

__all__ = [
    "Block",
    "BlockKind",
    "Chunk",
    "ChunkBlockSlice",
    "ChunkProcessingRecord",
    "CoreferenceResult",
    "CoverageEntry",
    "DocumentExtraction",
    "Entity",
    "ExpansionTerm",
    "GraphExpansionResult",
    "InformationGap",
    "InformationGapResult",
    "KgNodeMapping",
    "KgRelationMapping",
    "KgVocabulary",
    "KgVocabularyError",
    "KnowledgeGraphMappingResult",
    "MentionResolution",
    "QiGeoConfig",
    "QiGeoConfigError",
    "QiGeoDiagnostics",
    "QiGeoLLMRequiredError",
    "QiGeoOptimizer",
    "Relation",
    "RelationExtractionResult",
    "ResolvedBlock",
    "VocabularyEntry",
    "build_coverage_map",
    "chunk_text",
    "detect_information_gaps",
    "expand_graph",
    "extract_blocks",
    "extract_relations",
    "load_config",
    "load_kg_vocabulary",
    "map_knowledge_graph",
    "parse_config",
    "resolve_coreferences",
    "slice_spans_to_chunks",
]
