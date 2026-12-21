"""Tests for the live article fetcher and extractor (issue #1).

Every test runs offline with sockets blocked. The page under test is
synthetic HTML that mimics the thch-vape.shop article markup (``<article
class="ed-article">`` inside ``<main>``, hero ``<h1>``, ``og:title``, JSON-LD
blocks, table of contents, PR cards, comments form, site footer); no page
content is stored in the repository.
"""

from __future__ import annotations

import hashlib
import socket
from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime
from email.message import Message
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from benchmarks.live.article import (
    MIN_BODY_CHARS,
    Article,
    ArticleExtractionError,
    ArticleFetchError,
    extract_article,
    fetch_article,
    normalize_url,
)

ARTICLE_URL = "https://www.thch-vape.shop/guide/substance/cbx"
ARTICLE_TITLE = "CBX とは？成分・規制・安全性の現状（2026年版）"
SITE_TITLE = f"{ARTICLE_TITLE}｜物質辞典ガイド"
FETCHED_AT = datetime(2026, 12, 20, 9, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _FakeResponse:
    """Context-manager stand-in for the ``urlopen`` return value."""

    def __init__(self, body: str, *, charset: str = "utf-8") -> None:
        self._body = body.encode(charset)
        self.headers = Message()
        self.headers["Content-Type"] = f"text/html; charset={charset}"

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _FakeOpener:
    """Stand-in for ``urllib.request.urlopen`` that records the request."""

    def __init__(
        self,
        response: _FakeResponse | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request: Any, timeout: float | None = None) -> Any:
        self.calls.append({"url": request.full_url, "timeout": timeout, "headers": request.headers})
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def _filler(
    paragraph: str = "CBX は文献上の名称と市場品の名称が同じ語であり、同一性は確認されていない。",
) -> str:
    """Return Japanese prose longer than :data:`MIN_BODY_CHARS`."""
    repeats = MIN_BODY_CHARS * 2 // len(paragraph) + 1
    return "".join(f"<p>{paragraph}</p>" for _ in range(repeats))


# Promotional widget the site injects into the article: only its heading and
# its card grid are text, both are site chrome.
_WIDGET_SECTION = (
    '<section class="ed-section-box">'
    '<h2 class="mt-0 ed-heading-with-icon"><span>おすすめ商品</span></h2>'
    '<div class="ed-card-grid">'
    '<article class="ed-card">CBX CORE Premium VAPEリキッド</article>'
    "</div></section>"
)


def _page(
    body_html: str | None = None,
    *,
    article_html: str | None = None,
    head_html: str = "",
) -> str:
    """Build a synthetic thch-vape.shop-like page."""
    content = article_html if article_html is not None else f"<section>{_filler()}</section>"
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>{SITE_TITLE}</title>
{head_html}
<meta property="og:title" content="{ARTICLE_TITLE}">
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"Article"}}</script>
<style>.ed-article{{color:#2d3940}}</style>
</head>
<body>
<main class="ec-layoutRole__main" id="main">
<div class="ed-shell">
<nav class="ed-nav"><a href="/guide">ガイド一覧</a></nav>
<header class="ed-hero"><h1>{ARTICLE_TITLE}</h1></header>
<div class="ed-layout">
<article class="ed-article">
<h2 class="visually-hidden">記事本文</h2>
<div class="ed-toc-box">目次 導入 法的位置づけ</div>
<div class="ed-cta">PR 理解したあとで、関連商品を見てみる</div>
{content}
{_WIDGET_SECTION}
<nav class="ed-article-nav">前の記事 次の記事</nav>
<section class="ed-comments">コメント まだコメントはありません。</section>
<script>var tracking = "記事トラッキング";</script>
</article>
<aside><section class="ed-side-box">物質辞典の人気記事</section></aside>
</div>
</div>
</main>
<footer class="ec-footerRole">リキッド通販ショップ</footer>
</body>
</html>"""


# --- normalize_url ---------------------------------------------------------


def test_normalize_url_removes_tracking_parameters_and_fragment() -> None:
    """utm_* 等のトラッキングパラメータとフラグメントを除去する。"""
    url = f"{ARTICLE_URL}?utm_source=x&utm_medium=social&id=42&gclid=abc#faq"

    assert normalize_url(url) == f"{ARTICLE_URL}?id=42"


def test_normalize_url_keeps_https_and_plain_url() -> None:
    """パラメータの無い https URL はそのまま返る。"""
    assert normalize_url(ARTICLE_URL) == ARTICLE_URL
    assert normalize_url(f"{ARTICLE_URL}?id=42") == f"{ARTICLE_URL}?id=42"


def test_normalize_url_lowercases_scheme_and_host_and_drops_default_port() -> None:
    """スキームとホストを小文字化し、既定ポートを落とす。"""
    assert normalize_url("HTTPS://WWW.THCH-VAPE.SHOP:443/guide/substance/cbx") == ARTICLE_URL
    assert normalize_url("http://www.thch-vape.shop:80/guide") == "http://www.thch-vape.shop/guide"
    assert normalize_url("https://www.thch-vape.shop:8443/guide") == (
        "https://www.thch-vape.shop:8443/guide"
    )


def test_normalize_url_keeps_path_case() -> None:
    """パスの大文字小文字は保持する。"""
    assert normalize_url("https://www.thch-vape.shop/Guide/CBX") == (
        "https://www.thch-vape.shop/Guide/CBX"
    )


def test_normalize_url_rejects_non_http_url() -> None:
    """相対 URL や http(s) 以外のスキームは ValueError。"""
    for bad in ("/guide/substance/cbx", "file:///tmp/cbx.html", "", "ftp://example.com/a"):
        with pytest.raises(ValueError):
            normalize_url(bad)


# --- extract_article -------------------------------------------------------


def test_extract_article_returns_frozen_article() -> None:
    """抽出結果は frozen dataclass で、決定的な値を持つ。"""
    article = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert isinstance(article, Article)
    assert article.url == ARTICLE_URL
    assert article.title == ARTICLE_TITLE
    assert article.h1 == ARTICLE_TITLE
    assert article.fetched_at == FETCHED_AT
    assert article.updated_at is None
    assert article.jsonld_types == ("Article",)
    with pytest.raises(FrozenInstanceError):
        article.title = "other"  # type: ignore[misc]


def test_extract_article_sha256_is_digest_of_body_text() -> None:
    """sha256 は本文テキスト（UTF-8）のダイジェストである。"""
    article = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    expected = hashlib.sha256(article.body_text.encode("utf-8")).hexdigest()
    assert article.sha256 == expected
    assert len(article.body_text) >= MIN_BODY_CHARS


def test_extract_article_is_deterministic() -> None:
    """同じ HTML からは同じ本文と sha256 が出る。"""
    first = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT)
    second = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert first == second


def test_extract_article_drops_site_chrome() -> None:
    """ナビ・フッタ・目次・PR・コメント・script/style のテキストを含めない。"""
    body = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT).body_text

    for chrome in (
        "ガイド一覧",
        "記事本文",
        "目次 導入",
        "関連商品を見てみる",
        "おすすめ商品",
        "CBX CORE Premium VAPEリキッド",
        "前の記事 次の記事",
        "まだコメントはありません",
        "記事トラッキング",
        "物質辞典の人気記事",
        "リキッド通販ショップ",
        "color:#2d3940",
    ):
        assert chrome not in body, chrome
    assert "CBX は文献上の名称" in body


def test_extract_article_normalizes_whitespace_across_blocks() -> None:
    """ブロック境界は空白で区切られ、連続空白は 1 個に畳まれる。"""
    html = _page(
        article_html=(
            "<section><h2>見出し</h2>"
            f"<p>{_filler()}</p>"
            "<ul><li>項目1</li><li>項目2</li></ul></section>"
        )
    )
    body = extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT).body_text

    assert "  " not in body
    assert "見出し " in body
    assert "項目1 項目2" in body


def test_extract_article_handles_deeply_nested_html() -> None:
    """再帰上限を超える深い入れ子でも本文・見出しの抽出が落ちない。"""
    depth = 1500
    nested_heading = "<span>" * depth + "深い見出し" + "</span>" * depth
    nested = "<div>" * depth + f"<h2>{nested_heading}</h2><p>{_filler()}</p>" + "</div>" * depth
    html = _page(article_html=f"<section>{nested}</section>")

    article = extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert "CBX は文献上の名称" in article.body_text
    assert "深い見出し" in article.headings


def test_extract_article_prefers_og_title_then_title_then_h1() -> None:
    """タイトルは og:title → <title> → h1 の順で決まる。"""
    head = '<meta property="og:title" content="OG タイトル">'
    assert extract_article(_page(head_html=head), url=ARTICLE_URL, fetched_at=FETCHED_AT).title == (
        "OG タイトル"
    )

    no_og = _page().replace(f'<meta property="og:title" content="{ARTICLE_TITLE}">', "")
    assert extract_article(no_og, url=ARTICLE_URL, fetched_at=FETCHED_AT).title == SITE_TITLE

    no_title = no_og.replace(f"<title>{SITE_TITLE}</title>", "")
    assert extract_article(no_title, url=ARTICLE_URL, fetched_at=FETCHED_AT).title == ARTICLE_TITLE


def test_extract_article_collects_jsonld_types_in_order() -> None:
    """JSON-LD の @type を文書順・重複なしで集める。"""
    head = (
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"Organization"}</script>'
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@graph":['
        '{"@type":"FAQPage"},{"@type":"BreadcrumbList"}]}</script>'
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":["Article","NewsArticle"]}</script>'
        '<script type="application/ld+json">not json</script>'
    )
    article = extract_article(_page(head_html=head), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.jsonld_types == (
        "Organization",
        "FAQPage",
        "BreadcrumbList",
        "Article",
        "NewsArticle",
    )


def test_extract_article_reads_updated_at_from_jsonld_date_modified() -> None:
    """JSON-LD の dateModified を更新日として読む。"""
    head = (
        '<meta property="article:modified_time" content="2026-11-01T00:00:00Z">'
        '<script type="application/ld+json">'
        '{"@type":"Article","dateModified":"2026-12-20T04:05:06+09:00"}</script>'
    )
    article = extract_article(_page(head_html=head), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.updated_at == date(2026, 12, 20)


def test_extract_article_falls_back_to_meta_modified_time() -> None:
    """dateModified が無ければ article:modified_time を使う。"""
    head = '<meta property="article:modified_time" content="2026-11-01">'
    article = extract_article(_page(head_html=head), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.updated_at == date(2026, 11, 1)


def test_extract_article_ignores_unparsable_updated_at() -> None:
    """日付として解釈できない値は None になる。"""
    head = '<meta property="article:modified_time" content="先週">'
    article = extract_article(_page(head_html=head), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.updated_at is None


def test_extract_article_stores_normalized_url() -> None:
    """Article.url は正規化済みの URL になる。"""
    article = extract_article(
        _page(),
        url=f"{ARTICLE_URL}?utm_source=x#faq",
        fetched_at=FETCHED_AT,
    )

    assert article.url == ARTICLE_URL


def test_extract_article_falls_back_to_main_without_article_element() -> None:
    """<article> が無いページは <main> の本文を使う。"""
    html = (
        _page()
        .replace('<article class="ed-card">CBX CORE Premium VAPEリキッド</article>', "")
        .replace('<article class="ed-article">', '<div class="ed-body">')
        .replace("</article>\n<aside>", "</div>\n<aside>")
    )
    body = extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT).body_text

    assert "CBX は文献上の名称" in body
    assert "ガイド一覧" not in body


def test_extract_article_falls_back_to_body_when_main_is_empty() -> None:
    """空の <main> があるページは <body> の本文を使う（トップページ等）。"""
    paragraph = "ページの説明文です。" * (MIN_BODY_CHARS // 5)
    html = (
        "<html><head><title>トップ</title></head><body>"
        "<header><nav>メニュー</nav></header>"
        '<main class="ec-layoutRole__main"></main>'
        f'<div class="content"><h2>成分から選ぶ</h2><p>{paragraph}</p></div>'
        "<footer>フッター</footer>"
        "</body></html>"
    )

    article = extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert "ページの説明文です。" in article.body_text
    assert "メニュー" not in article.body_text
    assert "成分から選ぶ" in article.headings


def test_extract_article_error_names_likely_causes() -> None:
    """短すぎるエラーは URL・閾値に加えて想定原因を述べる。"""
    html = "<html><body><main></main></body></html>"

    with pytest.raises(ArticleExtractionError) as exc_info:
        extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT)

    message = str(exc_info.value)
    assert ARTICLE_URL in message
    assert str(MIN_BODY_CHARS) in message
    assert "JavaScript" in message


def test_extract_article_raises_when_body_is_too_short() -> None:
    """抽出本文が短すぎる場合は明示的なエラーになる。"""
    html = _page(article_html="<section><p>短い本文。</p></section>")

    with pytest.raises(ArticleExtractionError) as exc_info:
        extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert ARTICLE_URL in str(exc_info.value)
    assert str(MIN_BODY_CHARS) in str(exc_info.value)


# --- fetch_article ---------------------------------------------------------


def test_fetch_article_uses_opener_and_extracts_body() -> None:
    """opener 差し替えで HTTP 取得を検証でき、抽出まで行う。"""
    opener = _FakeOpener(_FakeResponse(_page()))

    article = fetch_article(ARTICLE_URL, timeout=5.0, opener=opener)

    assert article.title == ARTICLE_TITLE
    assert article.fetched_at.tzinfo is not None
    assert len(opener.calls) == 1
    assert opener.calls[0]["url"] == ARTICLE_URL
    assert opener.calls[0]["timeout"] == 5.0
    assert "qigeo-live-validation" in opener.calls[0]["headers"]["User-agent"]


def test_fetch_article_decodes_with_response_charset() -> None:
    """Content-Type の charset でデコードする。"""
    html = f"<html><body><article><p>{'あ' * (MIN_BODY_CHARS + 1)}</p></article></body></html>"
    opener = _FakeOpener(_FakeResponse(html, charset="shift_jis"))

    article = fetch_article(ARTICLE_URL, opener=opener)

    assert "あ" * 10 in article.body_text


def test_fetch_article_maps_http_error() -> None:
    """HTTP エラーは ArticleFetchError に変換される。"""
    error = HTTPError(ARTICLE_URL, 404, "Not Found", Message(), None)

    with pytest.raises(ArticleFetchError) as exc_info:
        fetch_article(ARTICLE_URL, opener=_FakeOpener(error=error))

    assert "404" in str(exc_info.value)
    assert ARTICLE_URL in str(exc_info.value)


def test_fetch_article_maps_timeout_and_connection_errors() -> None:
    """タイムアウト・接続エラーは ArticleFetchError に変換される。"""
    for error in (
        TimeoutError("timed out"),
        URLError(TimeoutError("timed out")),
        URLError("Name or service not known"),
    ):
        with pytest.raises(ArticleFetchError) as exc_info:
            fetch_article(ARTICLE_URL, opener=_FakeOpener(error=error))

        assert ARTICLE_URL in str(exc_info.value)


def test_fetch_article_raises_extraction_error_on_empty_page() -> None:
    """本文が取れないページは ArticleExtractionError になる。"""
    opener = _FakeOpener(_FakeResponse("<html><body><p>204 見つかりません</p></body></html>"))

    with pytest.raises(ArticleExtractionError):
        fetch_article(ARTICLE_URL, opener=opener)


# --- headings and FAQ questions -------------------------------------------


def test_extract_article_collects_headings_and_faq_questions() -> None:
    """見出し（h2〜h6）と JSON-LD FAQ の質問を、サイトクロムを除いて収集する。"""
    html = _page(
        article_html=(
            "<section><h2>法的位置づけ</h2><p>"
            f"{_filler()}</p><h3>規制の経緯</h3><p>本文。</p></section>"
        ),
        head_html=(
            '<script type="application/ld+json">'
            '{"@type":"FAQPage","mainEntity":['
            '{"@type":"Question","name":"CBX は安全ですか"},'
            '{"@type":"Question","name":"CBX の成分は？"}]}'
            "</script>"
        ),
    )

    article = extract_article(html, url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.headings == ("法的位置づけ", "規制の経緯")
    assert article.faq_questions == ("CBX は安全ですか", "CBX の成分は？")
    # サイトクロームの見出し（visually-hidden の「記事本文」、おすすめ商品）は含まない。
    assert "記事本文" not in article.headings
    assert "おすすめ商品" not in article.headings


def test_extract_article_headings_and_faq_default_to_empty() -> None:
    """見出しも FAQ も無いページでは空タプルになる。"""
    article = extract_article(_page(), url=ARTICLE_URL, fetched_at=FETCHED_AT)

    assert article.headings == ()
    assert article.faq_questions == ()
