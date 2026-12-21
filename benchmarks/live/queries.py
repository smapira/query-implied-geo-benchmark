"""Query set for the live CBX validation (issue #1).

``configs/live-cbx-queries.yaml`` lists the search queries a generative
search engine is asked on behalf of the CBX page. Each entry records where it
came from:

- ``gsc``: a real query that Google Search Console reports for the page
  (impressions, clicks and positions are deliberately not stored in the
  repository).
- ``article``: a query written by hand from the page headings and FAQ, used
  to cover intents the GSC list misses.
- ``paraphrase``: a hand-written rewording of one main-query intent for H3
  (``configs/live-cbx-paraphrases.yaml``, issue #18). The rewording changes
  wording only (word order, synonyms, politeness/register, notation or
  question form) while keeping the original intent.

The file itself carries no GSC metrics; only the query strings, their source
and a short Japanese note explaining why they are in the set.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SOURCE_GSC = "gsc"
SOURCE_ARTICLE = "article"
SOURCE_PARAPHRASE = "paraphrase"

SOURCES: frozenset[str] = frozenset({SOURCE_GSC, SOURCE_ARTICLE, SOURCE_PARAPHRASE})

# Top-level keys of the query set file.
TARGET_URL_KEY = "target_url"
TARGET_SITE_KEY = "target_site"
QUERIES_KEY = "queries"

# Entry keys of one query.
_ENTRY_KEYS: frozenset[str] = frozenset({"query", "source", "note"})

_WHITESPACE_RUN = re.compile(r"\s+")


class QuerySetError(ValueError):
    """Raised when a query set file is missing entries or is malformed."""


@dataclass(frozen=True)
class QuerySpec:
    """One query of the live validation set.

    Attributes:
        query: Search query text as a user would type it.
        source: :data:`SOURCE_GSC`, :data:`SOURCE_ARTICLE` or
            :data:`SOURCE_PARAPHRASE`.
        note: Short Japanese note recording why the query is in the set.
    """

    query: str
    source: str
    note: str


@dataclass(frozen=True)
class QuerySet:
    """A validated query set file: target page, site and queries.

    ``target_url`` and ``target_site`` are kept as written in the file
    (whitespace-collapsed); callers compare URLs after :func:`normalize_url`.
    """

    target_url: str
    target_site: str
    queries: tuple[QuerySpec, ...]


def load_query_set(path: str | Path) -> QuerySet:
    """Load and validate a query set file including its target metadata.

    Args:
        path: Path to the YAML query set file.

    Returns:
        The target URL, target site and queries in file order.

    Raises:
        QuerySetError: If the file is unreadable, not a mapping, misses
            ``target_url`` / ``target_site`` / ``queries``, has an empty or
            duplicate query, uses an unknown ``source``, or carries an entry
            with missing or unknown keys.
    """
    document = _read_document(path)
    if not isinstance(document, Mapping):
        raise QuerySetError(f"{path}: top level must be a mapping")

    for key in (TARGET_URL_KEY, TARGET_SITE_KEY):
        value = document.get(key)
        if not isinstance(value, str) or not value.strip():
            raise QuerySetError(f"{path}: {key!r} is required and must be a non-empty string")
    target_url = _normalize(document[TARGET_URL_KEY])
    target_site = _normalize(document[TARGET_SITE_KEY])
    if not target_url.startswith(target_site):
        raise QuerySetError(
            f"{path}: target_url {target_url!r} is not under target_site {target_site!r}"
        )

    raw_entries = document.get(QUERIES_KEY)
    if not isinstance(raw_entries, list) or not raw_entries:
        raise QuerySetError(f"{path}: 'queries' is required and must be a non-empty list")

    specs = [_parse_entry(entry, path=path, index=index) for index, entry in enumerate(raw_entries)]
    _reject_duplicates(specs, path=path)
    return QuerySet(target_url=target_url, target_site=target_site, queries=tuple(specs))


def load_queries(path: str | Path) -> tuple[QuerySpec, ...]:
    """Load and validate a query set file and return only the queries."""
    return load_query_set(path).queries


def _read_document(path: str | Path) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise QuerySetError(f"could not read {path}: {exc}") from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise QuerySetError(f"{path}: invalid YAML: {exc}") from exc


def _parse_entry(entry: Any, *, path: str | Path, index: int) -> QuerySpec:
    where = f"{path}: queries[{index}]"
    if not isinstance(entry, Mapping):
        raise QuerySetError(f"{where}: must be a mapping with keys {sorted(_ENTRY_KEYS)}")

    keys = {str(key) for key in entry}
    missing = _ENTRY_KEYS - keys
    if missing:
        raise QuerySetError(f"{where}: missing required key(s): {', '.join(sorted(missing))}")
    unknown = keys - _ENTRY_KEYS
    if unknown:
        raise QuerySetError(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")

    query = _require_text(entry["query"], where=f"{where}.query")
    note = _require_text(entry["note"], where=f"{where}.note")
    source = _require_text(entry["source"], where=f"{where}.source")
    if source not in SOURCES:
        raise QuerySetError(
            f"{where}.source: {source!r} is not one of {', '.join(sorted(SOURCES))}"
        )
    return QuerySpec(query=query, source=source, note=note)


def _require_text(value: Any, *, where: str) -> str:
    if not isinstance(value, str):
        raise QuerySetError(f"{where}: must be a non-empty string")
    normalized = _normalize(value)
    if not normalized:
        raise QuerySetError(f"{where}: must be a non-empty string")
    return normalized


def _reject_duplicates(specs: list[QuerySpec], *, path: str | Path) -> None:
    seen: dict[str, int] = {}
    for index, spec in enumerate(specs):
        key = spec.query.casefold()
        if key in seen:
            raise QuerySetError(
                f"{path}: queries[{index}] duplicates queries[{seen[key]}]: {spec.query!r}"
            )
        seen[key] = index


def _normalize(value: str) -> str:
    return _WHITESPACE_RUN.sub(" ", value).strip()
