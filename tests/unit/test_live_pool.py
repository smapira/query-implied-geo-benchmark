"""Tests for the fixed-pool GEO comparison (issue #4).

Every test runs offline: sockets are blocked, the web search client, LLM
client and page fetcher are local fakes, and all pages are synthetic text.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live import pool_runner as pool_runner_module
from benchmarks.live._common import ConfigError
from benchmarks.live.article import Article, ArticleExtractionError, ArticleFetchError
from benchmarks.live.pool import (
    DATASET_REVISION,
    REASON_DUPLICATE,
    REASON_EXTRACTION_FAILED,
    REASON_FETCH_FAILED,
    REASON_INVALID_URL,
    REASON_MAX_COMPETITORS,
    REASON_TARGET_SITE,
    REASON_TARGET_URL,
    SKIP_NO_COMPETITORS_AFTER_FETCH,
    SKIP_NO_EXTERNAL_CITATIONS,
    TARGET_ITEM_ID,
    PoolLimits,
    build_query_pool,
    build_target_source,
    optimization_document,
    select_external_citations,
)
from benchmarks.live.pool_runner import (
    BASELINE_OPTIMIZER,
    BUDGET_METHOD,
    COST_NOTE,
    PoolRunnerConfig,
    build_report,
    load_config,
    main,
    parse_config,
    run_pool_benchmark,
    select_queries,
)
from benchmarks.live.qi_geo_review import ReviewError, excerpt_text
from benchmarks.live.queries import load_queries, load_query_set
from qigeo.llm import (
    LLMRequestError,
    LLMResponse,
    Usage,
    WebCitation,
    WebSearchAnswer,
    normalize_url,
)
from qigeo.manifest import sha256_file
from qigeo.optimizers import QiGeoOptimizer, list_optimizers
from qigeo.optimizers.qi_geo import QiGeoConfig
from qigeo.optimizers.qi_geo.blocks import extract_blocks
from qigeo.optimizers.qi_geo.edits import append_addition

REPO_ROOT = Path(__file__).resolve().parents[2]
POOL_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-pool.yaml"
QI_GEO_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-qi-geo.yaml"
FULL_POOL_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-full-pool.yaml"
PARAPHRASE_POOL_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-paraphrases-expanded-h2.yaml"
EXPANDED_PARAPHRASES_PATH = REPO_ROOT / "configs" / "live-cbx-paraphrases-expanded.yaml"
TARGET_URL = "https://www.thch-vape.shop/guide/substance/cbx"
TARGET_SITE = "https://www.thch-vape.shop"
TARGET_SITE_HOST = "www.thch-vape.shop"
COMP_A = "https://example.com/a"
COMP_B = "https://example.org/b"
COMP_C = "https://example.net/c"
MODEL = "gpt-5.4-mini"
REVIEW_SOURCE_ID = f"{TARGET_ITEM_ID}:source:0"
REVIEW_BODY = (
    "Alpha block says the sample stays dry.\n\n"
    "Beta block says the sample stays cool.\n\n"
    "Gamma block says storage is simple.\n\n"
    "Delta block says packaging is sealed.\n"
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _FakeWebSearchClient:
    def __init__(
        self,
        outcomes: dict[str, list[WebCitation]] | None = None,
        *,
        default: list[WebCitation] | None = None,
        usage: Usage | None = None,
        web_search_calls: int | None = 1,
        web_search_calls_source: str | None = "search_queries_proxy",
        search_queries: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self._outcomes = outcomes or {}
        self._default = default or []
        self._usage = usage or Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        self._web_search_calls = web_search_calls
        self._web_search_calls_source = web_search_calls_source
        self._search_queries = search_queries
        self.calls: list[tuple[str, str]] = []

    def answer(self, query: str, *, model: str) -> WebSearchAnswer:
        self.calls.append((query, model))
        citations = self._outcomes.get(query, self._default)
        queries = (query,) if self._search_queries is None else tuple(self._search_queries)
        return WebSearchAnswer(
            answer_text="search answer",
            citations=tuple(citations),
            search_queries=queries,
            usage=self._usage,
            model=model,
            web_search_calls=self._web_search_calls,
            web_search_calls_source=self._web_search_calls_source,
        )


class _FakeLLM:
    provider = "fake"

    def __init__(
        self,
        handler: Any | None = None,
        *,
        usage: Usage | None = None,
        fail_on_call: int | None = None,
    ) -> None:
        self._handler = handler or _default_llm_handler
        self._usage = usage or Usage(prompt_tokens=20, completion_tokens=10, total_tokens=30)
        self._fail_on_call = fail_on_call
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        prompt: str,
        system: str | None = None,
        model: str,
        temperature: float,
        n: int,
        max_tokens: int,
    ) -> LLMResponse:
        index = len(self.calls)
        self.calls.append(
            {
                "prompt": prompt,
                "system": system,
                "model": model,
                "temperature": temperature,
                "n": n,
                "max_tokens": max_tokens,
            }
        )
        if self._fail_on_call is not None and index == self._fail_on_call:
            raise LLMRequestError("boom")
        texts = self._handler(prompt, system, n)
        return LLMResponse(texts=texts, usage=self._usage, model=model, provider=self.provider)


def _default_llm_handler(prompt: str, system: str | None, n: int) -> tuple[str, ...]:
    del system
    if "### Source" in prompt:
        return tuple(f"Answer sample {index}." for index in range(n))
    return ("```\nOPTIMIZED_TARGET\n```",)


def _improvement_handler(prompt: str, system: str | None, n: int) -> tuple[str, ...]:
    """Optimizer returns OPTIMIZED_TARGET; improved answers cite source 1."""
    del system
    if "### Source" not in prompt:
        return ("```\nOPTIMIZED_TARGET\n```",)
    if "OPTIMIZED_TARGET" in prompt:
        return tuple("Improved answer cites target [1]." for _ in range(n))
    return tuple("Baseline answer cites competitor [2]." for _ in range(n))


def _qi_geo_non_json_handler(prompt: str, system: str | None, n: int) -> tuple[str, ...]:
    """Answers are synthetic; QI-GEO stage responses are non-JSON (fail closed)."""
    del system
    if "### Source" in prompt:
        return tuple(f"Synthetic answer {index} [1]." for index in range(n))
    return ("not json",)


class _FakeFetcher:
    def __init__(self, pages: dict[str, Article | BaseException]) -> None:
        self._pages = pages
        self.calls: list[str] = []

    def __call__(self, url: str) -> Article:
        self.calls.append(url)
        page = self._pages.get(url)
        if page is None:
            raise ArticleFetchError(f"GET {url} failed: not found")
        if isinstance(page, BaseException):
            raise page
        return page


def _citation(
    url: str,
    start_index: int | None = 0,
    end_index: int | None = 10,
    *,
    title: str = "title",
) -> WebCitation:
    try:
        normalized = normalize_url(url)
    except ValueError:
        normalized = url
    return WebCitation(
        url=url,
        normalized_url=normalized,
        title=title,
        start_index=start_index,
        end_index=end_index,
    )


def _article(url: str, body: str = "body text", *, title: str = "page") -> Article:
    return Article(
        url=normalize_url(url),
        title=title,
        h1=title,
        body_text=body,
        sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        updated_at=None,
        fetched_at=datetime(2026, 12, 21, tzinfo=UTC),
        jsonld_types=(),
    )


def _write_queries(
    tmp_path: Path,
    queries: list[str] | None = None,
    *,
    name: str = "queries.yaml",
) -> Path:
    entries = [
        {"query": query, "source": "gsc", "note": f"note {index}"}
        for index, query in enumerate(queries or ["q1"])
    ]
    document = {"target_url": TARGET_URL, "target_site": TARGET_SITE, "queries": entries}
    path = tmp_path / name
    path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _write_pricing(
    tmp_path: Path,
    models: dict[str, Any] | None = None,
    *,
    web_search_per_1000_calls_usd: float | None = 10.0,
) -> Path:
    if models is None:
        models = {MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0}}
    document: dict[str, Any] = {"models": models}
    if web_search_per_1000_calls_usd is not None:
        document["web_search_per_1000_calls_usd"] = web_search_per_1000_calls_usd
    path = tmp_path / "pricing.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def _write_config(
    tmp_path: Path,
    *,
    queries_path: Path | None = None,
    pricing_path: Path | None = None,
    experiments_dir: Path | None = None,
    cache_path: Path | None = None,
    model: str = MODEL,
    overrides: dict[str, Any] | None = None,
) -> Path:
    document: dict[str, Any] = {
        "model": model,
        "temperature": 0.0,
        "n": 2,
        "max_tokens": 128,
        "queries_path": str(queries_path or _write_queries(tmp_path)),
        "optimizers": ["identity", "generic_llm"],
        "pool": {"max_competitors": 4, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        "llm": {"provider": "openai_compatible"},
        "web_search": {"provider": "openai_web_search"},
        "cache": {
            "enabled": cache_path is not None,
            "path": str(cache_path) if cache_path else None,
        },
        "pricing_path": str(pricing_path or _write_pricing(tmp_path)),
        "experiments_dir": str(experiments_dir or tmp_path / "experiments"),
        "budget_usd": 10.0,
    }
    if overrides:
        document.update(overrides)
    path = tmp_path / "pool.yaml"
    path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _read_records(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _pages(*, body_size: int = 20) -> dict[str, Article | BaseException]:
    return {
        TARGET_URL: _article(TARGET_URL, "Target article body. " * body_size, title="CBX"),
        COMP_A: _article(COMP_A, "Competitor A body. " * body_size, title="A"),
        COMP_B: _article(COMP_B, "Competitor B body. " * body_size, title="B"),
        COMP_C: _article(COMP_C, "Competitor C body. " * body_size, title="C"),
    }


def _pool_outcomes() -> dict[str, list[WebCitation]]:
    return {
        "q1": [
            _citation(TARGET_URL),
            _citation(f"{TARGET_SITE}/guide/other"),
            _citation(COMP_A),
            _citation(COMP_A),
            _citation(COMP_B),
            _citation(COMP_C),
        ],
        "q2": [_citation(COMP_A), _citation(COMP_B)],
        "q3": [_citation(TARGET_URL)],
    }


def _review_item(
    item_id: str,
    block: Any,
    addition: str | None,
    *,
    decision: str = "approve",
    grounding: list[str] | None = None,
    source_id: str = REVIEW_SOURCE_ID,
    anchor_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "source_id": source_id,
        "anchor_id": anchor_id or block.anchor_id,
        "block_sha256": hashlib.sha256(block.text.encode("utf-8")).hexdigest(),
        "block_excerpt": excerpt_text(block.text),
        "addition": addition,
        "grounding": grounding if grounding is not None else ["synthetic grounding"],
        "decision": decision,
        "reviewer": "reviewer-a",
        "note": "synthetic decision",
    }


def _write_review_file(
    tmp_path: Path, items: list[dict[str, Any]], *, name: str = "review.yaml"
) -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump({"version": 1, "items": items}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


# --- configuration ---------------------------------------------------------


def test_committed_paraphrase_pool_config_uses_the_h3_query_subset() -> None:
    """configs/live-cbx-paraphrases-expanded-h2.yaml が H3 の 34 本で読める。"""
    raw = yaml.safe_load(PARAPHRASE_POOL_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(PARAPHRASE_POOL_CONFIG_PATH)

    assert isinstance(config, PoolRunnerConfig)
    assert config.model == "gpt-5.4-mini"
    assert config.n == 3
    assert config.temperature == pytest.approx(0.7)
    assert config.queries_path == "configs/live-cbx-paraphrases-expanded.yaml"
    assert config.optimizers == (
        "identity",
        "original_geo_cite_sources",
        "original_geo_statistics_addition",
        "original_geo_fluency_optimization",
        "generic_llm",
        "qi_geo",
    )
    assert config.pool == PoolLimits(max_competitors=4, max_chars=6000, fetch_timeout_sec=30.0)
    assert config.llm.provider == "openai_compatible"
    assert config.web_search.provider == "openai_web_search"
    assert config.cache.enabled is True
    assert config.budget_usd == pytest.approx(6.0)
    assert config.qi_geo.diagnostics is True
    json.dumps(config.to_dict())

    # サブセットは拡張セットの各意図の 1 番目と 3 番目（位置ルール）から取る。
    assert config.queries is not None
    assert len(config.queries) == 34
    selected = select_queries(load_query_set(EXPANDED_PARAPHRASES_PATH), config.queries)
    assert {spec.source for spec in selected} == {"paraphrase"}
    per_intent: dict[str, list[str]] = {}
    for spec in load_queries(EXPANDED_PARAPHRASES_PATH):
        main_query = re.match(r"^主クエリ「([^」]+)」の言い換え: ", spec.note)
        assert main_query, spec.note
        per_intent.setdefault(main_query.group(1), []).append(spec.query)
    expected = tuple(query for queries in per_intent.values() for query in (queries[0], queries[2]))
    assert config.queries == expected


def test_committed_config_loads_without_target_keys() -> None:
    """configs/live-cbx-pool.yaml が読み込め、target_url/site を持たない。"""
    raw = yaml.safe_load(POOL_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(POOL_CONFIG_PATH)

    assert isinstance(config, PoolRunnerConfig)
    assert config.model == "gpt-5.4-mini"
    assert config.n == 3
    assert config.temperature == pytest.approx(0.7)
    assert config.queries is not None and len(config.queries) == 5
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.optimizers == (
        "identity",
        "original_geo_statistics_addition",
        "original_geo_cite_sources",
        "original_geo_quotation_addition",
        "generic_llm",
    )
    assert config.pool == PoolLimits(max_competitors=4, max_chars=6000, fetch_timeout_sec=30.0)
    assert config.llm.provider == "openai_compatible"
    assert config.web_search.provider == "openai_web_search"
    assert config.cache.enabled is True
    assert config.budget_usd == pytest.approx(10.0)
    assert config.qi_geo.config.max_gaps == 5
    assert config.qi_geo.diagnostics is True
    json.dumps(config.to_dict())


def test_committed_qi_geo_config_loads_without_target_keys() -> None:
    """configs/live-cbx-qi-geo.yaml が §9.5.2 の H2 パイロット条件で読める。"""
    raw = yaml.safe_load(QI_GEO_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(QI_GEO_CONFIG_PATH)

    assert isinstance(config, PoolRunnerConfig)
    assert config.model == "gpt-5.4-mini"
    assert config.n == 3
    assert config.temperature == pytest.approx(0.7)
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.queries == (
        "cbx リキッド 違法",
        "cbx 成分",
        "cbx とは 大麻",
        "cbx 安全性",
        "cbx 指定薬物",
    )
    assert config.optimizers == ("identity", "generic_llm", "qi_geo")
    assert config.pool == PoolLimits(max_competitors=4, max_chars=6000, fetch_timeout_sec=30.0)
    assert config.llm.provider == "openai_compatible"
    assert config.web_search.provider == "openai_web_search"
    assert config.budget_usd == pytest.approx(1.0)
    # QI-GEO は H1 設定と同じ既定値のまま（H1 の結果に合わせて調整しない）。
    assert config.qi_geo.config == QiGeoConfig()
    assert config.qi_geo.diagnostics is True
    json.dumps(config.to_dict())


def test_committed_full_pool_config_loads_without_target_keys() -> None:
    """configs/live-cbx-full-pool.yaml が §9.5.3 段階 3 の H2 本実験条件で読める。"""
    raw = yaml.safe_load(FULL_POOL_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(FULL_POOL_CONFIG_PATH)

    assert isinstance(config, PoolRunnerConfig)
    assert config.model == "gpt-5.4-mini"
    assert config.n == 3
    assert config.temperature == pytest.approx(0.7)
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    # サブセット指定を外し、queries_path の 17 本すべてを使う。
    assert config.queries is None
    assert config.optimizers == (
        "identity",
        "original_geo_authoritative",
        "original_geo_cite_sources",
        "original_geo_easy_to_understand",
        "original_geo_fluency_optimization",
        "original_geo_keyword_stuffing",
        "original_geo_quotation_addition",
        "original_geo_statistics_addition",
        "original_geo_technical_terms",
        "original_geo_unique_words",
        "generic_llm",
        "qi_geo",
    )
    # レジストリの optimizer 12 件すべてを含む。
    assert len(config.optimizers) == 12
    assert set(config.optimizers) == set(list_optimizers())
    assert config.pool == PoolLimits(max_competitors=4, max_chars=6000, fetch_timeout_sec=30.0)
    assert config.llm.provider == "openai_compatible"
    assert config.web_search.provider == "openai_web_search"
    assert config.cache.enabled is True
    assert config.budget_usd == pytest.approx(5.0)
    # QI-GEO は §9.3 の既定値のまま（H1 の結果に合わせて調整しない）。
    assert config.qi_geo.config == QiGeoConfig()
    assert config.qi_geo.diagnostics is True
    json.dumps(config.to_dict())


def test_minimal_config_applies_documented_defaults() -> None:
    """最小設定（model のみ）に既定値が入る。"""
    config = parse_config({"model": "minimal"})

    assert config.model == "minimal"
    assert config.temperature == pytest.approx(0.7)
    assert config.n == 3
    assert config.max_tokens == 1024
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.queries is None
    assert config.optimizers == (BASELINE_OPTIMIZER,)
    assert config.pool == PoolLimits()
    assert config.llm.provider == "openai_compatible"
    assert config.llm.base_url is None
    assert config.llm.timeout_sec == pytest.approx(180.0)
    assert config.llm.max_attempts == 3
    assert config.llm.max_tokens_param == "auto"
    assert config.web_search.provider == "openai_web_search"
    assert config.cache.enabled is True
    assert config.cache.path is None
    assert config.pricing_path == "configs/pricing.yaml"
    assert config.experiments_dir == "experiments"
    assert config.budget_usd == pytest.approx(10.0)
    assert config.review_file is None


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"model": ""},
        {"model": "m", "unknown": 1},
        {"model": "m", "target_url": TARGET_URL},
        {"model": "m", "target_site": TARGET_SITE},
        {"model": "m", "temperature": -1},
        {"model": "m", "n": 0},
        {"model": "m", "n": True},
        {"model": "m", "max_tokens": 0},
        {"model": "m", "budget_usd": 0},
        {"model": "m", "budget_usd": "10"},
        {"model": "m", "queries_path": ""},
        {"model": "m", "queries": "cbx"},
        {"model": "m", "queries": []},
        {"model": "m", "queries": ["a", "a"]},
        {"model": "m", "optimizers": []},
        {"model": "m", "optimizers": ["generic_llm"]},
        {"model": "m", "optimizers": ["identity", "missing"]},
        {"model": "m", "optimizers": "identity"},
        {"model": "m", "review_file": "experiments/run/qi_geo_review.yaml"},
        {"model": "m", "optimizers": ["identity", "qi_geo"], "review_file": ""},
        {"model": "m", "optimizers": ["identity", "qi_geo"], "review_file": 1},
        {
            "model": "m",
            "optimizers": ["identity", "qi_geo"],
            "qi_geo": {"diagnostics": False},
            "review_file": "experiments/run/qi_geo_review.yaml",
        },
        {"model": "m", "pool": "x"},
        {"model": "m", "pool": {"max_competitors": 0}},
        {"model": "m", "pool": {"max_chars": 0}},
        {"model": "m", "pool": {"fetch_timeout_sec": 0}},
        {"model": "m", "pool": {"extra": 1}},
        {"model": "m", "llm": {"provider": "other"}},
        {"model": "m", "llm": {"provider": "fake", "extra": 1}},
        {"model": "m", "web_search": {"provider": "other"}},
        {"model": "m", "web_search": {"extra": 1}},
        {"model": "m", "cache": {"enabled": "yes"}},
        {"model": "m", "cache": {"extra": 1}},
        {"model": "m", "qi_geo": "x"},
        {"model": "m", "qi_geo": {"extra": 1}},
        {"model": "m", "qi_geo": {"max_gaps": 0}},
        {"model": "m", "qi_geo": {"diagnostics": "true"}},
        {"model": "m", "pricing_path": ""},
        {"model": "m", "experiments_dir": ""},
    ],
)
def test_invalid_config_raises_config_error(data: Any) -> None:
    """未知キー・型不正・範囲外・identity 欠落は ConfigError。"""
    with pytest.raises(ValueError):
        parse_config(data)


def test_load_config_invalid_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.yaml"
    path.write_text("model: [unclosed\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid YAML"):
        load_config(path)


def test_review_file_config_requires_qi_geo_and_serializes() -> None:
    config = parse_config(
        {
            "model": "m",
            "optimizers": ["identity", "qi_geo"],
            "review_file": "experiments/run/qi_geo_review.yaml",
        }
    )
    assert config.review_file == "experiments/run/qi_geo_review.yaml"
    assert config.to_dict()["review_file"] == "experiments/run/qi_geo_review.yaml"
    json.dumps(config.to_dict())


def test_review_file_requires_qi_geo_optimizer() -> None:
    with pytest.raises(ConfigError, match="review_file requires 'qi_geo' in optimizers"):
        parse_config({"model": "m", "review_file": "experiments/run/review.yaml"})


def test_review_file_requires_qi_geo_diagnostics() -> None:
    with pytest.raises(ConfigError, match="review_file requires qi_geo.diagnostics: true"):
        parse_config(
            {
                "model": "m",
                "optimizers": ["identity", "qi_geo"],
                "qi_geo": {"diagnostics": False},
                "review_file": "experiments/run/review.yaml",
            }
        )


def test_load_config_non_mapping_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "list.yaml"
    path.write_text("- item\n", encoding="utf-8")

    with pytest.raises(ValueError, match="mapping"):
        load_config(path)


def test_select_queries_subset_order_and_unknown(tmp_path: Path) -> None:
    path = _write_queries(tmp_path, ["q1", "q2", "q3"])
    query_set = load_query_set(path)

    selected = select_queries(query_set, ("q3", "q1"))
    assert [spec.query for spec in selected] == ["q3", "q1"]
    assert [spec.query for spec in select_queries(query_set, None)] == ["q1", "q2", "q3"]
    with pytest.raises(ValueError, match="not found"):
        select_queries(query_set, ("nope",))


# --- pool construction -----------------------------------------------------


def test_select_external_citations_excludes_target_site_dedupes_and_limits() -> None:
    """対象ページ・対象サイトを除外し、正規化後に重複排除して上位 N 件を選ぶ。"""
    citations = [
        _citation(TARGET_URL),
        _citation(f"{TARGET_SITE}/guide/other"),
        _citation("https://Example.com/a?utm_source=x"),
        _citation("https://example.com/a#frag"),
        _citation("https://example.org/b"),
        _citation("https://example.net/c"),
        _citation("ftp://invalid.example/file"),
    ]

    selection = select_external_citations(
        citations,
        target_url=TARGET_URL,
        target_site_host=TARGET_SITE_HOST,
        max_competitors=2,
    )

    assert selection.urls == ("https://example.com/a", "https://example.org/b")
    assert selection.citation_count == 7
    assert selection.external_url_count == 3
    assert [exclusion.reason for exclusion in selection.exclusions] == [
        REASON_TARGET_URL,
        REASON_TARGET_SITE,
        REASON_DUPLICATE,
        REASON_MAX_COMPETITORS,
        REASON_INVALID_URL,
    ]
    assert selection.exclusions[3].url == "https://example.net/c"


def test_build_query_pool_target_at_index_zero_and_truncation() -> None:
    """対象記事が index 0、競合が続き、本文が max_chars で切り詰められる。"""
    limits = PoolLimits(max_competitors=2, max_chars=50)
    target_body = "T" * 120
    target_source = build_target_source(
        _article(TARGET_URL, target_body, title="CBX"), limits=limits
    )
    fetcher = _FakeFetcher(
        {
            COMP_A: _article(COMP_A, "A" * 60, title="A"),
            COMP_B: _article(COMP_B, "B" * 30, title="B"),
        }
    )

    pool = build_query_pool(
        query="q1",
        query_source="gsc",
        citations=[_citation(COMP_A), _citation(COMP_B)],
        target_source=target_source,
        target_url=TARGET_URL,
        target_site_host=TARGET_SITE_HOST,
        limits=limits,
        fetcher=fetcher,
    )

    assert pool.skip_reason is None
    assert pool.item is not None
    assert pool.item.item_id == "live-cbx:q1"
    assert pool.item.dataset_revision == DATASET_REVISION
    assert pool.item.target_index == 0
    assert pool.item.query == "q1"
    assert pool.item.tags == ("live", "gsc")
    assert [source.url for source in pool.item.sources] == [TARGET_URL, COMP_A, COMP_B]
    assert [len(source.cleaned_text) for source in pool.item.sources] == [50, 50, 30]
    assert [len(source.raw_text) for source in pool.item.sources] == [120, 60, 30]
    assert [
        pool.target.truncated,
        pool.competitors[0].truncated,
        pool.competitors[1].truncated,
    ] == [
        True,
        True,
        False,
    ]
    assert pool.target.original_chars == 120
    assert pool.target.stored_chars == 50
    assert pool.competitors[0].index == 1
    assert pool.competitors[1].index == 2
    assert pool.target.metadata()["sha256"] == hashlib.sha256(b"T" * 50).hexdigest()


def test_build_query_pool_records_fetch_and_extraction_failures() -> None:
    """取得失敗・本文抽出失敗を URL と理由付きで除外し、残りを詰める。"""
    limits = PoolLimits(max_competitors=4, max_chars=100)
    target_source = build_target_source(_article(TARGET_URL, "target"), limits=limits)
    fetcher = _FakeFetcher(
        {
            COMP_A: ArticleFetchError("GET a failed with HTTP 404"),
            COMP_B: ArticleExtractionError("extracted body text is too short"),
            COMP_C: _article(COMP_C, "competitor c", title="C"),
        }
    )

    pool = build_query_pool(
        query="q1",
        query_source="article",
        citations=[_citation(COMP_A), _citation(COMP_B), _citation(COMP_C)],
        target_source=target_source,
        target_url=TARGET_URL,
        target_site_host=TARGET_SITE_HOST,
        limits=limits,
        fetcher=fetcher,
    )

    assert pool.item is not None
    assert pool.item.target_index == 0
    assert [source.url for source in pool.item.sources] == [TARGET_URL, COMP_C]
    assert [source.index for source in pool.competitors] == [1]
    assert pool.external_url_count == 3
    reasons = {exclusion.url: exclusion.reason for exclusion in pool.exclusions}
    assert reasons[COMP_A].startswith(REASON_FETCH_FAILED)
    assert reasons[COMP_B].startswith(REASON_EXTRACTION_FAILED)
    assert "404" in reasons[COMP_A]


def test_build_query_pool_skips_queries_without_competitors() -> None:
    """競合 0 件のクエリは item=None でスキップ理由を記録する。"""
    limits = PoolLimits(max_competitors=4, max_chars=100)
    target_source = build_target_source(_article(TARGET_URL, "target"), limits=limits)

    no_external = build_query_pool(
        query="q1",
        query_source="gsc",
        citations=[_citation(TARGET_URL), _citation(f"{TARGET_SITE}/other")],
        target_source=target_source,
        target_url=TARGET_URL,
        target_site_host=TARGET_SITE_HOST,
        limits=limits,
        fetcher=_FakeFetcher({}),
    )
    assert no_external.item is None
    assert no_external.competitors == ()
    assert no_external.skip_reason == SKIP_NO_EXTERNAL_CITATIONS

    all_failed = build_query_pool(
        query="q2",
        query_source="gsc",
        citations=[_citation(COMP_A)],
        target_source=target_source,
        target_url=TARGET_URL,
        target_site_host=TARGET_SITE_HOST,
        limits=limits,
        fetcher=_FakeFetcher({COMP_A: ArticleFetchError("timeout")}),
    )
    assert all_failed.item is None
    assert all_failed.external_url_count == 1
    assert all_failed.skip_reason == SKIP_NO_COMPETITORS_AFTER_FETCH


def test_optimization_document_is_query_free() -> None:
    """最適化用 Document はクエリを持たず、source_id も固定。"""
    target_source = build_target_source(
        _article(TARGET_URL, "target body"), limits=PoolLimits(max_chars=100)
    )

    document = optimization_document(target_source)

    assert document.text == "target body"
    assert document.source_id == f"{TARGET_ITEM_ID}:source:0"


# --- runner ----------------------------------------------------------------


def test_run_pool_benchmark_end_to_end_metrics_report_and_manifest(tmp_path: Path) -> None:
    """プール構築、最適化 1 回、回答生成、指標・派生指標・レポートを検証する。"""
    queries_path = _write_queries(tmp_path, ["q1", "q2", "q3"])
    pricing_path = _write_pricing(tmp_path)
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        pricing_path=pricing_path,
        overrides={"pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0}},
    )
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM(_improvement_handler)
    fetcher = _FakeFetcher(_pages())

    outcome = run_pool_benchmark(
        config_path,
        web_search_client=search_client,
        llm=llm,
        fetcher=fetcher,
    )

    assert search_client.calls == [("q1", MODEL), ("q2", MODEL), ("q3", MODEL)]
    assert fetcher.calls.count(TARGET_URL) == 1
    assert fetcher.calls.count(COMP_A) == 2
    assert fetcher.calls.count(COMP_B) == 2
    # q1 has 4 external URLs but max_competitors=2, so COMP_C is not fetched.
    assert COMP_C not in fetcher.calls

    optimizer_calls = [call for call in llm.calls if "### Source" not in call["prompt"]]
    answer_calls = [call for call in llm.calls if "### Source" in call["prompt"]]
    assert len(optimizer_calls) == 1
    assert len(answer_calls) == 4  # 2 evaluated queries x 2 optimizers
    for call in optimizer_calls:
        for query in ("q1", "q2", "q3"):
            assert query not in call["prompt"]
    assert answer_calls[0]["n"] == 2
    # The answer prompt receives the whole pool with the target first.
    baseline_prompt = answer_calls[0]["prompt"]
    assert "### Source 1:\nTarget article body." in baseline_prompt
    assert "### Source 2:\nCompetitor A body." in baseline_prompt
    assert "### Source 3:\nCompetitor B body." in baseline_prompt
    improved_prompt = answer_calls[1]["prompt"]
    assert "### Source 1:\nOPTIMIZED_TARGET" in improved_prompt
    assert "### Source 2:\nCompetitor A body." in improved_prompt

    records = _read_records(outcome.results_path)
    assert [record["type"] for record in records].count("pool") == 3
    assert [record["type"] for record in records].count("optimized_document") == 2
    assert [record["type"] for record in records].count("result") == 4
    assert [record["type"] for record in records].count("derived_metrics") == 6

    pool_records = {record["query"]: record for record in records if record["type"] == "pool"}
    assert pool_records["q1"]["competitor_count"] == 2
    assert pool_records["q1"]["n_sources"] == 3
    assert pool_records["q1"]["sources"][0]["url"] == TARGET_URL
    assert pool_records["q1"]["sources"][0]["index"] == 0
    assert pool_records["q2"]["competitor_count"] == 2
    assert pool_records["q3"]["skipped"] is True
    assert pool_records["q3"]["skip_reason"] == SKIP_NO_EXTERNAL_CITATIONS
    assert pool_records["q1"]["web_search_calls"] == 1
    assert pool_records["q1"]["web_search_calls_source"] == "search_queries_proxy"
    assert pool_records["q1"]["web_search_cost_usd"] == pytest.approx(0.01)
    assert pool_records["q1"]["cost_usd"] == pytest.approx(0.01002)
    exclusion_reasons = {exclusion["reason"] for exclusion in pool_records["q1"]["exclusions"]}
    assert {REASON_TARGET_URL, REASON_TARGET_SITE, REASON_DUPLICATE, REASON_MAX_COMPETITORS} <= (
        exclusion_reasons
    )

    optimized_records = [record for record in records if record["type"] == "optimized_document"]
    assert [record["optimizer"] for record in optimized_records] == ["identity", "generic_llm"]
    assert [record["source_id"] for record in optimized_records] == [
        f"{TARGET_ITEM_ID}:source:0",
        f"{TARGET_ITEM_ID}:source:0",
    ]
    identity_doc, generic_doc = optimized_records
    assert identity_doc["changed"] is False
    assert identity_doc["usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    assert identity_doc["cost_usd"] == pytest.approx(0.0)
    assert generic_doc["changed"] is True
    assert generic_doc["optimized_chars"] == len("OPTIMIZED_TARGET")
    assert generic_doc["optimized_sha256"] == hashlib.sha256(b"OPTIMIZED_TARGET").hexdigest()
    assert generic_doc["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "total_tokens": 30,
    }

    result_records = [record for record in records if record["type"] == "result"]
    assert all(record["target_index"] == 0 for record in result_records)
    assert all(record["n_sources"] == 3 for record in result_records)
    results_by_key = {(record["query"], record["optimizer"]): record for record in result_records}
    for query in ("q1", "q2"):
        baseline = results_by_key[(query, "identity")]["metrics"]
        assert baseline["citation_rate"]["rate"] == pytest.approx(0.0)
        assert baseline["citation_rate"]["cited"] == 0
        assert baseline["citation_rate"]["total"] == 2
        assert baseline["pawc"] == pytest.approx(0.0)
        assert baseline["word_count_impression"] == pytest.approx(0.0)
        improved = results_by_key[(query, "generic_llm")]["metrics"]
        assert improved["citation_rate"]["rate"] == pytest.approx(1.0)
        assert improved["citation_rate"]["cited"] == 2
        assert improved["citation_rate"]["total"] == 2
        assert improved["pawc"] == pytest.approx(1.0)
        assert improved["word_count_impression"] == pytest.approx(1.0)
    answers = results_by_key[("q1", "identity")]["answers"]
    assert len(answers) == 2
    assert answers[0]["answer_index"] == 0
    assert answers[0]["sentences"][0]["citations"] == [2]
    assert "text" not in answers[0]

    derived = {
        (record["optimizer"], record["metric"]): record
        for record in records
        if record["type"] == "derived_metrics"
    }
    assert derived[("identity", "pawc")]["values"] == {
        "mean_gain": 0.0,
        "win_tie_rate": 1.0,
        "worst_case_performance": 0.0,
        "downside_risk": 0.0,
    }
    generic_pawc = derived[("generic_llm", "pawc")]
    assert generic_pawc["query_count"] == 2
    assert generic_pawc["values"]["mean_gain"] == pytest.approx(1.0)
    assert generic_pawc["values"]["win_tie_rate"] == pytest.approx(1.0)
    assert generic_pawc["values"]["worst_case_performance"] == pytest.approx(1.0)
    assert generic_pawc["values"]["downside_risk"] == pytest.approx(0.0)
    generic_rate = derived[("generic_llm", "citation_rate")]
    assert generic_rate["values"]["mean_gain"] == pytest.approx(1.0)
    assert generic_rate["values"]["worst_case_performance"] == pytest.approx(1.0)

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["run_id"] == outcome.run_id == outcome.run_dir.name
    assert manifest["model"] == MODEL
    assert manifest["temperature"] == pytest.approx(0.0)
    assert manifest["n"] == 2
    assert manifest["query_count"] == 3
    assert manifest["evaluated_query_count"] == 2
    assert manifest["evaluated_queries"] == ["q1", "q2"]
    assert manifest["skipped_queries"] == [{"query": "q3", "reason": SKIP_NO_EXTERNAL_CITATIONS}]
    assert manifest["target_url"] == TARGET_URL
    assert manifest["target_site"] == TARGET_SITE
    assert manifest["target_article"]["url"] == TARGET_URL
    assert manifest["dataset_revision"] == DATASET_REVISION
    assert manifest["optimizers"] == ["identity", "generic_llm"]
    assert [doc["optimizer"] for doc in manifest["optimized_documents"]] == [
        "identity",
        "generic_llm",
    ]
    assert (
        manifest["optimized_documents"][1]["optimized_sha256"]
        == hashlib.sha256(b"OPTIMIZED_TARGET").hexdigest()
    )
    assert manifest["config"] == load_config(config_path).to_dict()
    assert manifest["usage_total"] == {
        "prompt_tokens": 130,
        "completion_tokens": 65,
        "total_tokens": 195,
    }
    assert manifest["web_search_calls"] == 3
    assert manifest["web_search_calls_source"] == "search_queries_proxy"
    assert manifest["web_search_cost_usd"] == pytest.approx(0.03)
    assert manifest["cost_usd"] == pytest.approx(0.03026)
    assert manifest["budget"]["enforced"] is True
    assert manifest["budget"]["budget_usd"] == pytest.approx(10.0)
    assert manifest["budget"]["projected_total_usd"] > 0.0
    assert manifest["wall_time_sec"] > 0.0
    assert manifest["uv_lock_sha256"] == sha256_file(REPO_ROOT / "uv.lock")
    assert manifest["git_sha"] is None or len(manifest["git_sha"]) == 40
    assert isinstance(manifest["dirty"], bool)
    assert manifest["cost_note"] == COST_NOTE
    assert "error" not in manifest
    assert list(outcome.run_dir.glob("*.tmp")) == []

    optimized_dir = outcome.run_dir / "optimized_documents"
    assert (optimized_dir / "identity.txt").read_text(encoding="utf-8") == (
        "Target article body. " * 20
    )
    assert (optimized_dir / "generic_llm.txt").read_text(encoding="utf-8") == "OPTIMIZED_TARGET"

    report = outcome.report_path.read_text(encoding="utf-8")
    assert outcome.run_id in report
    assert TARGET_URL in report
    assert "`identity`" in report
    assert "`generic_llm`" in report
    assert "スキップ: no_external_citations" in report
    assert "| 1 | `q1` | gsc | 6 | 3 | 2 | 0 | 4 | 評価 |" in report
    assert "`generic_llm` | pawc | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 2 |" in report
    assert "`identity` | pawc | 0.0000 | 1.0000 | 0.0000 | 0.0000 | 2 |" in report
    assert "| 1 | `q1` | `generic_llm` | 2 | 2/2 (100.0%) | 1.0000 | 1.0000 |" in report
    assert "`q3` | `no_external_citations`" in report
    assert "## スキップしたクエリ" in report
    assert "## 最適化文書" in report
    assert "live-cbx:target:source:0" in report
    assert COST_NOTE in report
    assert BUDGET_METHOD in report
    assert report == build_report(manifest, records)


def test_optimizer_runs_once_and_never_sees_queries(tmp_path: Path) -> None:
    """LLM optimizer は 1 回ずつだけ呼ばれ、評価クエリを受け取らない。"""
    queries_path = _write_queries(tmp_path, ["q1", "q2"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={
            "optimizers": [
                "identity",
                "generic_llm",
                "original_geo_statistics_addition",
            ],
            "pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        },
    )
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM(_improvement_handler)
    fetcher = _FakeFetcher(_pages())

    outcome = run_pool_benchmark(
        config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
    )

    optimizer_calls = [call for call in llm.calls if "### Source" not in call["prompt"]]
    answer_calls = [call for call in llm.calls if "### Source" in call["prompt"]]
    assert len(optimizer_calls) == 2  # one per non-identity optimizer, not per query
    assert len(answer_calls) == 2 * 3  # 2 queries x 3 optimizers
    for call in optimizer_calls:
        assert "q1" not in call["prompt"]
        assert "q2" not in call["prompt"]
    records = _read_records(outcome.results_path)
    optimized = [record for record in records if record["type"] == "optimized_document"]
    assert len(optimized) == 3
    assert all(record["source_id"] == f"{TARGET_ITEM_ID}:source:0" for record in optimized)
    result_records = [record for record in records if record["type"] == "result"]
    assert len(result_records) == 6
    assert all(record["target_index"] == 0 for record in result_records)
    assert all(record["n_sources"] == 3 for record in result_records)


def test_pool_runner_passes_qi_geo_config_and_experiments_run_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """qi_geo 設定が QiGeoConfig として渡り、診断先が experiments/<run_id>/ になる。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "qi_geo": {
                "chunk_chars": 64,
                "chunk_overlap_chars": 8,
                "max_gaps": 2,
            },
        },
    )
    created: dict[str, Any] = {}
    original = pool_runner_module.create_optimizers

    def spy(names: Any, *, llm: Any, qi_geo: Any, diagnostics_dir: Any = None) -> Any:
        optimizers = original(names, llm=llm, qi_geo=qi_geo, diagnostics_dir=diagnostics_dir)
        created["names"] = tuple(names)
        created["qi_geo"] = qi_geo
        created["diagnostics_dir"] = diagnostics_dir
        created["optimizers"] = optimizers
        return optimizers

    monkeypatch.setattr(pool_runner_module, "create_optimizers", spy)

    outcome = run_pool_benchmark(
        config_path,
        web_search_client=_FakeWebSearchClient(_pool_outcomes()),
        llm=_FakeLLM(_qi_geo_non_json_handler),
        fetcher=_FakeFetcher(_pages()),
    )

    assert created["diagnostics_dir"] == outcome.run_dir
    assert outcome.run_dir == tmp_path / "experiments" / outcome.run_id
    assert created["qi_geo"].diagnostics is True
    assert isinstance(created["qi_geo"].config, QiGeoConfig)
    qi_geo_optimizer = created["optimizers"]["qi_geo"]
    assert isinstance(qi_geo_optimizer, QiGeoOptimizer)
    assert qi_geo_optimizer.config == created["qi_geo"].config
    assert qi_geo_optimizer.config.chunk_chars == 64
    assert qi_geo_optimizer.config.chunk_overlap_chars == 8
    assert qi_geo_optimizer.config.max_gaps == 2
    assert qi_geo_optimizer.diagnostics_dir == outcome.run_dir
    diagnostics_file = (
        outcome.run_dir / "qi_geo" / f"{TARGET_ITEM_ID.replace(':', '_')}_source_0.json"
    )
    assert diagnostics_file.is_file()
    data = json.loads(diagnostics_file.read_text(encoding="utf-8"))
    assert data["config"]["max_gaps"] == 2


