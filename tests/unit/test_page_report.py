"""Tests for the generic page report CLI (``benchmarks/live/page_report.py``).

Every test runs offline: sockets are blocked, the page fetcher, web_search
client and LLM client are local fakes, and all page/query content is
synthetic.
"""

from __future__ import annotations

import hashlib
import json
import socket
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live import page_report as page_report_module
from benchmarks.live._common import BudgetExceededError, ConfigError
from benchmarks.live.article import Article, ArticleFetchError
from benchmarks.live.page_report import (
    SOURCE_HEADING,
    SOURCE_PROVIDED,
    SOURCE_QI_GEO,
    PageQuery,
    PageReportConfig,
    build_parser,
    build_report,
    collect_provided_queries,
    dedupe_queries,
    estimated_intent_queries,
    heading_baseline_queries,
    load_page_queries,
    main,
    plan_live_queries,
    run_page_report,
)
from qigeo.llm import LLMResponse, Usage, WebCitation, WebSearchAnswer, normalize_url

MODEL = "gpt-5.4-mini"
PAGE_URL = "https://example.com/guide/alpha"
SITE_URL = "https://example.com"
OTHER_URL = "https://other.example/page"
BODY = "Alpha topic is explained here. Beta detail is mentioned."
EDIT_ADDITION = "Its usage and safety are explained."


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _FakeWebSearchClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[tuple[str, str]] = []

    def answer(self, query: str, *, model: str) -> WebSearchAnswer:
        self.calls.append((query, model))
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _ScriptedLLM:
    """Deterministic QI-GEO stage responder for synthetic documents."""

    provider = "scripted"

    def __init__(self, *, fail_if_called: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_if_called = fail_if_called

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
        if self.fail_if_called:
            raise AssertionError("LLM must not be called")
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
        return LLMResponse(
            texts=(self._respond(prompt),),
            usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model=model,
            provider=self.provider,
        )

    def _respond(self, prompt: str) -> str:
        if "Resolve coreferences" in prompt:
            return json.dumps({"mentions": [{"mention": "here", "entity": "Alpha topic"}]})
        if "Extract entities and subject-predicate-object relations" in prompt:
            return json.dumps(
                {
                    "entities": [
                        ["Alpha topic", "concept", "b0001"],
                        ["Beta detail", "concept", "b0001"],
                    ],
                    "relations": [["E1", "is explained in", "E2", "b0001"]],
                }
            )
        if "Map each entity to a KG node id/type" in prompt:
            return json.dumps(
                {
                    "nodes": [
                        {"name": "Alpha topic", "kg_id": "kg:concept:alpha", "kg_type": "concept"},
                        {"name": "Beta detail", "kg_id": "kg:concept:beta", "kg_type": "concept"},
                    ],
                    "relations": [
                        {
                            "subject": "Alpha topic",
                            "predicate": "is explained in",
                            "object": "Beta detail",
                            "kg_predicate": "kg:relation:explain",
                            "relation_type": "definitional",
                        }
                    ],
                }
            )
        if "Expand the document knowledge graph" in prompt:
            return json.dumps(
                {
                    "terms": [
                        {
                            "concept": "Alpha topic rationale",
                            "source_node": "kg:concept:alpha",
                            "relation_type": "definitional",
                            "rationale": "definition of alpha topic",
                            "anchor_id": "b0001",
                        }
                    ]
                }
            )
        if "Infer the search intents" in prompt:
            return json.dumps(
                {
                    "intents": [
                        [
                            "How alpha topic is used",
                            "alpha topic usage",
                            "b0001",
                            0.8,
                            "The block explains alpha topic.",
                        ],
                        [
                            "Alpha topic safety",
                            "alpha topic safety",
                            "b0001",
                            0.6,
                            "The block mentions safety.",
                        ],
                    ]
                }
            )
        if "Identify informational gaps" in prompt:
            return json.dumps(
                {
                    "gaps": [
                        {
                            "concept": "Alpha topic usage",
                            "explanation": "How alpha topic is used.",
                            "rationale": "The block mentions alpha topic.",
                            "confidence": 0.8,
                            "anchor_id": "b0001",
                        },
                        {
                            "concept": "Alpha topic safety",
                            "explanation": "Safety of alpha topic.",
                            "rationale": "The block mentions alpha topic.",
                            "confidence": 0.5,
                            "anchor_id": "b0001",
                        },
                    ]
                }
            )
        if "Append one short localized addition" in prompt:
            return json.dumps(
                {
                    "anchor_id": "b0001",
                    "addition": EDIT_ADDITION,
                    "grounding": ["Alpha topic usage", "Alpha topic safety"],
                }
            )
        if "Decide whether the proposed block keeps the original claims" in prompt:
            return json.dumps(
                {"claims_preserved": True, "differences": [], "rationale": "same claims"}
            )
        raise AssertionError(f"unexpected prompt: {prompt[:80]!r}")


class _ManyIntentsLLM(_ScriptedLLM):
    """Scripted LLM returning four stage 05.5 intents (more than the default cap)."""

    INTENTS: tuple[tuple[str, str, str, float, str], ...] = (
        ("How alpha topic is used", "alpha topic usage", "b0001", 0.8, "block text"),
        ("Alpha topic safety", "alpha topic safety", "b0001", 0.6, "block text"),
        ("Alpha topic dosage", "alpha topic dosage", "b0001", 0.5, "block text"),
        ("Alpha topic storage", "alpha topic storage", "b0001", 0.4, "block text"),
    )

    def _respond(self, prompt: str) -> str:
        if "Infer the search intents" in prompt:
            return json.dumps({"intents": [list(intent) for intent in self.INTENTS]})
        return super()._respond(prompt)


class _NoIntentLLM(_ScriptedLLM):
    """Scripted LLM whose stage 05.5 returns no intent (gaps still exist)."""

    def _respond(self, prompt: str) -> str:
        if "Infer the search intents" in prompt:
            return json.dumps({"intents": []})
        return super()._respond(prompt)


def _article(
    *,
    url: str = PAGE_URL,
    body: str = BODY,
    headings: tuple[str, ...] = ("Alpha usage", "Beta detail"),
    faq: tuple[str, ...] = ("What is alpha?",),
) -> Article:
    return Article(
        url=url,
        title="Alpha guide",
        h1="Alpha guide",
        body_text=body,
        sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        updated_at=date(2026, 12, 20),
        fetched_at=datetime(2026, 12, 21, tzinfo=UTC),
        jsonld_types=("Article", "FAQPage"),
        headings=headings,
        faq_questions=faq,
    )


def _citation(
    url: str = PAGE_URL,
    start_index: int | None = 0,
    end_index: int | None = 10,
    *,
    title: str = "Alpha guide",
) -> WebCitation:
    return WebCitation(
        url=url,
        normalized_url=normalize_url(url),
        title=title,
        start_index=start_index,
        end_index=end_index,
    )


def _answer(
    text: str = "a" * 100,
    citations: list[WebCitation] | None = None,
    *,
    search_queries: list[str] | None = None,
    usage: Usage | None = None,
    model: str = MODEL,
    web_search_calls: int | None = 1,
) -> WebSearchAnswer:
    return WebSearchAnswer(
        answer_text=text,
        citations=tuple(citations or []),
        search_queries=tuple(search_queries or []),
        usage=usage or Usage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        model=model,
        web_search_calls=web_search_calls,
        web_search_calls_source=None if web_search_calls is None else "response",
    )


def _fetcher(article: Article | None = None):
    requested: list[str] = []

    def fetch(url: str) -> Article:
        requested.append(url)
        return article if article is not None else _article(url=url)

    fetch.requested = requested  # type: ignore[attr-defined]
    return fetch


def _config(tmp_path: Path, **overrides: Any) -> PageReportConfig:
    defaults: dict[str, Any] = {
        "url": PAGE_URL,
        "experiments_dir": str(tmp_path / "experiments"),
    }
    defaults.update(overrides)
    return PageReportConfig(**defaults)


def _read_records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# --- CLI parsing ------------------------------------------------------------


def test_parser_requires_url() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


@pytest.mark.parametrize(
    "argv",
    [
        ["--url", PAGE_URL, "--repetitions", "0"],
        ["--url", PAGE_URL, "--max-queries", "0"],
        ["--url", PAGE_URL, "--budget-usd", "0"],
        ["--url", PAGE_URL, "--budget-usd", "-1"],
        ["--url", "not-a-url"],
        ["--url", "ftp://example.com/page"],
        ["--url", PAGE_URL, "--heading-baseline"],
    ],
)
def test_cli_rejects_invalid_arguments(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    returncode = main(argv)
    captured = capsys.readouterr()
    assert returncode == 1
    assert "page report error" in captured.err


def test_cli_rejects_queries_without_live() -> None:
    with pytest.raises(ConfigError, match="--live"):
        PageReportConfig(url=PAGE_URL, queries=("alpha",))
    with pytest.raises(ConfigError, match="--live"):
        PageReportConfig(url=PAGE_URL, heading_baseline=True)
    with pytest.raises(ConfigError, match="--live"):
        PageReportConfig(url=PAGE_URL, force_search=True)


def test_cli_defaults_max_intents_and_max_gaps_are_five() -> None:
    args = build_parser().parse_args(["--url", PAGE_URL])
    assert args.max_intents == 5
    assert args.max_gaps == 5
    config = PageReportConfig(url=PAGE_URL)
    assert config.max_intents == 5
    assert config.max_gaps == 5
    settings = config.to_dict()
    assert settings["max_intents"] == 5
    assert settings["max_gaps"] == 5


@pytest.mark.parametrize(
    "argv",
    [
        ["--url", PAGE_URL, "--max-intents", "0"],
        ["--url", PAGE_URL, "--max-intents", "-1"],
        ["--url", PAGE_URL, "--max-gaps", "0"],
        ["--url", PAGE_URL, "--max-gaps", "-3"],
        ["--url", PAGE_URL, "--max-intents", "many"],
    ],
)
def test_cli_rejects_max_intents_and_max_gaps_below_one(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    captured = capsys.readouterr()
    assert excinfo.value.code == 2
    assert "--max-intents" in captured.err or "--max-gaps" in captured.err
    assert "must be >= 1" in captured.err or "must be an integer" in captured.err


def test_config_rejects_max_intents_and_max_gaps_below_one() -> None:
    with pytest.raises(ConfigError, match="max_intents"):
        PageReportConfig(url=PAGE_URL, max_intents=0)
    with pytest.raises(ConfigError, match="max_gaps"):
        PageReportConfig(url=PAGE_URL, max_gaps=0)


# --- query loading ----------------------------------------------------------


def test_load_queries_yaml_string_list(tmp_path: Path) -> None:
    path = tmp_path / "queries.yaml"
    path.write_text(yaml.safe_dump({"queries": ["alpha usage", "beta detail"]}), encoding="utf-8")

    queries = load_page_queries(path)

    assert [q.query for q in queries] == ["alpha usage", "beta detail"]
    assert all(q.source == SOURCE_PROVIDED for q in queries)


def test_load_queries_yaml_mapping_list(tmp_path: Path) -> None:
    path = tmp_path / "queries.yaml"
    path.write_text(
        yaml.safe_dump(
            {"queries": [{"query": "alpha usage", "note": "why"}, {"query": "beta detail"}]}
        ),
        encoding="utf-8",
    )

    queries = load_page_queries(path)

    assert [(q.query, q.note) for q in queries] == [
        ("alpha usage", "why"),
        ("beta detail", ""),
    ]


def test_load_queries_plain_text_skips_comments_and_blanks(tmp_path: Path) -> None:
    path = tmp_path / "queries.txt"
    path.write_text(
        "# comment\n\nalpha usage\n  beta   detail  \n# another\n",
        encoding="utf-8",
    )

    queries = load_page_queries(path)

    assert [q.query for q in queries] == ["alpha usage", "beta detail"]


def test_load_queries_existing_cbx_format_ignores_target(tmp_path: Path) -> None:
    path = tmp_path / "cbx.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "target_url": "https://www.example.org/guide",
                "target_site": "https://www.example.org",
                "queries": [
                    {"query": "alpha usage", "source": "gsc", "note": "real query"},
                    {"query": "beta detail", "source": "article", "note": "hand written"},
                ],
            }
        ),
        encoding="utf-8",
    )

    queries = load_page_queries(path)

    assert [q.query for q in queries] == ["alpha usage", "beta detail"]
    assert [q.note for q in queries] == ["real query", "hand written"]


