"""QI-GEO optimizer package (stages 01-03 implemented in issue #8)."""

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
    "DocumentExtraction",
    "Entity",
    "MentionResolution",
    "QiGeoConfig",
    "QiGeoConfigError",
    "QiGeoDiagnostics",
    "QiGeoLLMRequiredError",
    "QiGeoOptimizer",
    "Relation",
    "RelationExtractionResult",
    "ResolvedBlock",
    "chunk_text",
    "extract_blocks",
    "extract_relations",
    "load_config",
    "parse_config",
    "resolve_coreferences",
    "slice_spans_to_chunks",
]