def test_pool_runner_qi_geo_diagnostics_false_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """qi_geo.diagnostics: false では diagnostics_dir が None で診断を書かない。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "qi_geo": {"diagnostics": False},
        },
    )
    created: dict[str, Any] = {}
    original = pool_runner_module.create_optimizers

    def spy(names: Any, *, llm: Any, qi_geo: Any, diagnostics_dir: Any = None) -> Any:
        optimizers = original(names, llm=llm, qi_geo=qi_geo, diagnostics_dir=diagnostics_dir)
        created["optimizers"] = optimizers
        return optimizers

    monkeypatch.setattr(pool_runner_module, "create_optimizers", spy)

    outcome = run_pool_benchmark(
        config_path,
        web_search_client=_FakeWebSearchClient(_pool_outcomes()),
        llm=_FakeLLM(_qi_geo_non_json_handler),
        fetcher=_FakeFetcher(_pages()),
    )

    qi_geo_optimizer = created["optimizers"]["qi_geo"]
    assert isinstance(qi_geo_optimizer, QiGeoOptimizer)
    assert qi_geo_optimizer.diagnostics_dir is None
    assert not (outcome.run_dir / "qi_geo").exists()


def test_pool_runner_applies_approved_review_and_records_manifest(tmp_path: Path) -> None:
    """review_file の approve のみを適用し、件数・SHA-256・理由を記録する。"""
    pages = _pages()
    pages[TARGET_URL] = _article(TARGET_URL, REVIEW_BODY, title="CBX")
    blocks = extract_blocks(REVIEW_BODY).blocks
    assert len(blocks) == 4
    addition = "Reviewed addition notes clean storage."
    blocked_addition = "Reviewed addition adds 7 units."
    review_path = _write_review_file(
        tmp_path,
        [
            _review_item("r001", blocks[0], addition),
            _review_item("r002", blocks[1], "Rejected addition.", decision="reject"),
            _review_item("r003", blocks[2], "Pending addition.", decision="pending"),
            _review_item("r004", blocks[3], blocked_addition),
        ],
    )
    config_path = _write_config(
        tmp_path,
        queries_path=_write_queries(tmp_path, ["q1"]),
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "review_file": str(review_path),
            "pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        },
    )

    outcome = run_pool_benchmark(
        config_path,
        web_search_client=_FakeWebSearchClient(_pool_outcomes()),
        llm=_FakeLLM(_qi_geo_non_json_handler),
        fetcher=_FakeFetcher(pages),
    )

    expected = (
        append_addition(blocks[0].text, addition) + blocks[1].text + blocks[2].text + blocks[3].text
    )
    saved = (outcome.run_dir / "optimized_documents" / "qi_geo.txt").read_text(encoding="utf-8")
    assert saved == expected
    assert addition in saved
    assert "Rejected addition." not in saved
    assert "Pending addition." not in saved
    assert blocked_addition not in saved
    identity_saved = (outcome.run_dir / "optimized_documents" / "identity.txt").read_text(
        encoding="utf-8"
    )
    assert identity_saved == REVIEW_BODY

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    review = manifest["review"]
    assert review["applied"] is True
    assert review["review_file"] == str(review_path)
    assert review["review_file_sha256"] == sha256_file(review_path)
    assert review["counts"]["approved_applied"] == 1
    assert review["counts"]["guardrail_blocked"] == 1
    assert review["decision_counts"] == {
        "approve": 2,
        "approve_applied": 1,
        "approve_guardrail_blocked": 1,
        "reject": 1,
        "pending": 1,
        "invalid_decision": 0,
    }
    assert review["not_applied_reason_counts"] == {
        "number_added": 1,
        "pending": 1,
        "reviewer_reject": 1,
    }
    assert [entry["item_id"] for entry in review["approved_applied"]] == ["r001"]

    records = _read_records(outcome.results_path)
    optimized = next(
        record
        for record in records
        if record["type"] == "optimized_document" and record["optimizer"] == "qi_geo"
    )
    assert optimized["optimized_chars"] == len(expected)
    assert optimized["optimized_sha256"] == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert optimized["optimizer_output_chars"] == len(REVIEW_BODY)
    assert optimized["review"]["counts"]["approved_applied"] == 1
    identity_record = next(
        record
        for record in records
        if record["type"] == "optimized_document" and record["optimizer"] == "identity"
    )
    assert "review" not in identity_record

    diagnostics_path = outcome.run_dir / "qi_geo" / "live-cbx_target_source_0.json"
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    assert diagnostics["review_applied"]["counts"]["approved_applied"] == 1
    assert "extraction" in diagnostics

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "承認済み編集 (review_file)" in report
    assert "適用 1 件" in report


def test_pool_runner_without_review_file_keeps_review_none(tmp_path: Path) -> None:
    """review_file 未指定時は manifest の review が null で、記録は従来どおり。"""
    config_path = _write_config(
        tmp_path,
        queries_path=_write_queries(tmp_path, ["q1"]),
        overrides={
            "optimizers": ["identity"],
            "pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        },
    )
    outcome = run_pool_benchmark(
        config_path,
        web_search_client=_FakeWebSearchClient(_pool_outcomes()),
        llm=_FakeLLM(_qi_geo_non_json_handler),
        fetcher=_FakeFetcher(_pages()),
    )
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["review"] is None
    records = _read_records(outcome.results_path)
    optimized = [record for record in records if record["type"] == "optimized_document"]
    assert all("review" not in record for record in optimized)
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "承認済み編集 (review_file)" not in report


def test_pool_runner_review_source_id_mismatch_is_error(tmp_path: Path) -> None:
    """review_file の source_id が対象文書と違うと実行エラー。"""
    pages = _pages()
    blocks = extract_blocks(pages[TARGET_URL].body_text).blocks
    review_path = _write_review_file(
        tmp_path,
        [_review_item("r001", blocks[0], "Approved addition.", source_id="other:source:0")],
    )
    config_path = _write_config(
        tmp_path,
        queries_path=_write_queries(tmp_path, ["q1"]),
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "review_file": str(review_path),
            "pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        },
    )
    with pytest.raises(ReviewError, match="does not match the target document source_id"):
        run_pool_benchmark(
            config_path,
            web_search_client=_FakeWebSearchClient(_pool_outcomes()),
            llm=_FakeLLM(_qi_geo_non_json_handler),
            fetcher=_FakeFetcher(pages),
        )


def test_pool_runner_review_anchor_mismatch_is_error(tmp_path: Path) -> None:
    """review_file の anchor_id が診断ブロックに無いと実行エラー。"""
    pages = _pages()
    blocks = extract_blocks(pages[TARGET_URL].body_text).blocks
    review_path = _write_review_file(
        tmp_path,
        [_review_item("r001", blocks[0], "Approved addition.", anchor_id="b9999")],
    )
    config_path = _write_config(
        tmp_path,
        queries_path=_write_queries(tmp_path, ["q1"]),
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "review_file": str(review_path),
            "pool": {"max_competitors": 2, "max_chars": 6000, "fetch_timeout_sec": 30.0},
        },
    )
    with pytest.raises(ReviewError, match="is not in the diagnostics blocks"):
        run_pool_benchmark(
            config_path,
            web_search_client=_FakeWebSearchClient(_pool_outcomes()),
            llm=_FakeLLM(_qi_geo_non_json_handler),
            fetcher=_FakeFetcher(pages),
        )


def test_mid_run_failure_records_error_manifest_and_keeps_partial_results(
    tmp_path: Path,
) -> None:
    """途中失敗時は manifest に error を残し、部分的な results を保持する。"""
    queries_path = _write_queries(tmp_path, ["q1", "q2"])
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        experiments_dir=experiments_dir,
        overrides={"optimizers": ["identity"], "n": 1},
    )
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM(fail_on_call=1)
    fetcher = _FakeFetcher(_pages())

    with pytest.raises(LLMRequestError, match="boom"):
        run_pool_benchmark(config_path, web_search_client=search_client, llm=llm, fetcher=fetcher)

    run_dirs = list(experiments_dir.iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["error"] == "LLMRequestError: boom"
    assert manifest["usage_total"] == {
        "prompt_tokens": 40,
        "completion_tokens": 20,
        "total_tokens": 60,
    }
    assert manifest["web_search_calls"] == 2
    assert manifest["web_search_cost_usd"] == pytest.approx(0.02)
    assert manifest["cost_usd"] == pytest.approx(0.02008)
    assert manifest["evaluated_query_count"] == 2
    assert manifest["wall_time_sec"] > 0.0
    records = _read_records(run_dir / "results.jsonl")
    types = [record["type"] for record in records]
    assert types.count("pool") == 2
    assert types.count("optimized_document") == 1
    assert types.count("result") == 1
    assert not (run_dir / "report.md").exists()


def test_missing_web_search_rate_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """web_search 単価未登録は pool/manifest の cost_usd=null と警告になる。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    pricing_path = _write_pricing(tmp_path, web_search_per_1000_calls_usd=None)
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        pricing_path=pricing_path,
        overrides={"optimizers": ["identity"], "n": 1},
    )
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM()
    fetcher = _FakeFetcher(_pages())

    with pytest.warns(UserWarning, match="no web_search per-call price"):
        outcome = run_pool_benchmark(
            config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
        )

    records = _read_records(outcome.results_path)
    pool_records = [record for record in records if record["type"] == "pool"]
    assert len(pool_records) == 1
    assert pool_records[0]["web_search_calls"] == 1
    assert pool_records[0]["web_search_cost_usd"] is None
    assert pool_records[0]["cost_usd"] is None
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["web_search_calls"] == 1
    assert manifest["web_search_cost_usd"] is None
    assert manifest["cost_usd"] is None


