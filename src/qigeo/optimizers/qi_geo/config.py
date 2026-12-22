"""Configuration for the QI-GEO optimizer (issue #8, #15, #16).

The default keys mirror the ``qi_geo:`` section proposed in
``docs/live-validation-protocol.md`` §9.3. Validation follows the existing
runner configuration style: unknown keys and invalid value types raise
:class:`QiGeoConfigError`, a :class:`ValueError` subclass. ``diagnostics_dir``
is a separate optimizer argument (not part of this model) because diagnostics
are written by :class:`~qigeo.optimizers.qi_geo.optimizer.QiGeoOptimizer` when
configured and never by configuration parsing.

``max_tokens_per_call`` (default 1024) is the output-token cap passed to each
single LLM call. Per stage:

* 02 coreference: mention→entity directives only (no full-text echo), capped
  by ``MAX_COREF_MENTIONS_PER_CHUNK`` and short string limits in
  :mod:`qigeo.optimizers.qi_geo.coref` (worst-case 806 characters).
* 03 relation extraction: compact entity/relation arrays with ``E#`` id
  references for one ``chunk_chars`` window (capped counts and short strings,
  worst-case bound in :mod:`qigeo.optimizers.qi_geo.relations`).
* 04 KG mapping / 05 graph expansion: compact index/tuple JSON schemas
  (``[["E1", "kg_id", "kg_type"]]`` / short term arrays) so the response
  stays concise for the whole document.
* 05.5 search intent inference: compact tuple arrays with short rationales for
  at most ``max_intents`` intents, so the document-level response stays within
  the same cap.
* 06 gap detection: at most ``max_gaps`` gaps with one-sentence explanations
  and rationales per chunk.
* 08 anchored additions: the LLM returns a short addition and grounding list,
  so the base cap usually applies. The edit call still uses
  ``max(max_tokens_per_call, ceil(anchor_block_chars * 1.0) + 256)``
  (:func:`qigeo.optimizers.qi_geo.edits.edit_max_tokens`) so a legacy full
  block ``replacement_text`` response for a long structural block also fits.
  Stage 01 splits long paragraphs to at most ``MAX_BLOCK_CHARS`` characters.
  The stage 08 claim-check call uses ``max_tokens_per_call`` because its JSON
  verdict is short.
* 07 ranking makes no LLM call.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CHUNK_CHARS = 8000
DEFAULT_CHUNK_OVERLAP_CHARS = 500
DEFAULT_MAX_EXPANSION_TERMS = 20
DEFAULT_MAX_INTENTS = 5
DEFAULT_MAX_GAPS = 5
DEFAULT_MAX_EDITS = 5
DEFAULT_MAX_TOKENS_PER_CALL = 1024
DEFAULT_KG_VOCABULARY_PATH: str | None = None
DEFAULT_PRESERVE_NUMBERS = True
DEFAULT_PRESERVE_CITATIONS = True
DEFAULT_REQUIRE_CLAIM_CHECK = True

CONFIG_KEYS = frozenset(
    {
        "chunk_chars",
        "chunk_overlap_chars",
        "max_expansion_terms",
        "max_intents",
        "max_gaps",
        "max_edits",
        "max_tokens_per_call",
        "kg_vocabulary_path",
        "preserve_numbers",
        "preserve_citations",
        "require_claim_check",
    }
)


class QiGeoConfigError(ValueError):
    """Raised when a QI-GEO configuration mapping is invalid or unsupported."""


def _as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise QiGeoConfigError(f"{name} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise QiGeoConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise QiGeoConfigError(f"{name} must be a boolean, got {value!r}")
    return value


def _as_optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise QiGeoConfigError(f"{name} must be a non-empty string or null, got {value!r}")
    return value


@dataclass(frozen=True)
class QiGeoConfig:
    """Validated settings for QI-GEO stages 01-08."""

    chunk_chars: int = DEFAULT_CHUNK_CHARS
    chunk_overlap_chars: int = DEFAULT_CHUNK_OVERLAP_CHARS
    max_expansion_terms: int = DEFAULT_MAX_EXPANSION_TERMS
    max_intents: int = DEFAULT_MAX_INTENTS
    max_gaps: int = DEFAULT_MAX_GAPS
    max_edits: int = DEFAULT_MAX_EDITS
    max_tokens_per_call: int = DEFAULT_MAX_TOKENS_PER_CALL
    kg_vocabulary_path: str | None = DEFAULT_KG_VOCABULARY_PATH
    preserve_numbers: bool = DEFAULT_PRESERVE_NUMBERS
    preserve_citations: bool = DEFAULT_PRESERVE_CITATIONS
    require_claim_check: bool = DEFAULT_REQUIRE_CLAIM_CHECK

    def __post_init__(self) -> None:
        _as_int(self.chunk_chars, "chunk_chars", minimum=1)
        _as_int(self.chunk_overlap_chars, "chunk_overlap_chars", minimum=0)
        if self.chunk_overlap_chars >= self.chunk_chars:
            raise QiGeoConfigError(
                "chunk_overlap_chars must be < chunk_chars, "
                f"got {self.chunk_overlap_chars} >= {self.chunk_chars}"
            )
        _as_int(self.max_expansion_terms, "max_expansion_terms", minimum=1)
        _as_int(self.max_intents, "max_intents", minimum=1)
        _as_int(self.max_gaps, "max_gaps", minimum=1)
        _as_int(self.max_edits, "max_edits", minimum=1)
        _as_int(self.max_tokens_per_call, "max_tokens_per_call", minimum=1)
        _as_optional_str(self.kg_vocabulary_path, "kg_vocabulary_path")
        _as_bool(self.preserve_numbers, "preserve_numbers")
        _as_bool(self.preserve_citations, "preserve_citations")
        _as_bool(self.require_claim_check, "require_claim_check")

    @classmethod
    def from_mapping(cls, data: Any) -> QiGeoConfig:
        """Validate a ``qi_geo:`` mapping (alias for :func:`parse_config`)."""
        return parse_config(data)

    def to_dict(self) -> dict[str, Any]:
        """Return the effective configuration as JSON-compatible data."""
        return {
            "chunk_chars": self.chunk_chars,
            "chunk_overlap_chars": self.chunk_overlap_chars,
            "max_expansion_terms": self.max_expansion_terms,
            "max_intents": self.max_intents,
            "max_gaps": self.max_gaps,
            "max_edits": self.max_edits,
            "max_tokens_per_call": self.max_tokens_per_call,
            "kg_vocabulary_path": self.kg_vocabulary_path,
            "preserve_numbers": self.preserve_numbers,
            "preserve_citations": self.preserve_citations,
            "require_claim_check": self.require_claim_check,
        }


def parse_config(data: Any) -> QiGeoConfig:
    """Validate a parsed ``qi_geo:`` YAML mapping and return a config."""
    if not isinstance(data, Mapping):
        raise QiGeoConfigError("qi_geo config must be a mapping")
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        raise QiGeoConfigError(f"unknown key(s) in qi_geo: {', '.join(unknown)}")
    return QiGeoConfig(
        chunk_chars=data.get("chunk_chars", DEFAULT_CHUNK_CHARS),
        chunk_overlap_chars=data.get("chunk_overlap_chars", DEFAULT_CHUNK_OVERLAP_CHARS),
        max_expansion_terms=data.get("max_expansion_terms", DEFAULT_MAX_EXPANSION_TERMS),
        max_intents=data.get("max_intents", DEFAULT_MAX_INTENTS),
        max_gaps=data.get("max_gaps", DEFAULT_MAX_GAPS),
        max_edits=data.get("max_edits", DEFAULT_MAX_EDITS),
        max_tokens_per_call=data.get("max_tokens_per_call", DEFAULT_MAX_TOKENS_PER_CALL),
        kg_vocabulary_path=data.get("kg_vocabulary_path", DEFAULT_KG_VOCABULARY_PATH),
        preserve_numbers=data.get("preserve_numbers", DEFAULT_PRESERVE_NUMBERS),
        preserve_citations=data.get("preserve_citations", DEFAULT_PRESERVE_CITATIONS),
        require_claim_check=data.get("require_claim_check", DEFAULT_REQUIRE_CLAIM_CHECK),
    )


def load_config(path: str | os.PathLike[str]) -> QiGeoConfig:
    """Load and validate a YAML file containing a ``qi_geo:`` mapping."""
    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise QiGeoConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_config(raw)


__all__ = [
    "CONFIG_KEYS",
    "DEFAULT_MAX_INTENTS",
    "QiGeoConfig",
    "QiGeoConfigError",
    "load_config",
    "parse_config",
]
