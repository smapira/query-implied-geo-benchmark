"""Live validation of a published article (issue #1, #7).

Step 1 of the live validation stack: fetch the self-hosted CBX page, extract
its article body deterministically, and load the GSC-derived query set used
to measure GEO/QI-GEO citations in generative search.
"""

from benchmarks.live.article import (
    DEFAULT_TIMEOUT,
    MIN_BODY_CHARS,
    Article,
    ArticleExtractionError,
    ArticleFetchError,
    extract_article,
    fetch_article,
    normalize_url,
)
from benchmarks.live.queries import (
    SOURCE_ARTICLE,
    SOURCE_GSC,
    SOURCES,
    QuerySetError,
    QuerySpec,
    load_queries,
)

__all__ = [
    "DEFAULT_TIMEOUT",
    "MIN_BODY_CHARS",
    "SOURCE_ARTICLE",
    "SOURCE_GSC",
    "SOURCES",
    "Article",
    "ArticleExtractionError",
    "ArticleFetchError",
    "QuerySetError",
    "QuerySpec",
    "extract_article",
    "fetch_article",
    "load_queries",
    "normalize_url",
]