def test_unknown_web_search_calls_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """web_search 回数不明（search_queries も無い）は null + 警告になる。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={"optimizers": ["identity"], "n": 1},
    )
    search_client = _FakeWebSearchClient(
        _pool_outcomes(),
        web_search_calls=None,
        web_search_calls_source=None,
        search_queries=(),
    )
    llm = _FakeLLM()
    fetcher = _FakeFetcher(_pages())

    with pytest.warns(UserWarning, match="web_search_calls is unknown"):
        outcome = run_pool_benchmark(
            config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
        )

    records = _read_records(outcome.results_path)
    pool_records = [record for record in records if record["type"] == "pool"]
    assert pool_records[0]["web_search_calls"] is None
    assert pool_records[0]["web_search_calls_source"] is None
    assert pool_records[0]["web_search_cost_usd"] is None
    assert pool_records[0]["cost_usd"] is None
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["web_search_calls"] is None
    assert manifest["web_search_calls_source"] == "unknown"
    assert manifest["web_search_cost_usd"] is None
    assert manifest["cost_usd"] is None
    assert manifest["budget"]["enforced"] is False
    assert manifest["budget"]["skipped_reason"] == "no_pricing_for_reported_model"


def test_missing_web_search_calls_uses_search_queries_proxy(tmp_path: Path) -> None:
    """回数が無くても search_queries があれば代理値として記録する。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={"optimizers": ["identity"], "n": 1},
    )
    search_client = _FakeWebSearchClient(
        _pool_outcomes(),
        web_search_calls=None,
        web_search_calls_source=None,
        search_queries=("a", "b"),
    )
    llm = _FakeLLM()
    fetcher = _FakeFetcher(_pages())

    outcome = run_pool_benchmark(
        config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
    )

    records = _read_records(outcome.results_path)
    pool_record = next(record for record in records if record["type"] == "pool")
    assert pool_record["web_search_calls"] == 2
    assert pool_record["web_search_calls_source"] == "search_queries_proxy"
    assert pool_record["web_search_cost_usd"] == pytest.approx(0.02)
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["web_search_calls"] == 2
    assert manifest["web_search_cost_usd"] == pytest.approx(0.02)


