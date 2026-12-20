"""Adapters for the vendored upstream objective metrics.

The six functions are copied unmodified into
``third_party/geo_optim/metrics_objective.py``. This module loads that file
explicitly from the repository checkout (it is not an installable package)
and re-exports the functions under the ``qigeo.adapters`` namespace.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import nltk

_VENDORED_PATH = (
    Path(__file__).resolve().parents[3] / "third_party" / "geo_optim" / "metrics_objective.py"
)
_MODULE_NAME = "_qigeo_vendored_geo_optim_metrics_objective"


def _load_vendored_metrics() -> ModuleType:
    """Load the vendored metrics module explicitly from its source file."""
    if _MODULE_NAME in sys.modules:
        return sys.modules[_MODULE_NAME]
    if not _VENDORED_PATH.is_file():
        raise ImportError(f"Vendored upstream metrics module was not found: {_VENDORED_PATH}")
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, _VENDORED_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot create an import spec for vendored module: {_VENDORED_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(_MODULE_NAME, None)
        raise
    return module


_metrics = _load_vendored_metrics()

get_num_words = _metrics.get_num_words
impression_wordpos_count_simple = _metrics.impression_wordpos_count_simple
impression_word_count_simple = _metrics.impression_word_count_simple
impression_pos_count_simple = _metrics.impression_pos_count_simple
impression_para_based = _metrics.impression_para_based


def extract_citations_new(text: str) -> Any:
    """Run the vendored citation extractor after checking local nltk data.

    The upstream function calls ``nltk.sent_tokenize`` and
    ``nltk.word_tokenize``, which require the ``punkt_tab`` data package.
    Tests must not download nltk data; fail with an actionable message if the
    local resource is missing instead.
    """
    try:
        nltk.data.find("tokenizers/punkt_tab/english")
    except LookupError as exc:
        raise RuntimeError(
            "nltk punkt_tab data (English) is required by extract_citations_new "
            "but was not found. Install it beforehand without network access from "
            'tests, for example: uv run python -c "import nltk; '
            "nltk.download('punkt_tab')\""
        ) from exc
    return _metrics.extract_citations_new(text)


__all__ = [
    "extract_citations_new",
    "get_num_words",
    "impression_para_based",
    "impression_pos_count_simple",
    "impression_word_count_simple",
    "impression_wordpos_count_simple",
]
