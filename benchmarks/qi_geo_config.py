"""Shared ``qi_geo:`` config section and optimizer wiring (issues #8, #11).

Both ``benchmarks.runner`` (GEO-Bench fixed pool) and
``benchmarks.live.pool_runner`` (CBX fixed pool) accept an optional ``qi_geo:``
YAML section. :class:`~qigeo.optimizers.qi_geo.config.QiGeoConfig` validates the
optimizer keys from ``docs/live-validation-protocol.md`` §9.3; this module adds
the runner-level ``diagnostics`` switch (default ``true``) and the shared
optimizer factory so the two runners construct ``qi_geo`` identically while the
other optimizers keep their existing ``get_optimizer(name, llm=client)`` shape.

Diagnostics directory convention: the caller passes ``experiments/<run_id>/``
as ``diagnostics_dir`` (when ``diagnostics`` is true). The optimizer writes
``<diagnostics_dir>/qi_geo/<sanitized source_id>.json``
(:func:`qigeo.optimizers.qi_geo.diagnostics_path`), i.e.
``experiments/<run_id>/qi_geo/<source_id>.json`` per protocol §9.2.
``diagnostics: false`` passes ``diagnostics_dir=None`` and writes nothing.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers import Optimizer, get_optimizer
from qigeo.optimizers.qi_geo import QiGeoConfig, QiGeoConfigError, parse_config
from qigeo.optimizers.qi_geo.config import CONFIG_KEYS

QI_GEO_OPTIMIZER_NAME = "qi_geo"
DEFAULT_DIAGNOSTICS = True
SECTION_KEYS = CONFIG_KEYS | {"diagnostics"}


class QiGeoSectionError(ValueError):
    """Raised when the optional ``qi_geo:`` runner section is invalid."""


@dataclass(frozen=True)
class QiGeoSection:
    """Validated ``qi_geo:`` section: optimizer config plus diagnostics switch."""

    config: QiGeoConfig
    diagnostics: bool = DEFAULT_DIAGNOSTICS

    def to_dict(self) -> dict[str, Any]:
        """Return the effective section as JSON-compatible data."""
        return {**self.config.to_dict(), "diagnostics": self.diagnostics}


def parse_qi_geo_section(data: Any) -> QiGeoSection:
    """Validate an optional ``qi_geo:`` mapping.

    ``None`` (section omitted) yields the defaults with diagnostics enabled.
    Unknown keys, non-mapping values, invalid types/ranges, and a non-boolean
    ``diagnostics`` raise :class:`QiGeoSectionError`.
    """
    if data is None:
        return QiGeoSection(config=QiGeoConfig(), diagnostics=DEFAULT_DIAGNOSTICS)
    if not isinstance(data, Mapping):
        raise QiGeoSectionError("qi_geo must be a mapping")
    unknown = sorted(set(data) - SECTION_KEYS)
    if unknown:
        raise QiGeoSectionError(f"unknown key(s) in qi_geo: {', '.join(unknown)}")
    diagnostics = data.get("diagnostics", DEFAULT_DIAGNOSTICS)
    if not isinstance(diagnostics, bool):
        raise QiGeoSectionError(f"qi_geo.diagnostics must be a boolean, got {diagnostics!r}")
    config_data = {key: value for key, value in data.items() if key != "diagnostics"}
    try:
        config = parse_config(config_data)
    except QiGeoConfigError as exc:
        raise QiGeoSectionError(f"qi_geo.{exc}") from exc
    return QiGeoSection(config=config, diagnostics=diagnostics)


def create_optimizers(
    names: Sequence[str],
    *,
    llm: LLMClient,
    qi_geo: QiGeoSection,
    diagnostics_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Optimizer]:
    """Create one optimizer per registry name in *names*.

    Only ``qi_geo`` receives ``config=`` and ``diagnostics_dir=``; every other
    optimizer keeps the existing ``get_optimizer(name, llm=llm)`` call shape.
    ``diagnostics_dir`` is ignored when ``qi_geo.diagnostics`` is false.
    """
    resolved_diagnostics_dir = diagnostics_dir if qi_geo.diagnostics else None
    optimizers: dict[str, Optimizer] = {}
    for name in names:
        if name == QI_GEO_OPTIMIZER_NAME:
            optimizers[name] = get_optimizer(
                name,
                llm=llm,
                config=qi_geo.config,
                diagnostics_dir=resolved_diagnostics_dir,
            )
        else:
            optimizers[name] = get_optimizer(name, llm=llm)
    return optimizers


__all__ = [
    "DEFAULT_DIAGNOSTICS",
    "QI_GEO_OPTIMIZER_NAME",
    "SECTION_KEYS",
    "QiGeoSection",
    "QiGeoSectionError",
    "create_optimizers",
    "parse_qi_geo_section",
]