def test_unregistered_model_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """pricing 未登録モデルは cost_usd=null と警告になる。"""
    pricing_path = _write_pricing(
        tmp_path, {"other-model": {"prompt_per_million": 1.0, "completion_per_million": 2.0}}
    )
    config_path = _write_config(tmp_path, pricing_path=pricing_path)
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM(_improvement_handler)
    fetcher = _FakeFetcher(_pages())

    with pytest.warns(UserWarning, match="no pricing entry"):
        outcome = run_pool_benchmark(
            config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
        )

    records = _read_records(outcome.results_path)
    result_records = [record for record in records if record["type"] == "result"]
    assert result_records
    assert all(record["cost_usd"] is None for record in result_records)
    pool_records = [record for record in records if record["type"] == "pool"]
    assert all(record["cost_usd"] is None for record in pool_records)
    identity_doc = next(
        record
        for record in records
        if record["type"] == "optimized_document" and record["optimizer"] == "identity"
    )
    assert identity_doc["cost_usd"] == pytest.approx(0.0)
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["cost_usd"] is None
    assert manifest["budget"]["enforced"] is False
    assert manifest["budget"]["skipped_reason"] == "no_pricing_for_model"
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "null（単価未登録）" in report


def test_budget_projection_stops_before_answer_generation(tmp_path: Path) -> None:
    """回答生成前の見積もりが予算を超える場合は LLM を呼ばず中止する。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={
            "optimizers": ["identity"],
            "n": 1,
            "max_tokens": 100,
            "budget_usd": 0.000001,
        },
    )
    search_client = _FakeWebSearchClient(
        {"q1": [_citation(COMP_A)]}, usage=Usage(0, 0, 0), web_search_calls=0
    )
    llm = _FakeLLM()
    fetcher = _FakeFetcher(_pages())

    with pytest.raises(RuntimeError, match="projected cost"):
        run_pool_benchmark(config_path, web_search_client=search_client, llm=llm, fetcher=fetcher)

    assert llm.calls == []
    run_dirs = list((tmp_path / "experiments").iterdir())
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["error"].startswith("BudgetExceededError: projected cost")
    assert manifest["budget"]["enforced"] is True
    assert manifest["budget"]["projected_total_usd"] > manifest["budget"]["budget_usd"]
    records = _read_records(run_dirs[0] / "results.jsonl")
    assert "result" not in [record["type"] for record in records]


def test_budget_observed_cost_stops_after_call(tmp_path: Path) -> None:
    """実測費用が予算を超えた時点で次の呼び出しに進まず中止する。"""
    queries_path = _write_queries(tmp_path, ["q1", "q2"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={"budget_usd": 0.000001},
    )
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM(_improvement_handler)
    fetcher = _FakeFetcher(_pages())

    with pytest.raises(RuntimeError, match="observed cost"):
        run_pool_benchmark(config_path, web_search_client=search_client, llm=llm, fetcher=fetcher)

    assert len(search_client.calls) == 1
    run_dirs = list((tmp_path / "experiments").iterdir())
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["error"].startswith("BudgetExceededError: observed cost")
    records = _read_records(run_dirs[0] / "results.jsonl")
    assert [record["type"] for record in records] == ["target_article", "pool"]


def test_all_queries_skipped_completes_with_report(tmp_path: Path) -> None:
    """全クエリがスキップされても manifest / report を生成する。"""
    queries_path = _write_queries(tmp_path, ["q3"])
    config_path = _write_config(tmp_path, queries_path=queries_path)
    search_client = _FakeWebSearchClient(_pool_outcomes())
    llm = _FakeLLM()
    fetcher = _FakeFetcher(_pages())

    outcome = run_pool_benchmark(
        config_path, web_search_client=search_client, llm=llm, fetcher=fetcher
    )

    assert llm.calls == []
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["evaluated_query_count"] == 0
    assert manifest["skipped_queries"] == [{"query": "q3", "reason": SKIP_NO_EXTERNAL_CITATIONS}]
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "(評価対象なし)" in report
    assert "(記録なし)" in report
    assert "`q3` | `no_external_citations`" in report


def test_cache_reuses_llm_responses_on_second_run(tmp_path: Path) -> None:
    """既存キャッシュ層により 2 回目の LLM 呼び出しがキャッシュヒットになる。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    cache_path = tmp_path / "llm_cache.jsonl"
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        cache_path=cache_path,
        overrides={"optimizers": ["identity", "generic_llm"], "n": 1},
    )
    search_client_one = _FakeWebSearchClient(_pool_outcomes())
    llm_one = _FakeLLM(_improvement_handler)
    fetcher = _FakeFetcher(_pages())
    outcome_one = run_pool_benchmark(
        config_path, web_search_client=search_client_one, llm=llm_one, fetcher=fetcher
    )
    assert len(llm_one.calls) == 3  # 1 optimizer call + 2 answer calls
    assert cache_path.is_file()

    search_client_two = _FakeWebSearchClient(_pool_outcomes())
    llm_two = _FakeLLM(_improvement_handler)
    outcome_two = run_pool_benchmark(
        config_path, web_search_client=search_client_two, llm=llm_two, fetcher=fetcher
    )

    assert llm_two.calls == []
    manifest_one = json.loads(outcome_one.manifest_path.read_text(encoding="utf-8"))
    manifest_two = json.loads(outcome_two.manifest_path.read_text(encoding="utf-8"))
    assert manifest_one["usage_total"] == {
        "prompt_tokens": 70,
        "completion_tokens": 35,
        "total_tokens": 105,
    }
    assert manifest_two["usage_total"] == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
    }
    assert manifest_one["web_search_calls"] == 1
    assert manifest_one["web_search_cost_usd"] == pytest.approx(0.01)
    assert manifest_one["cost_usd"] == pytest.approx(0.01014)
    assert manifest_two["web_search_calls"] == 1
    assert manifest_two["web_search_cost_usd"] == pytest.approx(0.01)
    assert manifest_two["cost_usd"] == pytest.approx(0.01002)


