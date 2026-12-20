"""Fetch the live CBX article and extract its body text (issue #1).

This module provides the article side of the live validation (issue #7):

- :func:`fetch_article` performs the HTTP request with the standard library
  only and delegates to :func:`extract_article`.
- :func:`extract_article` parses the HTML into a small element tree and
  collects the article body deterministically, dropping site chrome (nav,
  footer, sidebars, scripts, styles, table of contents, product cards,
  share buttons, comments) so the surviving text is the prose a generative
  search engine would retrieve.
- :func:`normalize_url` removes tracking query parameters and fragments.

The extracted text is never written to the repository: callers keep it in
memory or under ``experiments/`` (``.gitignore``).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

DEFAULT_TIMEOUT = 30.0
"""Default HTTP timeout in seconds for :func:`fetch_article`."""

MIN_BODY_CHARS = 1000
"""Minimum extracted body length. Shorter extractions raise an error."""

USER_AGENT = "qigeo-live-validation/0.1 (+https://github.com/smapira/query-implied-geo-benchmark)"

JSONLD_SCRIPT_TYPE = "application/ld+json"

# Tracking query parameters removed by :func:`normalize_url`. ``utm_*`` is
# matched by prefix; the rest are exact names (case-insensitive).
TRACKING_QUERY_PREFIXES: tuple[str, ...] = ("utm_",)
TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "_ga",
        "_gl",
        "_hsenc",
        "_hsmi",
        "fbclid",
        "gclid",
        "gbraid",
        "igshid",
        "li_fat_id",
        "mc_cid",
        "mc_eid",
        "msclkid",
        "mkt_tok",
        "twclid",
        "wbraid",
        "yclid",
    }
)

# --- HTML extraction rules -------------------------------------------------

_VOID_TAGS: frozenset[str] = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

# Elements that never contribute article prose.
_SKIP_TEXT_TAGS: frozenset[str] = frozenset(
    {
        "aside",
        "button",
        "footer",
        "form",
        "header",
        "iframe",
        "nav",
        "noscript",
        "script",
        "select",
        "style",
        "svg",
        "template",
        "textarea",
    }
)

# Classes observed on thch-vape.shop article markup that wrap site chrome
# inside <article>: screen-reader duplicates, the table of contents, PR call
# to action, card grids (product and related-article cards) and their section
# headings, share buttons, the previous/next article nav and the comment
# section, plus the site-wide alert banner. Excluding them keeps the extracted
# text to the article prose.
#
# ``ed-heading-with-icon`` matters for stability: the server injects
# promotional widgets (``おすすめ商品``, ``CBXランキング（直近14日・売上順）``)
# whose set varies per request and per User-Agent, and those widgets are wrapped
# in a section with this heading class (see docs/live-validation-protocol.md
# §2.1). With the heading excluded too, the extracted text is identical across
# the variants.
_NON_CONTENT_CLASSES: frozenset[str] = frozenset(
    {
        "alert",
        "ed-article-nav",
        "ed-card-grid",
        "ed-comments",
        "ed-cta",
        "ed-heading-with-icon",
        "ed-share-box",
        "ed-toc-box",
        "notice",
        "visually-hidden",
    }
)

# Elements whose boundaries separate words in the flattened body text.
_BLOCK_TAGS: frozenset[str] = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "br",
        "caption",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)

_WHITESPACE_RUN = re.compile(r"\s+")
_DATE_PREFIX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


class ArticleFetchError(RuntimeError):
    """Raised when the article cannot be retrieved over HTTP."""


class ArticleExtractionError(RuntimeError):
    """Raised when the retrieved HTML yields no usable article body."""


@dataclass(frozen=True)
class Article:
    """One retrieved article and the text extracted from it.

    Attributes:
        url: Normalized article URL (see :func:`normalize_url`).
        title: Article title, taken from ``og:title``, else ``<title>``, else
            the first ``<h1>``.
        h1: Text of the first ``<h1>`` in the document, or ``""``.
        body_text: Extracted article prose with whitespace collapsed.
        sha256: SHA-256 of ``body_text`` encoded as UTF-8.
        updated_at: Date the page reports as its last update (JSON-LD
            ``dateModified``, else ``article:modified_time``), or ``None``.
        fetched_at: Timezone-aware UTC timestamp of the retrieval.
        jsonld_types: ``@type`` values of the JSON-LD blocks, in document
            order, de-duplicated.
    """

    url: str
    title: str
    h1: str
    body_text: str
    sha256: str
    updated_at: date | None
    fetched_at: datetime
    jsonld_types: tuple[str, ...]


def normalize_url(url: str) -> str:
    """Return ``url`` without tracking parameters and fragments.

    The scheme is lowercased but otherwise preserved (``https`` is kept), the
    host is lowercased, a default port for the scheme is dropped, and query
    parameters are kept in their original order unless their name is a
    tracking parameter (:data:`TRACKING_QUERY_PREFIXES`,
    :data:`TRACKING_QUERY_PARAMS`).

    Raises:
        ValueError: If ``url`` is not an absolute http(s) URL.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"not an absolute http(s) URL: {url!r}")

    userinfo = ""
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo = f"{userinfo}:{parts.password}"
        userinfo = f"{userinfo}@"

    port = ""
    if parts.port is not None:
        default_port = 443 if scheme == "https" else 80
        if parts.port != default_port:
            port = f":{parts.port}"

    query = urlencode(
        [
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if not _is_tracking_param(name)
        ]
    )
    return urlunsplit((scheme, f"{userinfo}{parts.hostname.lower()}{port}", parts.path, query, ""))