def test_load_queries_rejects_malformed_yaml(tmp_path: Path) -> None:
    path = tmp_path / "queries.yaml"
    path.write_text("other: value\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="queries"):
        load_page_queries(path)


def test_load_queries_rejects_unknown_entry_key(tmp_path: Path) -> None:
    path = tmp_path / "queries.yaml"
    path.write_text(
        yaml.safe_dump({"queries": [{"query": "alpha", "unexpected": 1}]}),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="unknown key"):
        load_page_queries(path)


def test_load_queries_rejects_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "queries.txt"
    path.write_text("\n# only comments\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="no queries"):
        load_page_queries(path)


def test_provided_queries_dedupe_file_and_cli(tmp_path: Path) -> None:
    path = tmp_path / "queries.txt"
    path.write_text("alpha usage\nbeta detail\n", encoding="utf-8")
    config = _config(
        tmp_path,
        live=True,
        queries_path=str(path),
        queries=("Beta Detail", "gamma usage"),
    )

    provided = collect_provided_queries(config)

    assert [q.query for q in provided] == ["alpha usage", "beta detail", "gamma usage"]
    assert all(q.source == SOURCE_PROVIDED for q in provided)


def test_dedupe_queries_is_case_insensitive_and_keeps_first() -> None:
    queries = dedupe_queries(
        [
            PageQuery(query="Alpha Usage", source=SOURCE_QI_GEO),
            PageQuery(query="alpha usage", source=SOURCE_PROVIDED),
            PageQuery(query="beta", source=SOURCE_PROVIDED),
        ]
    )

    assert [(q.query, q.source) for q in queries] == [
        ("Alpha Usage", SOURCE_QI_GEO),
        ("beta", SOURCE_PROVIDED),
    ]


# --- query planning ---------------------------------------------------------


def test_estimated_intent_queries_use_gap_concepts_verbatim() -> None:
    gaps = [
        {"rank": 1, "concept": "Alpha topic usage", "anchor_id": "b0001"},
        {"rank": 2, "concept": "Alpha topic  safety", "anchor_id": "b0002"},
        {"rank": 3, "concept": "Alpha topic usage", "anchor_id": "b0003"},
    ]

    queries = estimated_intent_queries(gaps, max_queries=10)

    assert [q.query for q in queries] == ["Alpha topic usage", "Alpha topic safety"]
    assert all(q.source == SOURCE_QI_GEO for q in queries)
    assert queries[0].note == "gap rank 1 / anchor b0001"


def test_estimated_intent_queries_use_stage_intent_queries() -> None:
    gaps = [{"rank": 1, "concept": "Old gap concept", "anchor_id": "b0001"}]
    intents = [
        {
            "intent": "How alpha topic is used",
            "query": "Alpha topic  usage",
            "anchor_id": "b0001",
            "confidence": 0.8,
            "rationale": "The block explains alpha topic.",
        },
        {
            "intent": "Alpha topic safety",
            "query": "alpha topic usage",
            "anchor_id": "b0001",
            "confidence": 0.6,
            "rationale": "Duplicate query.",
        },
        {
            "intent": "Alpha topic storage",
            "query": "alpha topic storage",
            "anchor_id": "b0001",
            "confidence": 0.5,
            "rationale": "The block mentions storage.",
        },
    ]

    queries = estimated_intent_queries(gaps, intents=intents, max_queries=10)

    assert [q.query for q in queries] == ["Alpha topic usage", "alpha topic storage"]
    assert all(q.source == SOURCE_QI_GEO for q in queries)
    assert queries[0].note == "intent rank 1 / anchor b0001"


def test_estimated_intent_queries_empty_intents_does_not_fall_back() -> None:
    gaps = [{"rank": 1, "concept": "Old gap concept", "anchor_id": "b0001"}]

    assert estimated_intent_queries(gaps, intents=(), max_queries=10) == ()


def test_estimated_intent_queries_respect_max_queries() -> None:
    gaps = [{"rank": index, "concept": f"concept {index}"} for index in range(1, 6)]

    queries = estimated_intent_queries(gaps, max_queries=2)

    assert [q.query for q in queries] == ["concept 1", "concept 2"]
    intent_queries = estimated_intent_queries(
        gaps,
        intents=[{"query": f"intent {index}", "anchor_id": "b0001"} for index in range(3)],
        max_queries=2,
    )
    assert [q.query for q in intent_queries] == ["intent 0", "intent 1"]


def test_heading_baseline_queries_respect_max_and_label() -> None:
    queries = heading_baseline_queries(_article(), max_queries=2)

    assert [q.query for q in queries] == ["Alpha usage", "Beta detail"]
    assert all(q.source == SOURCE_HEADING for q in queries)
    assert [q.note for q in queries] == ["heading", "heading"]


def test_plan_uses_qi_geo_intents_by_default_not_headings() -> None:
    config = PageReportConfig(url=PAGE_URL, live=True)
    gaps = [{"rank": 1, "concept": "Alpha topic usage", "anchor_id": "b0001"}]

    planned = plan_live_queries(config, provided=(), gaps=gaps, article=_article())

    assert [(q.query, q.source) for q in planned] == [
        ("Alpha topic usage", SOURCE_QI_GEO),
    ]
    assert not any(q.source == SOURCE_HEADING for q in planned)


def test_plan_uses_stage_intent_queries_over_gap_concepts() -> None:
    config = PageReportConfig(url=PAGE_URL, live=True)
    gaps = [{"rank": 1, "concept": "Old gap concept", "anchor_id": "b0001"}]
    intents = [
        {"intent": "How alpha topic is used", "query": "alpha topic usage", "anchor_id": "b0001"}
    ]

    planned = plan_live_queries(config, provided=(), gaps=gaps, intents=intents, article=_article())

    assert [(q.query, q.source) for q in planned] == [
        ("alpha topic usage", SOURCE_QI_GEO),
    ]


def test_plan_uses_provided_queries_instead_of_estimated_intents() -> None:
    config = PageReportConfig(url=PAGE_URL, live=True, queries=("alpha usage",))
    gaps = [{"rank": 1, "concept": "Alpha topic usage", "anchor_id": "b0001"}]

    planned = plan_live_queries(
        config,
        provided=collect_provided_queries(config),
        gaps=gaps,
        article=_article(),
    )

    assert [(q.query, q.source) for q in planned] == [("alpha usage", SOURCE_PROVIDED)]


def test_plan_appends_heading_baseline_only_when_requested() -> None:
    config = PageReportConfig(url=PAGE_URL, live=True, heading_baseline=True)
    gaps = [{"rank": 1, "concept": "Alpha topic usage", "anchor_id": "b0001"}]

    planned = plan_live_queries(config, provided=(), gaps=gaps, article=_article())

    assert [(q.query, q.source) for q in planned] == [
        ("Alpha topic usage", SOURCE_QI_GEO),
        ("Alpha usage", SOURCE_HEADING),
        ("Beta detail", SOURCE_HEADING),
        ("What is alpha?", SOURCE_HEADING),
    ]


def test_plan_dedupes_heading_query_matching_estimated_intent() -> None:
    config = PageReportConfig(url=PAGE_URL, live=True, heading_baseline=True)
    gaps = [{"rank": 1, "concept": "Alpha usage", "anchor_id": "b0001"}]

    planned = plan_live_queries(config, provided=(), gaps=gaps, article=_article())

    assert [(q.query, q.source) for q in planned][:2] == [
        ("Alpha usage", SOURCE_QI_GEO),
        ("Beta detail", SOURCE_HEADING),
    ]


def test_qi_geo_mode_selection() -> None:
    assert PageReportConfig(url=PAGE_URL).qi_geo_mode == "none"
    assert PageReportConfig(url=PAGE_URL, live=True).qi_geo_mode == "analyze"
    assert PageReportConfig(url=PAGE_URL, live=True, queries=("a",)).qi_geo_mode == "none"
    assert PageReportConfig(url=PAGE_URL, optimize=True).qi_geo_mode == "optimize"
    assert PageReportConfig(url=PAGE_URL, optimize=True, live=True).qi_geo_mode == "optimize"


# --- dry-run ----------------------------------------------------------------


def test_dry_run_plans_without_network_api_or_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("dry-run must not create a client")

    def fail_fetch(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("dry-run must not fetch the page")

    monkeypatch.setattr(page_report_module, "OpenAIWebSearchClient", fail_client)
    monkeypatch.setattr(page_report_module, "OpenAICompatibleClient", fail_client)
    monkeypatch.setattr(page_report_module, "fetch_article", fail_fetch)
    experiments_dir = tmp_path / "experiments"

    returncode = main(
        [
            "--url",
            PAGE_URL,
            "--live",
            "--experiments-dir",
            str(experiments_dir),
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert f"url={PAGE_URL}" in output
    assert "host=example.com" in output
    assert f"model={MODEL}" in output
    assert "live=true" in output
    assert "optimize=false" in output
    assert "heading_baseline=false" in output
    assert "force_search=false" in output
    assert "qi_geo_mode=analyze" in output
    assert "query_source=qi_geo" in output
    assert "provided_queries=0" in output
    assert "budget_usd=0.5" in output
    assert not experiments_dir.exists()


def test_dry_run_reports_provided_queries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    queries_path = tmp_path / "queries.txt"
    queries_path.write_text("alpha usage\nbeta detail\n", encoding="utf-8")

    returncode = main(
        [
            "--url",
            PAGE_URL,
            "--live",
            "--queries",
            str(queries_path),
            "--query",
            "gamma usage",
            "--heading-baseline",
            "--optimize",
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert returncode == 0
    assert "qi_geo_mode=optimize" in output
    assert "query_source=provided" in output
    assert "provided_queries=3" in output
    assert "heading_baseline=true" in output
    assert "force_search=false" in output
    assert not (tmp_path / "experiments").exists()


def test_dry_run_reports_force_search(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--url", PAGE_URL, "--live", "--force-search", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "force_search=true" in output


def test_dry_run_reports_no_query_source_without_live(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--url", PAGE_URL, "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "query_source=none" in output
    assert "qi_geo_mode=none" in output


def test_dry_run_reports_max_intents_and_max_gaps(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--url", PAGE_URL, "--dry-run"]) == 0
    default_output = capsys.readouterr().out
    assert "max_intents=5" in default_output
    assert "max_gaps=5" in default_output

    assert main(["--url", PAGE_URL, "--max-intents", "8", "--max-gaps", "7", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "max_intents=8" in output
    assert "max_gaps=7" in output


# --- offline page diagnosis -------------------------------------------------


def test_page_only_run_records_page_facts_and_skips_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no API client must be created without --live/--optimize")

    monkeypatch.setattr(page_report_module, "OpenAIWebSearchClient", fail_client)
    monkeypatch.setattr(page_report_module, "OpenAICompatibleClient", fail_client)
    fetcher = _fetcher()

    outcome = run_page_report(_config(tmp_path), fetcher=fetcher)

    assert fetcher.requested == [PAGE_URL]
    records = _read_records(outcome.results_path)
    assert [record["type"] for record in records] == ["page"]
    page = records[0]
    assert page["title"] == "Alpha guide"
    assert page["body_chars"] == len(BODY)
    assert page["headings_count"] == 2
    assert page["faq_questions_count"] == 1
    assert page["updated_at"] == "2026-12-20"
    assert page["sha256"] == hashlib.sha256(BODY.encode("utf-8")).hexdigest()

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["normalized_url"] == PAGE_URL
    assert manifest["target_host"] == "example.com"
    assert manifest["qi_geo_mode"] == "none"
    assert manifest["flags"] == {
        "live": False,
        "optimize": False,
        "heading_baseline": False,
        "force_search": False,
    }
    assert manifest["page"]["title"] == "Alpha guide"
    assert manifest["cost_usd"] == 0.0
    assert "error" not in manifest
    assert outcome.run_id in str(outcome.run_dir)

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "## 1. ページの基本情報" in report
    assert "## 2. QI-GEO が推定した検索意図" in report
    assert "## 3. 引用状況（生成AI検索、`--live` のみ）" in report
    assert "## 4. 推定された不足（情報ギャップ）" in report
    assert "## 5. 追記案（`--optimize` のみ）" in report
    assert "## 6. 費用と限界" in report
    assert "未実施" in report
    assert "**単一 URL では検索順位や表示順位は測れない**" in report


def test_fetch_failure_writes_manifest_error_and_report(tmp_path: Path) -> None:
    def failing_fetch(url: str) -> Article:
        raise ArticleFetchError(f"GET {url} failed with HTTP 500")

    with pytest.raises(ArticleFetchError):
        run_page_report(_config(tmp_path), fetcher=failing_fetch)

    run_dir = next((tmp_path / "experiments").iterdir())
    manifest = json.loads((run_dir / "page_manifest.json").read_text(encoding="utf-8"))
    assert "ArticleFetchError" in manifest["error"]
    assert manifest["page"] is None
    report = (run_dir / "page_report.md").read_text(encoding="utf-8")
    assert "中止" in report
    assert (run_dir / "page_results.jsonl").is_file()


# --- live citations ---------------------------------------------------------


def test_live_uses_qi_geo_estimated_intents_by_default(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer(), _answer()])
    config = _config(tmp_path, live=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    assert [query for query, _ in client.calls] == [
        "alpha topic usage",
        "alpha topic safety",
    ]
    assert llm.calls, "QI-GEO must run to derive the estimated intents"
    records = _read_records(outcome.results_path)
    assert [record["type"] for record in records] == ["page", "qi_geo", "citation", "citation"]
    citations = [record for record in records if record["type"] == "citation"]
    assert all(record["source"] == SOURCE_QI_GEO for record in citations)
    assert not any(record["source"] == SOURCE_HEADING for record in citations)

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["qi_geo_mode"] == "analyze"
    assert manifest["query_sources"] == {"qi_geo": 2}
    assert manifest["qi_geo"]["estimated_intents"] == [
        "alpha topic usage",
        "alpha topic safety",
    ]
    assert manifest["qi_geo"]["intents_count"] == 2
    assert [intent["query"] for intent in manifest["qi_geo"]["intents"]] == [
        "alpha topic usage",
        "alpha topic safety",
    ]
    assert manifest["qi_geo"]["mode"] == "analyze"
    assert (outcome.run_dir / "qi_geo").is_dir()
    assert not (outcome.run_dir / "optimized_document.txt").exists()

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "How alpha topic is used" in report
    assert "alpha topic usage" in report
    assert "| # | 推定検索意図 | 検索クエリ | 根拠 | アンカー | 信頼度 |" in report
    assert "QI-GEO 推定検索意図" in report
    assert "H1 の LLM 判定は不支持" in report
    assert "推定意図に対するもの" in report
    assert "H1 の実測では" not in report


def test_live_with_user_queries_does_not_run_qi_geo(tmp_path: Path) -> None:
    llm = _ScriptedLLM(fail_if_called=True)
    client = _FakeWebSearchClient([_answer()])
    config = _config(tmp_path, live=True, queries=("real search query",))

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    assert [query for query, _ in client.calls] == ["real search query"]
    assert llm.calls == []
    records = _read_records(outcome.results_path)
    assert [record["type"] for record in records] == ["page", "citation"]
    assert records[1]["source"] == SOURCE_PROVIDED
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["qi_geo_mode"] == "none"
    assert manifest["qi_geo"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "QI-GEO が推定した検索意図" in report
    assert "未実施" in report
    assert "利用者指定" in report
    assert "推定意図に対するもの" not in report


def test_heading_baseline_is_opt_in_and_labelled(tmp_path: Path) -> None:
    client = _FakeWebSearchClient([_answer(), _answer(), _answer(), _answer()])
    config = _config(tmp_path, live=True, queries=("real search query",), heading_baseline=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    assert [query for query, _ in client.calls] == [
        "real search query",
        "Alpha usage",
        "Beta detail",
        "What is alpha?",
    ]
    records = _read_records(outcome.results_path)
    citation_sources = [record["source"] for record in records if record["type"] == "citation"]
    assert citation_sources == [
        SOURCE_PROVIDED,
        SOURCE_HEADING,
        SOURCE_HEADING,
        SOURCE_HEADING,
    ]
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_sources"] == {"heading": 3, "provided": 1}
    assert manifest["flags"]["heading_baseline"] is True
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "見出し由来（参考値）" in report
    assert "H1 の実測では" in report


def test_max_queries_limits_estimated_intent_queries(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer()])
    config = _config(tmp_path, live=True, max_queries=1)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    assert len(client.calls) == 1
    assert client.calls[0][0] == "alpha topic usage"
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_count"] == 1
    assert manifest["query_sources"] == {"qi_geo": 1}


def test_max_intents_and_max_gaps_reach_the_optimizer_config(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer(), _answer()])
    config = _config(tmp_path, live=True, max_intents=8, max_gaps=7)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    prompts = [call["prompt"] for call in llm.calls]
    assert any("Return at most 8 search intents." in prompt for prompt in prompts)
    assert any("Return at most 7 gaps." in prompt for prompt in prompts)
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["max_intents"] == 8
    assert manifest["max_gaps"] == 7
    assert manifest["config"]["max_intents"] == 8
    assert manifest["config"]["max_gaps"] == 7
    assert manifest["qi_geo"]["max_intents"] == 8
    assert manifest["qi_geo"]["max_gaps"] == 7
    assert manifest["intent_truncation"] is None
    qi_geo = _read_records(outcome.results_path)[1]
    assert qi_geo["max_intents"] == 8
    assert qi_geo["max_gaps"] == 7


def test_default_max_intents_and_max_gaps_stay_five(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer(), _answer()])
    config = _config(tmp_path, live=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    prompts = [call["prompt"] for call in llm.calls]
    assert any("Return at most 5 search intents." in prompt for prompt in prompts)
    assert any("Return at most 5 gaps." in prompt for prompt in prompts)
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["max_intents"] == 5
    assert manifest["max_gaps"] == 5
    assert manifest["qi_geo"]["max_intents"] == 5
    assert manifest["qi_geo"]["max_gaps"] == 5
    assert manifest["intent_truncation"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "既定値以外の上限で実行" not in report
    assert "| 上限 (max_intents / max_gaps) | 5 / 5（既定 5 / 5） |" in report


def test_non_default_caps_are_noted_as_reference_only(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer(), _answer()])
    config = _config(tmp_path, live=True, max_intents=8, max_gaps=7)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "既定値以外の上限で実行" in report
    assert "max_intents=8" in report
    assert "max_gaps=7" in report
    assert "参考値" in report
    assert "事前登録の H1/H2 評価候補は上位 5 ギャップ" in report
    assert "| 上限 (max_intents / max_gaps) | 8 / 7（既定 5 / 5 以外: 参考値） |" in report


def test_intent_truncation_is_recorded_when_max_intents_exceeds_max_queries(
    tmp_path: Path,
) -> None:
    llm = _ManyIntentsLLM()
    client = _FakeWebSearchClient([_answer()])
    config = _config(tmp_path, live=True, max_intents=3, max_queries=1)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    assert [call[0] for call in client.calls] == ["alpha topic usage"]
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["max_intents"] == 3
    assert manifest["max_queries"] == 1
    assert manifest["qi_geo"]["intents_count"] == 3
    assert manifest["intent_truncation"] == {
        "max_intents": 3,
        "max_queries": 1,
        "intents_count": 3,
        "qi_geo_queries": 1,
        "not_converted": 2,
    }
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "intent_truncation" in report
    assert "頭打ち" in report
    assert "--max-intents 3" in report
    assert "--max-queries 1" in report


def test_intent_truncation_note_is_skipped_when_no_intent_is_dropped(tmp_path: Path) -> None:
    client = _FakeWebSearchClient([])
    config = _config(tmp_path, live=True, max_intents=12)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_NoIntentLLM(),
    )

    assert client.calls == []
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["max_intents"] == 12
    assert manifest["intent_truncation"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "頭打ち" not in report
    assert "intent_truncation" not in report


def test_intent_truncation_counts_only_intent_queries_with_heading_baseline(
    tmp_path: Path,
) -> None:
    llm = _ManyIntentsLLM()
    client = _FakeWebSearchClient([_answer(), _answer(), _answer()])
    config = _config(tmp_path, live=True, max_intents=3, max_queries=1, heading_baseline=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=llm,
    )

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["intent_truncation"] == {
        "max_intents": 3,
        "max_queries": 1,
        "intents_count": 3,
        "qi_geo_queries": 1,
        "not_converted": 2,
    }
    assert manifest["query_count"] == len(client.calls)
    assert manifest["query_count"] > manifest["intent_truncation"]["qi_geo_queries"]
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "QI-GEO 推定検索意図からの `--live` のクエリは 1 件" in report


def test_non_default_caps_are_not_noted_when_qi_geo_does_not_run(tmp_path: Path) -> None:
    client = _FakeWebSearchClient([_answer()])
    config = _config(tmp_path, live=True, queries=("actual query",), max_intents=8, max_gaps=7)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    assert [call[0] for call in client.calls] == ["actual query"]
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["qi_geo_mode"] == "none"
    assert manifest["qi_geo"] is None
    assert manifest["intent_truncation"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "既定値以外の上限で実行" not in report
    assert "| 上限 (max_intents / max_gaps) | 8 / 7（QI-GEO 未実行のため未使用） |" in report


def test_live_with_larger_max_intents_keeps_empty_intents_unconverted(tmp_path: Path) -> None:
    client = _FakeWebSearchClient([])
    config = _config(tmp_path, live=True, max_intents=8)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_NoIntentLLM(),
    )

    assert client.calls == []
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["max_intents"] == 8
    assert manifest["query_count"] == 0
    assert manifest["queries"] == []
    assert manifest["qi_geo"]["intents_count"] == 0
    assert manifest["qi_geo"]["estimated_intents"] == []
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "(検出なし)" in report
    assert "段階 05.5 の検索意図が空" in report
    assert "(記録なし)" in report


def test_protected_section_review_is_unchanged_with_larger_max_gaps(tmp_path: Path) -> None:
    body = "アルファの安全性と用法を説明する。"
    default = run_page_report(
        _config(tmp_path / "default", optimize=True),
        fetcher=_fetcher(_article(body=body)),
        llm=_ScriptedLLM(),
    )
    larger = run_page_report(
        _config(tmp_path / "larger", optimize=True, max_gaps=7),
        fetcher=_fetcher(_article(body=body)),
        llm=_ScriptedLLM(),
    )

    default_qi = _read_records(default.results_path)[1]
    larger_qi = _read_records(larger.results_path)[1]
    assert larger_qi["gaps"] == default_qi["gaps"]
    assert larger_qi["edits"] == default_qi["edits"]
    assert [(a["status"], a["reason"], a["review_required"]) for a in larger_qi["attempts"]] == [
        (a["status"], a["reason"], a["review_required"]) for a in default_qi["attempts"]
    ]
    assert larger_qi["attempts"]
    assert any(attempt["review_required"] for attempt in larger_qi["attempts"])
    assert all(attempt["reason"] == "protected_section" for attempt in larger_qi["attempts"])
    report = larger.report_path.read_text(encoding="utf-8")
    assert "既定値以外の上限で実行" in report
    assert "保護セクション" in report


def test_live_without_gaps_records_no_queries(tmp_path: Path) -> None:
    class _NoGapLLM(_ScriptedLLM):
        def _respond(self, prompt: str) -> str:
            if "Infer the search intents" in prompt:
                return json.dumps({"intents": []})
            if "Identify informational gaps" in prompt:
                return json.dumps({"gaps": []})
            return super()._respond(prompt)

    client = _FakeWebSearchClient([])
    config = _config(tmp_path, live=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_NoGapLLM(),
    )

    assert client.calls == []
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_count"] == 0
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "(記録なし)" in report


def test_live_without_intents_records_no_queries_even_with_gaps(tmp_path: Path) -> None:
    class _NoIntentLLM(_ScriptedLLM):
        def _respond(self, prompt: str) -> str:
            if "Infer the search intents" in prompt:
                return json.dumps({"intents": []})
            return super()._respond(prompt)

    client = _FakeWebSearchClient([])
    config = _config(tmp_path, live=True)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_NoIntentLLM(),
    )

    assert client.calls == []
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_count"] == 0
    assert manifest["qi_geo"]["intents_count"] == 0
    assert manifest["qi_geo"]["estimated_intents"] == []
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "(検出なし)" in report
    assert "(記録なし)" in report


def test_citation_aggregation_target_site_and_uncited(tmp_path: Path) -> None:
    other_page = f"{SITE_URL}/guide/other"
    tracked = f"{PAGE_URL}?utm_source=openai#faq"
    client = _FakeWebSearchClient(
        [
            _answer("c" * 100, [_citation(tracked, 0, 10), _citation(OTHER_URL, 20, 30)]),
            _answer("d" * 100, [_citation(other_page, 0, 10)]),
            _answer("e" * 100, []),
        ]
    )
    config = _config(tmp_path, live=True, queries=("q1", "q2", "q3"))

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    records = [r for r in _read_records(outcome.results_path) if r["type"] == "citation"]
    assert [r["target_cited"] for r in records] == [True, False, False]
    assert [r["site_cited"] for r in records] == [True, True, False]
    assert records[0]["citations"][0]["normalized_url"] == PAGE_URL
    assert records[0]["cited_share"] == pytest.approx(0.1)
    assert records[0]["first_citation_position"] == 0
    assert records[2]["citations"] == []

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "対象 URL が引用された回答 | 1/3 (33.3%)" in report
    assert "同一サイトが引用された回答 | 2/3 (66.7%)" in report
    assert "| other.example | 1 |" in report
    assert "| example.com | 2 |" in report


def test_answers_without_web_search_are_excluded_from_citation_rates(
    tmp_path: Path,
) -> None:
    """web_search を呼ばなかった回答は引用率の分母から除き、明記する。"""
    client = _FakeWebSearchClient(
        [
            _answer("c" * 100, [_citation(PAGE_URL, 0, 10)], web_search_calls=1),
            _answer("d" * 100, [], web_search_calls=0),
        ]
    )
    config = _config(tmp_path, live=True, queries=("q1", "q2"))

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "web_search を実行した回答 | 1/2 (50.0%)" in report
    assert "対象 URL が引用された回答 | 1/1 (100.0%)" in report
    assert "web_search を実行しなかった回答が 1 件ある" in report
    assert "web_search 呼び出し" in report


def test_citation_rate_is_undefined_when_no_answer_searched(tmp_path: Path) -> None:
    """全回答が web_search を呼ばなかった場合、引用率は判定不能と表示する。"""
    client = _FakeWebSearchClient(
        [_answer("c" * 100, [], web_search_calls=0), _answer("d" * 100, [], web_search_calls=0)]
    )
    config = _config(tmp_path, live=True, queries=("q1", "q2"))

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "web_search を実行した回答 | 0/2 (0.0%)" in report
    assert "対象 URL が引用された回答 | —（web_search を実行した回答なし）" in report
    assert "web_search を実行しなかった回答が 2 件ある" in report


def test_repetitions_are_recorded_per_query(tmp_path: Path) -> None:
    client = _FakeWebSearchClient([_answer(), _answer(), _answer(), _answer()])
    config = _config(tmp_path, live=True, queries=("q1", "q2"), repetitions=2)

    outcome = run_page_report(
        config,
        fetcher=_fetcher(),
        web_search_client=client,
        llm=_ScriptedLLM(fail_if_called=True),
    )

    assert [query for query, _ in client.calls] == ["q1", "q1", "q2", "q2"]
    records = [r for r in _read_records(outcome.results_path) if r["type"] == "citation"]
    assert [(r["query"], r["repetition"]) for r in records] == [
        ("q1", 1),
        ("q1", 2),
        ("q2", 1),
        ("q2", 2),
    ]


# --- optimize ---------------------------------------------------------------


def test_optimize_reports_gaps_and_edit_proposals(tmp_path: Path) -> None:
    config = _config(tmp_path, optimize=True)

    outcome = run_page_report(config, fetcher=_fetcher(), llm=_ScriptedLLM())

    records = _read_records(outcome.results_path)
    assert [record["type"] for record in records] == ["page", "qi_geo"]
    qi_geo = records[1]
    assert qi_geo["mode"] == "optimize"
    assert [gap["concept"] for gap in qi_geo["gaps"]] == [
        "Alpha topic usage",
        "Alpha topic safety",
    ]
    assert qi_geo["changed"] is True
    assert qi_geo["edits"]["applied_count"] == 1
    assert qi_geo["attempts"][0]["status"] == "applied"
    assert qi_geo["attempts"][0]["addition"] == EDIT_ADDITION
    assert (outcome.run_dir / "optimized_document.txt").is_file()
    assert (outcome.run_dir / "qi_geo").is_dir()

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["qi_geo_mode"] == "optimize"
    assert manifest["qi_geo"]["gaps_count"] == 2
    assert manifest["qi_geo"]["changed"] is True
    assert manifest["flags"]["optimize"] is True

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "## 2. QI-GEO が推定した検索意図" in report
    assert "## 4. 推定された不足（情報ギャップ）" in report
    assert "## 5. 追記案（`--optimize` のみ）" in report
    assert "Alpha topic usage" in report
    assert "How alpha topic is used" in report
    assert "How alpha topic is used." in report
    assert "| # | 推定検索意図 | 検索クエリ | 根拠 | アンカー | 信頼度 |" in report
    assert "| # | 不足（ギャップ概念） | 何が足りないと推定したか |" in report
    assert "| # | 対応する不足 | アンカー | 状態 | 理由 | 要人手レビュー | 追記案 |" in report
    assert "適用" in report
    assert EDIT_ADDITION in report
    assert "要人手レビュー" in report
    assert "提案であり、ここで判定する義務はない" in report


def test_optimize_never_passes_queries_to_the_optimizer(tmp_path: Path) -> None:
    llm = _ScriptedLLM()
    client = _FakeWebSearchClient([_answer()])
    secret = "secret user query text"
    config = _config(tmp_path, optimize=True, live=True, queries=(secret,))

    run_page_report(config, fetcher=_fetcher(), web_search_client=client, llm=llm)

    assert llm.calls
    assert all(secret not in call["prompt"] for call in llm.calls)
    assert all(secret not in (call["system"] or "") for call in llm.calls)


# --- budget -----------------------------------------------------------------


def test_budget_exceeded_stops_run_and_keeps_partial_results(tmp_path: Path) -> None:
    huge = Usage(prompt_tokens=10_000_000, completion_tokens=0, total_tokens=10_000_000)
    client = _FakeWebSearchClient([_answer(usage=huge), _answer()])
    config = _config(tmp_path, live=True, queries=("q1", "q2"), budget_usd=0.5)

    with pytest.raises(BudgetExceededError):
        run_page_report(
            config,
            fetcher=_fetcher(),
            web_search_client=client,
            llm=_ScriptedLLM(fail_if_called=True),
        )

    assert len(client.calls) == 1
    run_dir = next((tmp_path / "experiments").iterdir())
    records = _read_records(run_dir / "page_results.jsonl")
    assert [record["type"] for record in records] == ["page", "citation"]
    manifest = json.loads((run_dir / "page_manifest.json").read_text(encoding="utf-8"))
    assert "BudgetExceededError" in manifest["error"]
    assert manifest["cost_usd"] > 0.5
    report = (run_dir / "page_report.md").read_text(encoding="utf-8")
    assert "中止" in report
    assert "対象 URL が引用された回答 | 0/1 (0.0%)" in report


def test_budget_exceeded_during_qi_geo_stops_run(tmp_path: Path) -> None:
    class _ExpensiveLLM(_ScriptedLLM):
        def complete(self, **kwargs: Any) -> LLMResponse:
            response = super().complete(**kwargs)
            return LLMResponse(
                texts=response.texts,
                usage=Usage(
                    prompt_tokens=10_000_000,
                    completion_tokens=0,
                    total_tokens=10_000_000,
                ),
                model=response.model,
                provider=response.provider,
            )

    config = _config(tmp_path, optimize=True, budget_usd=0.5)
    llm = _ExpensiveLLM()

    with pytest.raises(BudgetExceededError):
        run_page_report(config, fetcher=_fetcher(), llm=llm)

    # The guard is sticky: after the budget is exceeded no further provider call is made.
    assert len(llm.calls) == 1
    run_dir = next((tmp_path / "experiments").iterdir())
    manifest = json.loads((run_dir / "page_manifest.json").read_text(encoding="utf-8"))
    assert "BudgetExceededError" in manifest["error"]
    assert manifest["cost_usd"] > 0.5
    records = _read_records(run_dir / "page_results.jsonl")
    assert [record["type"] for record in records] == ["page", "qi_geo"]
    assert records[1]["changed"] is False


# --- CLI run ----------------------------------------------------------------


def test_cli_run_writes_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    experiments_dir = tmp_path / "experiments"
    fake_client = _FakeWebSearchClient([_answer()])
    captured: dict[str, Any] = {}

    def fake_openai_client(**kwargs: Any) -> _FakeWebSearchClient:
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr(page_report_module, "OpenAIWebSearchClient", fake_openai_client)
    monkeypatch.setattr(page_report_module, "fetch_article", lambda url: _article(url=url))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    returncode = main(
        [
            "--url",
            PAGE_URL,
            "--live",
            "--query",
            "alpha usage",
            "--experiments-dir",
            str(experiments_dir),
        ]
    )

    output = capsys.readouterr().out
    assert returncode == 0
    assert captured == {"timeout": 180.0, "max_attempts": 3}
    assert fake_client.calls == [("alpha usage", MODEL)]
    assert "run_id=" in output
    run_dir = next(experiments_dir.iterdir())
    assert (run_dir / "page_manifest.json").is_file()
    assert (run_dir / "page_results.jsonl").is_file()
    assert (run_dir / "page_report.md").is_file()


def test_cli_force_search_passes_tool_choice_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    experiments_dir = tmp_path / "experiments"
    fake_client = _FakeWebSearchClient([_answer()])
    captured: dict[str, Any] = {}

    def fake_openai_client(**kwargs: Any) -> _FakeWebSearchClient:
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr(page_report_module, "OpenAIWebSearchClient", fake_openai_client)
    monkeypatch.setattr(page_report_module, "fetch_article", lambda url: _article(url=url))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    returncode = main(
        [
            "--url",
            PAGE_URL,
            "--live",
            "--force-search",
            "--query",
            "alpha usage",
            "--experiments-dir",
            str(experiments_dir),
        ]
    )

    capsys.readouterr()
    assert returncode == 0
    assert captured == {"timeout": 180.0, "max_attempts": 3, "force_search": True}
    run_dir = next(experiments_dir.iterdir())
    manifest = json.loads((run_dir / "page_manifest.json").read_text(encoding="utf-8"))
    assert manifest["flags"]["force_search"] is True
    report = (run_dir / "page_report.md").read_text(encoding="utf-8")
    assert "--force-search" in report


def test_cli_fetch_error_returns_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def failing_fetch(url: str) -> Article:
        raise ArticleFetchError("boom")

    monkeypatch.setattr(page_report_module, "fetch_article", failing_fetch)

    returncode = main(["--url", PAGE_URL, "--experiments-dir", str(tmp_path / "exp")])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "page report error" in captured.err
    run_dir = next((tmp_path / "exp").iterdir())
    manifest = json.loads((run_dir / "page_manifest.json").read_text(encoding="utf-8"))
    assert "ArticleFetchError: boom" in manifest["error"]


def test_cli_missing_queries_file_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    returncode = main(
        [
            "--url",
            PAGE_URL,
            "--live",
            "--queries",
            str(tmp_path / "missing.yaml"),
        ]
    )

    captured = capsys.readouterr()
    assert returncode == 1
    assert "page report error" in captured.err
    assert not (tmp_path / "experiments").exists()


# --- report rendering -------------------------------------------------------


def test_report_legacy_qi_geo_without_intents_falls_back_to_gaps() -> None:
    manifest = {
        "run_id": "r-legacy",
        "started_at": "2026-12-21T00:00:00+00:00",
        "finished_at": "2026-12-21T00:00:01+00:00",
        "url": PAGE_URL,
        "normalized_url": PAGE_URL,
        "target_host": "example.com",
        "model": MODEL,
        "flags": {"live": True, "optimize": False, "heading_baseline": False},
        "qi_geo_mode": "analyze",
        "query_count": 1,
        "repetitions": 1,
        "budget_usd": 0.5,
        "page": {"title": "Alpha guide"},
        "usage_total": {},
        "cost_usd": None,
        "web_search_cost_usd": None,
        "wall_time_sec": 0.1,
        "error": None,
    }
    qi_geo_record = {
        "type": "qi_geo",
        "step": 2,
        "mode": "analyze",
        "source_id": "page:legacy",
        "diagnostics_path": "qi_geo/page_legacy.json",
        "optimized_text_path": None,
        "original_chars": 10,
        "optimized_chars": 10,
        "changed": False,
        "gaps": [
            {
                "rank": 1,
                "concept": "Legacy gap concept",
                "explanation": "old explanation",
                "rationale": "old rationale",
                "confidence": 0.7,
                "anchor_id": "b0001",
                "support_entities": ["Alpha topic"],
            }
        ],
        "edits": {},
        "attempts": [],
        "cost_usd": 0.0,
    }
    citation = {
        "type": "citation",
        "query": "Legacy gap concept",
        "source": SOURCE_QI_GEO,
        "repetition": 1,
        "web_search_calls": 1,
        "target_cited": False,
        "site_cited": False,
        "cited_share": None,
        "cited_share_excluded_citations": 0,
        "citations": [],
        "first_citation_position": None,
    }

    report = build_report(manifest, [qi_geo_record, citation])

    assert "| # | 推定検索意図 | アンカー | 信頼度 |" in report
    assert "| 1 | Legacy gap concept | `b0001` | 0.70 |" in report
    assert "旧形式の診断" in report
    assert "段階 05.5 の `intents` 無し" in report
    assert "QI-GEO 推定検索意図（旧形式の診断）" in report


def test_report_renders_without_records() -> None:
    manifest = {
        "run_id": "r1",
        "started_at": "2026-12-21T00:00:00+00:00",
        "finished_at": "2026-12-21T00:00:01+00:00",
        "url": PAGE_URL,
        "normalized_url": PAGE_URL,
        "target_host": "example.com",
        "model": MODEL,
        "flags": {"live": True, "optimize": True, "heading_baseline": False},
        "qi_geo_mode": "optimize",
        "query_count": 0,
        "repetitions": 1,
        "budget_usd": 0.5,
        "page": None,
        "usage_total": {},
        "cost_usd": None,
        "web_search_cost_usd": None,
        "wall_time_sec": 0.1,
        "error": "ValueError: boom",
    }

    report = build_report(manifest, [])

    assert "中止" in report
    assert "取得できず" in report
    assert "(記録なし)" in report
    assert "(引用なし)" in report
    assert "未実施" in report