def test_build_report_handles_empty_records() -> None:
    """記録が空でも report が生成できる。"""
    manifest = {
        "run_id": "r1",
        "started_at": "2026-12-21T00:00:00+00:00",
        "finished_at": "2026-12-21T00:00:01+00:00",
        "target_url": TARGET_URL,
        "target_site": TARGET_SITE,
        "dataset_revision": DATASET_REVISION,
        "model": "m",
        "reported_models": [],
        "query_count": 0,
        "evaluated_query_count": 0,
        "optimizers": ["identity"],
        "n": 1,
        "temperature": 0.0,
        "max_tokens": 10,
        "pool_limits": PoolLimits().to_dict(),
        "target_article": {},
        "usage_total": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "cost_usd": 0.0,
        "budget": {"budget_usd": 1.0, "enforced": False, "skipped_reason": "not_reached"},
        "wall_time_sec": 0.1,
    }

    report = build_report(manifest, [])

    assert "(記録なし)" in report
    assert "(評価対象なし)" in report
    assert "(なし)" in report
    assert "(除外なし)" in report


# --- CLI -------------------------------------------------------------------


def test_cli_config_option_runs_with_injected_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI --config が設定を読み、クライアントを生成して実行する。"""
    queries_path = _write_queries(tmp_path, ["q1"])
    config_path = _write_config(
        tmp_path,
        queries_path=queries_path,
        overrides={"optimizers": ["identity"], "n": 1, "cache": {"enabled": False}},
    )
    fake_search = _FakeWebSearchClient(_pool_outcomes())
    fake_llm = _FakeLLM()
    captured: dict[str, Any] = {}

    def fake_web_search_client(**kwargs: Any) -> Any:
        captured["web_search"] = kwargs
        return fake_search

    def fake_llm_client(**kwargs: Any) -> Any:
        captured["llm"] = kwargs
        return fake_llm

    pages = _pages()

    def fake_fetch_article(url: str, *, timeout: float = 30.0) -> Article:
        captured.setdefault("fetch", []).append((url, timeout))
        page = pages.get(url)
        if page is None or isinstance(page, BaseException):
            raise ArticleFetchError(f"GET {url} failed")
        return page

    monkeypatch.setattr(pool_runner_module, "OpenAIWebSearchClient", fake_web_search_client)
    monkeypatch.setattr(pool_runner_module, "OpenAICompatibleClient", fake_llm_client)
    monkeypatch.setattr(pool_runner_module, "fetch_article", fake_fetch_article)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    returncode = main(["--config", str(config_path)])

    output = capsys.readouterr().out
    assert returncode == 0
    match = re.search(r"run_id=(\S+)", output)
    assert match is not None, output
    run_dir = tmp_path / "experiments" / match.group(1)
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "results.jsonl").is_file()
    assert (run_dir / "report.md").is_file()
    assert captured["web_search"] == {"timeout": 180.0, "max_attempts": 3}
    assert captured["llm"] == {
        "base_url": None,
        "timeout": 180.0,
        "max_attempts": 3,
        "max_tokens_param": "auto",
    }
    assert fake_search.calls == [("q1", MODEL)]
    assert len(fake_llm.calls) == 1
    assert captured["fetch"][0] == (TARGET_URL, 30.0)


def test_cli_dry_run_does_not_call_api_or_create_experiments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run は設定とクエリを検証し、API を呼ばず成果物も作らない。"""
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(
        tmp_path,
        experiments_dir=experiments_dir,
        overrides={"queries": ["q1"], "optimizers": ["identity", "generic_llm"]},
    )

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("dry-run must not create clients or fetch pages")

    monkeypatch.setattr(pool_runner_module, "OpenAIWebSearchClient", fail)
    monkeypatch.setattr(pool_runner_module, "OpenAICompatibleClient", fail)
    monkeypatch.setattr(pool_runner_module, "fetch_article", fail)

    returncode = main(["--config", str(config_path), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert f"model={MODEL}" in output
    assert "queries=1" in output
    assert "optimizers=identity,generic_llm" in output
    assert "n=2" in output
    assert "max_competitors=4" in output
    assert "max_chars=6000" in output
    assert "budget_usd=10" in output
    assert "qi_geo_max_gaps=5" in output
    assert "qi_geo_diagnostics=true" in output
    assert "review_file=(none)" in output
    assert "budget_usd=10" in output
    assert f"target_url={TARGET_URL}" in output
    assert not experiments_dir.exists()


def test_cli_dry_run_reports_committed_qi_geo_config(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """committed の H2 設定が --dry-run で検証・表示される（API を呼ばない）。"""
    returncode = main(["--config", str(QI_GEO_CONFIG_PATH), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert "queries=5" in output
    assert "optimizers=identity,generic_llm,qi_geo" in output
    assert "n=3" in output
    assert "max_competitors=4" in output
    assert "max_chars=6000" in output
    assert "qi_geo_max_gaps=5" in output
    assert "qi_geo_diagnostics=true" in output
    assert "review_file=(none)" in output
    assert "budget_usd=1" in output
    assert f"target_url={TARGET_URL}" in output
    assert f"target_site={TARGET_SITE}" in output


def test_cli_dry_run_reports_committed_full_pool_config(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """committed の H2 本実験設定が --dry-run で検証・表示される（API を呼ばない）。"""
    returncode = main(["--config", str(FULL_POOL_CONFIG_PATH), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert "queries=17" in output
    assert "optimizers=identity,original_geo_authoritative," in output
    assert "generic_llm,qi_geo" in output
    assert "n=3" in output
    assert "max_competitors=4" in output
    assert "max_chars=6000" in output
    assert "qi_geo_max_gaps=5" in output
    assert "qi_geo_diagnostics=true" in output
    assert "review_file=(none)" in output
    assert "budget_usd=5" in output
    assert f"target_url={TARGET_URL}" in output
    assert f"target_site={TARGET_SITE}" in output


def test_cli_dry_run_reports_review_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run は review_file の指定を表示する（API は呼ばない）。"""
    review_path = tmp_path / "qi_geo_review.yaml"
    config_path = _write_config(
        tmp_path,
        overrides={
            "optimizers": ["identity", "qi_geo"],
            "review_file": str(review_path),
        },
    )
    returncode = main(["--config", str(config_path), "--dry-run"])
    output = capsys.readouterr().out
    assert returncode == 0
    assert f"review_file={review_path}" in output


def test_cli_dry_run_rejects_unknown_query(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run でもクエリセットに無いクエリはエラーになる。"""
    config_path = _write_config(tmp_path, overrides={"queries": ["not-in-set"]})

    returncode = main(["--config", str(config_path), "--dry-run"])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "queries not found" in captured.err


def test_cli_missing_config_reports_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """存在しない設定ファイルはエラーメッセージと終了コード 1。"""
    returncode = main(["--config", str(tmp_path / "missing.yaml")])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "pool runner error" in captured.err


def test_cli_missing_api_key_records_error_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """API キー未設定の実クライアント生成失敗も manifest に error を残す。"""
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(tmp_path, experiments_dir=experiments_dir)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    returncode = main(["--config", str(config_path)])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "OPENAI_API_KEY" in captured.err
    run_dirs = list(experiments_dir.iterdir())
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert "MissingApiKeyError" in manifest["error"]
    assert manifest["usage_total"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    assert manifest["cost_usd"] == 0.0