def _is_tracking_param(name: str) -> bool:
    lowered = name.lower()
    if lowered in TRACKING_QUERY_PARAMS:
        return True
    return any(lowered.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES)


def fetch_article(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Callable[..., Any] | None = None,
) -> Article:
    """Fetch ``url`` and return the :class:`Article` extracted from the page.

    Args:
        url: Article URL to retrieve.
        timeout: HTTP timeout in seconds.
        opener: Callable with the ``urllib.request.urlopen`` signature,
            injected by tests. ``None`` uses ``urllib.request.urlopen``.

    Raises:
        ArticleFetchError: On HTTP errors, connection errors and timeouts.
        ArticleExtractionError: If the page yields no usable article body.
        ValueError: If ``url`` is not an absolute http(s) URL.
    """
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ja,en;q=0.8",
        },
    )
    open_url = urlopen if opener is None else opener
    try:
        with open_url(request, timeout=timeout) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            html = response.read().decode(charset, errors="replace")
    except HTTPError as exc:
        raise ArticleFetchError(f"GET {url} failed with HTTP {exc.code}") from exc
    except OSError as exc:  # URLError, TimeoutError and socket errors
        reason = getattr(exc, "reason", exc)
        raise ArticleFetchError(f"GET {url} failed: {reason}") from exc
    return extract_article(html, url=url)


def extract_article(
    html: str,
    *,
    url: str,
    fetched_at: datetime | None = None,
) -> Article:
    """Extract an :class:`Article` from ``html``.

    The body is the text of the first ``<article>`` element, falling back to
    ``<main>``, ``<body>`` and the whole document. Site chrome listed in
    :data:`_SKIP_TEXT_TAGS` and :data:`_NON_CONTENT_CLASSES` is dropped.

    Args:
        html: Page HTML.
        url: URL the HTML was retrieved from (stored normalized).
        fetched_at: Retrieval timestamp. Defaults to ``datetime.now(UTC)``.

    Raises:
        ArticleExtractionError: If the extracted body is shorter than
            :data:`MIN_BODY_CHARS`.
        ValueError: If ``url`` is not an absolute http(s) URL.
    """
    document = _parse_document(html)
    body_text = _extract_body_text(document)
    if len(body_text) < MIN_BODY_CHARS:
        raise ArticleExtractionError(
            f"extracted body text is too short for {url} "
            f"({len(body_text)} chars < {MIN_BODY_CHARS})"
        )
    nodes = _jsonld_nodes(document)
    return Article(
        url=normalize_url(url),
        title=_extract_title(document),
        h1=_extract_h1(document),
        body_text=body_text,
        sha256=hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
        updated_at=_extract_updated_at(document, nodes),
        fetched_at=fetched_at if fetched_at is not None else datetime.now(UTC),
        jsonld_types=_extract_jsonld_types(nodes),
    )


class _Element:
    """Minimal element node of the parsed document tree."""

    __slots__ = ("attrs", "children", "tag")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_Element | str] = []

    @property
    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())


