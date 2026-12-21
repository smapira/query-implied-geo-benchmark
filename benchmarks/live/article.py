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
from urllib.request import Request, urlopen

from qigeo.urls import normalize_url

DEFAULT_TIMEOUT = 30.0
"""Default HTTP timeout in seconds for :func:`fetch_article`."""

MIN_BODY_CHARS = 1000
"""Minimum extracted body length. Shorter extractions raise an error."""

USER_AGENT = "qigeo-live-validation/0.1 (+https://github.com/smapira/query-implied-geo-benchmark)"

JSONLD_SCRIPT_TYPE = "application/ld+json"

# Tracking query parameters removed by :func:`normalize_url` are defined in
# :mod:`qigeo.urls`.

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
        headings: Section heading texts (``h2``-``h6``) inside the extracted
            article container, in document order, with site chrome excluded.
        faq_questions: Question texts from JSON-LD ``FAQPage``/``Question``
            nodes, in document order, de-duplicated.
    """

    url: str
    title: str
    h1: str
    body_text: str
    sha256: str
    updated_at: date | None
    fetched_at: datetime
    jsonld_types: tuple[str, ...]
    headings: tuple[str, ...] = ()
    faq_questions: tuple[str, ...] = ()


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

    The body is the text of the first ``<article>``, ``<main>`` or
    ``<body>`` element whose prose reaches :data:`MIN_BODY_CHARS` (see
    :func:`_select_container`), so an empty placeholder container does not
    hide the rest of the page. Site chrome listed in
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
            f"({len(body_text)} chars < {MIN_BODY_CHARS}); "
            "the page may be rendered by JavaScript, be a listing or top page, "
            "or not be an article"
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
        headings=_extract_headings(document),
        faq_questions=_extract_faq_questions(nodes),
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
    return _container_text(container)


def _container_text(container: _Element) -> str:
    pieces: list[str] = []
    for child in container.children:
        _collect_text(child, pieces)
    return _normalize_text("".join(pieces))


def _select_container(document: _Element) -> _Element:
    """Return the container whose prose supplies the body and headings.

    Candidates are every ``<article>``, ``<main>`` and ``<body>`` element in
    document order, then the document itself. The first candidate whose prose
    reaches :data:`MIN_BODY_CHARS` wins; when none reaches it, the candidate
    with the longest prose is returned so the "too short" error reports what
    the page actually offered.

    Choosing by length rather than taking the first container matters for
    pages that ship an empty placeholder element: a site home page can have an
    empty ``<main>`` and render its content into sibling sections, in which case
    ``<body>`` holds the text.
    """
    best = document
    best_len = len(_container_text(document))
    for tag in ("article", "main", "body"):
        for candidate in _find_all(document, tag):
            text_len = len(_container_text(candidate))
            if text_len >= MIN_BODY_CHARS:
                return candidate
            if text_len > best_len:
                best, best_len = candidate, text_len
    return best


def _collect_text(node: _Element | str, pieces: list[str]) -> None:
    # Iterative pre/post-order walk: real pages can nest elements deeper than
    # Python's recursion limit (unclosed tags in malformed HTML), and the body
    # extraction must not depend on the nesting depth.
    pending: list[tuple[_Element | str, bool]] = [(node, False)]
    while pending:
        current, closing = pending.pop()
        if isinstance(current, str):
            pieces.append(current)
            continue
        if closing:
            pieces.append(" ")
            continue
        if _is_skipped(current):
            continue
        if current.tag in _BLOCK_TAGS:
            pieces.append(" ")
            pending.append((current, True))
        pending.extend((child, False) for child in reversed(current.children))


def _raw_text(element: _Element) -> str:
    """Text of ``element`` ignoring the content rules (used for title/h1)."""
    pieces: list[str] = []
    for child in element.children:
        _collect_raw_text(child, pieces)
    return _normalize_text("".join(pieces))


def _collect_raw_text(node: _Element | str, pieces: list[str]) -> None:
    # Iterative for the same reason as _collect_text.
    pending: list[tuple[_Element | str, bool]] = [(node, False)]
    while pending:
        current, closing = pending.pop()
        if isinstance(current, str):
            pieces.append(current)
            continue
        if closing:
            pieces.append(" ")
            continue
        if current.tag in {"script", "style", "template"}:
            continue
        if current.tag in _BLOCK_TAGS:
            pieces.append(" ")
            pending.append((current, True))
        pending.extend((child, False) for child in reversed(current.children))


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
        except (json.JSONDecodeError, RecursionError):
            # JSON-LD is optional metadata: unparsable or pathologically deep
            # blocks are skipped instead of failing the extraction.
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
        for value in _jsonld_types(node):
            if value not in seen:
                seen.add(value)
                ordered.append(value)
    return tuple(ordered)


def _jsonld_types(node: dict[str, Any]) -> list[str]:
    raw = node.get("@type")
    values = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [value for value in values if isinstance(value, str)]


def _extract_headings(document: _Element) -> tuple[str, ...]:
    """Return ``h2``-``h6`` heading texts from the article container."""
    headings: list[str] = []
    _collect_headings(_select_container(document), headings)
    return tuple(headings)


def _collect_headings(node: _Element | str, headings: list[str]) -> None:
    # Iterative pre-order walk (see _collect_text).
    pending: list[_Element | str] = [node]
    while pending:
        current = pending.pop()
        if isinstance(current, str) or _is_skipped(current):
            continue
        if current.tag in {"h2", "h3", "h4", "h5", "h6"}:
            text = _raw_text(current)
            if text:
                headings.append(text)
            continue
        pending.extend(reversed(current.children))


def _extract_faq_questions(nodes: list[dict[str, Any]]) -> tuple[str, ...]:
    """Return question names from JSON-LD ``FAQPage`` / ``Question`` nodes."""
    questions: list[str] = []
    seen: set[str] = set()

    def _add(candidate: Any) -> None:
        if not isinstance(candidate, str):
            return
        text = _normalize_text(candidate)
        if not text or text in seen:
            return
        seen.add(text)
        questions.append(text)

    for node in nodes:
        for question_node in _faq_question_nodes(node):
            _add(question_node.get("name"))
    return tuple(questions)


def _faq_question_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if "FAQPage" in _jsonld_types(node):
        main_entity = node.get("mainEntity")
        entries = main_entity if isinstance(main_entity, list) else [main_entity]
        for entry in entries:
            if isinstance(entry, dict):
                yield entry
    if "Question" in _jsonld_types(node):
        yield node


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