class _TreeBuilder(HTMLParser):
    """Build an :class:`_Element` tree from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Element("#document")
        self._stack: list[_Element] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = _Element(tag, {name: value or "" for name, value in attrs})
        self._stack[-1].children.append(element)
        if tag not in _VOID_TAGS:
            self._stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = _Element(tag, {name: value or "" for name, value in attrs})
        self._stack[-1].children.append(element)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self._stack[-1].children.append(data)


def _parse_document(html: str) -> _Element:
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


def _find_all(root: _Element, tag: str) -> list[_Element]:
    """Return every element with ``tag`` in document order."""
    found: list[_Element] = []
    pending = [root]
    while pending:
        node = pending.pop(0)
        for child in node.children:
            if not isinstance(child, _Element):
                continue
            if child.tag == tag:
                found.append(child)
            pending.append(child)
    return found


def _is_skipped(element: _Element) -> bool:
    return element.tag in _SKIP_TEXT_TAGS or bool(element.classes & _NON_CONTENT_CLASSES)


def _extract_body_text(document: _Element) -> str:
    container = _select_container(document)
    pieces: list[str] = []
    for child in container.children:
        _collect_text(child, pieces)
    return _normalize_text("".join(pieces))


def _select_container(document: _Element) -> _Element:
    for tag in ("article", "main", "body"):
        found = _find_all(document, tag)
        if found:
            return found[0]
    return document


def _collect_text(node: _Element | str, pieces: list[str]) -> None:
    if isinstance(node, str):
        pieces.append(node)
        return
    if _is_skipped(node):
        return
    if node.tag in _BLOCK_TAGS:
        pieces.append(" ")
    for child in node.children:
        _collect_text(child, pieces)
    if node.tag in _BLOCK_TAGS:
        pieces.append(" ")


def _raw_text(element: _Element) -> str:
    """Text of ``element`` ignoring the content rules (used for title/h1)."""
    pieces: list[str] = []
    for child in element.children:
        _collect_raw_text(child, pieces)
    return _normalize_text("".join(pieces))


def _collect_raw_text(node: _Element | str, pieces: list[str]) -> None:
    if isinstance(node, str):
        pieces.append(node)
        return
    if node.tag in {"script", "style", "template"}:
        return
    if node.tag in _BLOCK_TAGS:
        pieces.append(" ")
    for child in node.children:
        _collect_raw_text(child, pieces)
    if node.tag in _BLOCK_TAGS:
        pieces.append(" ")


def _normalize_text(value: str) -> str:
    return _WHITESPACE_RUN.sub(" ", value).strip()


def _extract_title(document: _Element) -> str:
    og_title = _meta_content(document, "og:title")
    if og_title:
        return og_title
    titles = _find_all(document, "title")
    if titles:
        title_text = _raw_text(titles[0])
        if title_text:
            return title_text
    return _extract_h1(document)


def _extract_h1(document: _Element) -> str:
    headings = _find_all(document, "h1")
    return _raw_text(headings[0]) if headings else ""


def _meta_content(document: _Element, key: str) -> str | None:
    for element in _find_all(document, "meta"):
        if key not in {element.attrs.get("property"), element.attrs.get("name")}:
            continue
        content = _normalize_text(element.attrs.get("content", ""))
        if content:
            return content
    return None


def _jsonld_nodes(document: _Element) -> list[dict[str, Any]]:
    """Top-level JSON-LD objects (``@graph`` members included) in order."""
    nodes: list[dict[str, Any]] = []
    for script in _find_all(document, "script"):
        if script.attrs.get("type", "").strip().lower() != JSONLD_SCRIPT_TYPE:
            continue
        payload = _script_text(script)
        try:
            decoded = json.loads(payload)
        except json.JSONDecodeError:
            continue
        nodes.extend(_iter_jsonld_objects(decoded))
    return nodes


def _script_text(element: _Element) -> str:
    """Raw text children of ``element`` (used for JSON-LD bodies)."""
    return "".join(child for child in element.children if isinstance(child, str))


def _iter_jsonld_objects(payload: Any) -> Iterator[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            yield from _iter_jsonld_objects(item)
        return
    if not isinstance(payload, dict):
        return
    yield payload
    graph = payload.get("@graph")
    if graph is not None:
        yield from _iter_jsonld_objects(graph)


def _extract_jsonld_types(nodes: list[dict[str, Any]]) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for node in nodes:
        raw = node.get("@type")
        values = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
        for value in values:
            if isinstance(value, str) and value not in seen:
                seen.add(value)
                ordered.append(value)
    return tuple(ordered)


def _extract_updated_at(document: _Element, nodes: list[dict[str, Any]]) -> date | None:
    for node in nodes:
        raw = node.get("dateModified")
        if isinstance(raw, str):
            parsed = _parse_date(raw)
            if parsed is not None:
                return parsed
    modified = _meta_content(document, "article:modified_time")
    return _parse_date(modified) if modified else None


def _parse_date(value: str) -> date | None:
    match = _DATE_PREFIX.match(value.strip())
    if match is None:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None
