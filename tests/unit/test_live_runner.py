"""Tests for the live citation runner (issue #3).

Every test runs offline: sockets are blocked and the web_search client is a
local fake, so no API key or network access is needed.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live import runner as live_runner_module
from benchmarks.live.queries import QuerySpec
from benchmarks.live.runner import (
    COST_NOTE,
    ConfigError,
    LiveRunnerConfig,
    build_report,
    load_config,
    main,
    parse_config,
    run_live,
)
from benchmarks.metrics.cost import load_pricing
from qigeo.llm import LLMRequestError, Usage, WebCitation, WebSearchAnswer, normalize_url
from qigeo.manifest import sha256_file

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx.yaml"
TARGET_URL = "https://www.thch-vape.shop/guide/substance/cbx"
TARGET_SITE = "https://www.thch-vape.shop"
OTHER_URL = "https://example.com/other"
SNAPSHOT_MODEL = "gpt-5.4-mini-2026-03-17"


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


def _citation(
    url: str = TARGET_URL,
    start_index: int | None = 0,
    end_index: int | None = 10,
    *,
    title: str = "CBX",
) -> WebCitation:
    return WebCitation(
        url=url,
        normalized_url=normalize_url(url),
        title=title,
        start_index=start_index,
        end_index=end_index,
    )


def _answer(
    text: str = "x" * 100,
    citations: list[WebCitation] | tuple[WebCitation, ...] = (),
    *,
    search_queries: list[str] | tuple[str, ...] = (),
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
    reported_model: str = SNAPSHOT_MODEL,
    web_search_calls: int | None = -1,
    web_search_calls_source: str | None = None,
) -> WebSearchAnswer:
    if web_search_calls == -1:
        calls: int | None = len(search_queries)
        source = web_search_calls_source or ("search_queries_proxy" if calls > 0 else "response")
    else:
        calls = web_search_calls
        source = web_search_calls_source or ("response" if calls is not None else None)
    return WebSearchAnswer(
        answer_text=text,
        citations=tuple(citations),
        search_queries=tuple(search_queries),
        usage=Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
        model=reported_model,
        web_search_calls=calls,
        web_search_calls_source=source,
    )


def _write_queries(
    tmp_path: Path,
    entries: list[dict[str, str]] | None = None,
    *,
    name: str = "queries.yaml",
) -> Path:
    document = {
        "target_url": TARGET_URL,
        "target_site": TARGET_SITE,
        "queries": entries or [{"query": "cbx とは", "source": "gsc", "note": "テスト用クエリ"}],
    }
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
        models = {
            "gpt-5.4-mini": {"prompt_per_million": 0.75, "completion_per_million": 4.50},
            SNAPSHOT_MODEL: {"prompt_per_million": 0.75, "completion_per_million": 4.50},
        }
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
    model: str = "gpt-5.4-mini",
    overrides: dict[str, Any] | None = None,
) -> Path:
    document: dict[str, Any] = {
        "model": model,
        "queries_path": str(queries_path or _write_queries(tmp_path)),
        "repetitions": 1,
        "timeout_sec": 180.0,
        "max_attempts": 3,
        "experiments_dir": str(experiments_dir or tmp_path / "experiments"),
        "pricing_path": str(pricing_path or _write_pricing(tmp_path)),
        "llm": {"provider": "openai_web_search"},
    }
    if overrides:
        document.update(overrides)
    path = tmp_path / "live.yaml"
    path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


def _read_records(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


# --- configuration ---------------------------------------------------------


def test_committed_config_loads_without_target_keys() -> None:
    """configs/live-cbx.yaml が読み込め、target_url/site を重複して持たない。"""
    raw = yaml.safe_load(LIVE_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(LIVE_CONFIG_PATH)

    assert isinstance(config, LiveRunnerConfig)
    assert config.model == "gpt-5.4-mini"
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.repetitions == 1
    assert config.timeout_sec == pytest.approx(180.0)
    assert config.max_attempts == 3
    assert config.experiments_dir == "experiments"
    assert config.pricing_path == "configs/pricing.yaml"
    assert config.llm.provider == "openai_web_search"
    json.dumps(config.to_dict())


def test_minimal_config_applies_documented_defaults() -> None:
    """最小設定（model のみ）に既定値が入る。"""
    config = parse_config({"model": "minimal"})

    assert config.model == "minimal"
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.repetitions == 1
    assert config.timeout_sec == pytest.approx(180.0)
    assert config.max_attempts == 3
    assert config.experiments_dir == "experiments"
    assert config.pricing_path == "configs/pricing.yaml"
    assert config.llm.provider == "openai_web_search"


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
        {"model": "m", "queries_path": ""},
        {"model": "m", "repetitions": 0},
        {"model": "m", "repetitions": True},
        {"model": "m", "timeout_sec": 0},
        {"model": "m", "timeout_sec": "slow"},
        {"model": "m", "max_attempts": 0},
        {"model": "m", "experiments_dir": ""},
        {"model": "m", "pricing_path": ""},
        {"model": "m", "llm": "openai_web_search"},
        {"model": "m", "llm": {"provider": "other"}},
        {"model": "m", "llm": {"provider": "openai_web_search", "extra": 1}},
    ],
)
def test_invalid_config_raises_config_error(data: Any) -> None:
    """未知キー・型不正・範囲外は ConfigError（ValueError サブクラス）。"""
    with pytest.raises(ConfigError):
        parse_config(data)


def test_load_config_invalid_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.yaml"
    path.write_text("model: [unclosed\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(path)


def test_load_config_non_mapping_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "list.yaml"
    path.write_text("- item\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="mapping"):
        load_config(path)


# --- records and metrics ---------------------------------------------------


def test_target_cited_records_fields_and_outputs(tmp_path: Path) -> None:
    """対象ページを引用する回答のレコード・manifest・report を検証する。"""
    queries_path = _write_queries(tmp_path)
    config_path = _write_config(tmp_path, queries_path=queries_path)
    answer_text = "0123456789ABCDEFGHIJ"
    citation = _citation(TARGET_URL, start_index=2, end_index=10)
    client = _FakeWebSearchClient(
        [
            _answer(
                answer_text,
                [citation],
                search_queries=["cbx とは", "cbx 安全性"],
                prompt_tokens=100,
                completion_tokens=50,
            )
        ]
    )

    outcome = run_live(config_path, web_search_client=client)

    assert client.calls == [("cbx とは", "gpt-5.4-mini")]
    records = _read_records(outcome.results_path)
    assert len(records) == 1
    record = records[0]
    assert record["query"] == "cbx とは"
    assert record["source"] == "gsc"
    assert record["repetition"] == 1
    assert record["answer_chars"] == 20
    assert record["answer_sha256"] == hashlib.sha256(answer_text.encode("utf-8")).hexdigest()
    assert record["citations"] == [
        {
            "url": TARGET_URL,
            "normalized_url": TARGET_URL,
            "title": "CBX",
            "start_index": 2,
            "end_index": 10,
        }
    ]
    assert record["target_cited"] is True
    assert record["site_cited"] is True
    assert record["first_citation_position"] == 0
    assert record["first_citation_char_index"] == 2
    assert record["cited_share"] == pytest.approx(0.4)
    assert record["cited_chars"] == 8
    assert record["cited_share_excluded_citations"] == 0
    assert record["search_queries"] == ["cbx とは", "cbx 安全性"]
    assert record["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
    }
    assert record["model"] == "gpt-5.4-mini"
    assert record["reported_model"] == SNAPSHOT_MODEL
    assert record["web_search_calls"] == 2
    assert record["web_search_calls_source"] == "search_queries_proxy"
    assert record["web_search_cost_usd"] == pytest.approx(0.02)
    assert record["cost_usd"] == pytest.approx(0.0203)
    assert record["wall_time_sec"] >= 0.0
    assert "answer_text" not in record

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["run_id"] == outcome.run_id == outcome.run_dir.name
    assert manifest["model"] == "gpt-5.4-mini"
    assert manifest["reported_models"] == [SNAPSHOT_MODEL]
    assert manifest["queries_path"] == str(queries_path)
    assert manifest["query_count"] == 1
    assert manifest["repetitions"] == 1
    assert manifest["target_url"] == TARGET_URL
    assert manifest["target_site"] == TARGET_SITE
    assert manifest["config"] == load_config(config_path).to_dict()
    assert manifest["usage_total"] == {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
    }
    assert manifest["web_search_calls"] == 2
    assert manifest["web_search_calls_source"] == "search_queries_proxy"
    assert manifest["web_search_cost_usd"] == pytest.approx(0.02)
    assert manifest["cost_usd"] == pytest.approx(0.0203)
    assert manifest["wall_time_sec"] > 0.0
    assert manifest["uv_lock_sha256"] == sha256_file(REPO_ROOT / "uv.lock")
    assert manifest["git_sha"] is None or len(manifest["git_sha"]) == 40
    assert isinstance(manifest["dirty"], bool)
    assert manifest["python_version"]
    assert manifest["cost_note"] == COST_NOTE
    assert "error" not in manifest
    assert list(outcome.run_dir.glob("*.tmp")) == []

    report = outcome.report_path.read_text(encoding="utf-8")
    assert outcome.run_id in report
    assert TARGET_URL in report
    assert "対象ページ引用率 | 1/1 (100.0%)" in report
    assert "サイト引用率 | 1/1 (100.0%)" in report
    assert "0.4000" in report
    assert "www.thch-vape.shop" in report
    assert COST_NOTE in report
    assert report == build_report(manifest, records)


def test_answer_without_target_citation(tmp_path: Path) -> None:
    """対象引用なしの回答は target_cited/site_cited が false、シェア 0。"""
    config_path = _write_config(tmp_path)
    client = _FakeWebSearchClient(
        [_answer("y" * 50, [_citation(OTHER_URL, start_index=0, end_index=10)])]
    )

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["target_cited"] is False
    assert record["site_cited"] is False
    assert record["first_citation_position"] is None
    assert record["first_citation_char_index"] is None
    assert record["cited_share"] == 0.0
    assert record["cited_chars"] == 0
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "対象ページ引用率 | 0/1 (0.0%)" in report
    assert "example.com" in report


def test_site_cited_without_target_page(tmp_path: Path) -> None:
    """対象サイトの別ページだけ引用された場合は site_cited のみ true。"""
    config_path = _write_config(tmp_path)
    other_page = f"{TARGET_SITE}/guide/other"
    client = _FakeWebSearchClient([_answer("z" * 40, [_citation(other_page, end_index=20)])])

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["target_cited"] is False
    assert record["site_cited"] is True
    assert record["first_citation_position"] is None
    assert record["first_citation_char_index"] is None
    assert record["cited_share"] == 0.0


def test_citation_url_tracking_params_are_normalized_before_comparison(tmp_path: Path) -> None:
    """トラッキングパラメータ付きの引用 URL は正規化後に一致する。"""
    config_path = _write_config(tmp_path)
    tracked = f"{TARGET_URL}?utm_source=openai#faq"
    citation = _citation(tracked, start_index=1, end_index=5)
    assert citation.url == tracked
    assert citation.normalized_url == TARGET_URL
    client = _FakeWebSearchClient([_answer("a" * 20, [citation])])

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["citations"][0]["url"] == tracked
    assert record["citations"][0]["normalized_url"] == TARGET_URL
    assert record["target_cited"] is True


def test_first_citation_position_and_char_index_ignore_non_target_citations(
    tmp_path: Path,
) -> None:
    """位置は引用一覧の順序、文字位置は対象引用の最小 start_index で記録する。"""
    config_path = _write_config(tmp_path)
    citations = [
        _citation(OTHER_URL, start_index=0, end_index=5),
        _citation(TARGET_URL, start_index=20, end_index=30),
        _citation(TARGET_URL, start_index=10, end_index=15),
    ]
    client = _FakeWebSearchClient([_answer("p" * 100, citations)])

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["target_cited"] is True
    assert record["first_citation_position"] == 1
    assert record["first_citation_char_index"] == 10
    assert record["cited_chars"] == 15
    assert record["cited_share"] == pytest.approx(0.15)


def test_cited_share_unions_overlaps_clips_and_excludes_missing_offsets(tmp_path: Path) -> None:
    """重複区間をまとめ、回答長で切り、オフセット欠損は除外して記録する。"""
    config_path = _write_config(tmp_path)
    citations = [
        _citation(TARGET_URL, start_index=0, end_index=10),
        _citation(TARGET_URL, start_index=5, end_index=20),
        _citation(TARGET_URL, start_index=90, end_index=150),
        _citation(TARGET_URL, start_index=None, end_index=None),
    ]
    client = _FakeWebSearchClient([_answer("b" * 100, citations)])

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["cited_chars"] == 30
    assert record["cited_share"] == pytest.approx(0.3)
    assert record["cited_share_excluded_citations"] == 1
    assert record["first_citation_position"] == 0
    assert record["first_citation_char_index"] == 0
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "除外 1 件" in report


def test_multiple_queries_and_repetitions_aggregate(tmp_path: Path) -> None:
    """複数クエリ・反復の順序と集計（引用率・シェア平均・ドメイン分布）を検証する。"""
    queries_path = _write_queries(
        tmp_path,
        [
            {"query": "cbx とは", "source": "gsc", "note": "A"},
            {"query": "cbx 安全性", "source": "article", "note": "B"},
        ],
    )
    config_path = _write_config(tmp_path, queries_path=queries_path, overrides={"repetitions": 2})
    other_page = f"{TARGET_SITE}/guide/other"
    client = _FakeWebSearchClient(
        [
            _answer(
                "c" * 100,
                [_citation(TARGET_URL, 0, 10), _citation(OTHER_URL, 20, 30)],
                search_queries=["q1", "q2"],
            ),
            _answer(
                "d" * 100,
                [_citation(OTHER_URL, 0, 10)],
                search_queries=["q3"],
            ),
            _answer(
                "e" * 100,
                [_citation(other_page, 0, 10)],
                search_queries=["q4"],
            ),
            _answer("f" * 100),
        ]
    )

    outcome = run_live(config_path, web_search_client=client)

    assert [(query, model) for query, model in client.calls] == [
        ("cbx とは", "gpt-5.4-mini"),
        ("cbx とは", "gpt-5.4-mini"),
        ("cbx 安全性", "gpt-5.4-mini"),
        ("cbx 安全性", "gpt-5.4-mini"),
    ]
    records = _read_records(outcome.results_path)
    assert [(r["query"], r["repetition"]) for r in records] == [
        ("cbx とは", 1),
        ("cbx とは", 2),
        ("cbx 安全性", 1),
        ("cbx 安全性", 2),
    ]
    assert records[0]["cited_share"] == pytest.approx(0.1)
    assert records[2]["site_cited"] is True
    assert records[2]["target_cited"] is False
    assert records[3]["citations"] == []
    assert all(record["cited_share"] is not None for record in records)

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_count"] == 2
    assert manifest["repetitions"] == 2

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "対象ページ引用率 | 1/4 (25.0%)" in report
    assert "サイト引用率 | 2/4 (50.0%)" in report
    assert "引用シェア平均 | 0.0250（算出対象 4 回答）" in report
    assert "検索クエリ数平均 | 1.00" in report
    assert "| 1 | `cbx とは` | gsc | 1/2 (50.0%) | 1/2 (50.0%) |" in report
    assert "| `cbx 安全性` | article | 0/2 (0.0%) | 1/2 (50.0%) |" in report
    assert "| 0/- |" in report
    assert "| example.com | 2 |" in report
    assert "| www.thch-vape.shop | 2 |" in report


def test_injected_queries_override_query_set(tmp_path: Path) -> None:
    """queries 注入時はその一覧を使い、target_url/site は YAML から読む。"""
    config_path = _write_config(tmp_path)
    injected = [
        QuerySpec(query="q1", source="gsc", note="n1"),
        QuerySpec(query="q2", source="article", note="n2"),
    ]
    client = _FakeWebSearchClient([_answer(), _answer()])

    outcome = run_live(config_path, web_search_client=client, queries=injected)

    assert [query for query, _ in client.calls] == ["q1", "q2"]
    records = _read_records(outcome.results_path)
    assert [record["query"] for record in records] == ["q1", "q2"]
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["query_count"] == 2
    assert manifest["target_url"] == TARGET_URL


def test_empty_injected_queries_fails_before_creating_run_dir(tmp_path: Path) -> None:
    """注入クエリが空なら実行ディレクトリを作らず ConfigError。"""
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(tmp_path, experiments_dir=experiments_dir)
    client = _FakeWebSearchClient([])

    with pytest.raises(ConfigError, match="at least one query"):
        run_live(config_path, web_search_client=client, queries=[])

    assert not experiments_dir.exists()


# --- failures and pricing --------------------------------------------------


def test_mid_run_failure_records_error_in_manifest_and_keeps_partial_results(
    tmp_path: Path,
) -> None:
    """途中失敗時は manifest に error を残し、部分的な results を保持する。"""
    queries_path = _write_queries(
        tmp_path,
        [
            {"query": "cbx とは", "source": "gsc", "note": "A"},
            {"query": "cbx 安全性", "source": "article", "note": "B"},
        ],
    )
    config_path = _write_config(tmp_path, queries_path=queries_path)
    client = _FakeWebSearchClient([_answer("g" * 20, [_citation()]), LLMRequestError("boom")])

    with pytest.raises(LLMRequestError, match="boom"):
        run_live(config_path, web_search_client=client)

    run_dirs = list((tmp_path / "experiments").iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    manifest_path = run_dir / "live_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["error"] == "LLMRequestError: boom"
    assert manifest["usage_total"] == {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
    }
    assert manifest["cost_usd"] == pytest.approx(0.0003)
    assert manifest["reported_models"] == [SNAPSHOT_MODEL]
    assert manifest["wall_time_sec"] > 0.0

    records = _read_records(run_dir / "live_results.jsonl")
    assert len(records) == 1
    assert records[0]["query"] == "cbx とは"
    assert not (run_dir / "report.md").exists()


def test_unregistered_model_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """pricing 未登録モデルは cost_usd=null と警告になる。"""
    pricing_path = _write_pricing(
        tmp_path, {"other-model": {"prompt_per_million": 1.0, "completion_per_million": 2.0}}
    )
    config_path = _write_config(tmp_path, pricing_path=pricing_path)
    client = _FakeWebSearchClient([_answer()])

    with pytest.warns(UserWarning, match="no pricing entry"):
        outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["cost_usd"] is None
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["cost_usd"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "null（単価未登録）" in report


def test_build_report_handles_empty_records() -> None:
    """記録が空でも report が生成できる。"""
    manifest = {
        "run_id": "r1",
        "started_at": "2026-12-20T00:00:00+00:00",
        "finished_at": "2026-12-20T00:00:01+00:00",
        "target_url": TARGET_URL,
        "target_site": TARGET_SITE,
        "model": "m",
        "reported_models": [],
        "query_count": 0,
        "repetitions": 1,
        "usage_total": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "cost_usd": 0.0,
        "wall_time_sec": 0.1,
    }

    report = build_report(manifest, [])

    assert "(記録なし)" in report
    assert "(なし)" in report
    assert "対象ページ引用率 | 0/0 (n/a)" in report
    assert "(引用なし)" in report


# --- CLI -------------------------------------------------------------------


def test_cli_config_option_runs_with_injected_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI --config が設定を読み、クライアントを生成して実行する。"""
    config_path = _write_config(tmp_path)
    fake_client = _FakeWebSearchClient([_answer()])
    captured: dict[str, Any] = {}

    def fake_openai_client(**kwargs: Any) -> _FakeWebSearchClient:
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr(live_runner_module, "OpenAIWebSearchClient", fake_openai_client)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    returncode = main(["--config", str(config_path)])

    output = capsys.readouterr().out
    assert returncode == 0
    match = re.search(r"run_id=(\S+)", output)
    assert match is not None, output
    run_dir = tmp_path / "experiments" / match.group(1)
    assert (run_dir / "live_manifest.json").is_file()
    assert (run_dir / "live_results.jsonl").is_file()
    assert (run_dir / "report.md").is_file()
    assert captured == {"timeout": 180.0, "max_attempts": 3}
    assert fake_client.calls == [("cbx とは", "gpt-5.4-mini")]


def test_cli_dry_run_does_not_call_api_or_create_experiments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run は設定とクエリを検証し、API を呼ばず成果物も作らない。"""
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(tmp_path, experiments_dir=experiments_dir)

    def fail_client(**kwargs: Any) -> Any:
        raise AssertionError("dry-run must not create a client")

    monkeypatch.setattr(live_runner_module, "OpenAIWebSearchClient", fail_client)

    returncode = main(["--config", str(config_path), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert "model=gpt-5.4-mini" in output
    assert "queries=1" in output
    assert "planned_answers=1" in output
    assert f"target_url={TARGET_URL}" in output
    assert not experiments_dir.exists()


def test_cli_missing_config_reports_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """存在しない設定ファイルはエラーメッセージと終了コード 1。"""
    returncode = main(["--config", str(tmp_path / "missing.yaml")])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "live runner error" in captured.err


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
    manifest = json.loads((run_dirs[0] / "live_manifest.json").read_text(encoding="utf-8"))
    assert "MissingApiKeyError" in manifest["error"]
    assert manifest["usage_total"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    assert manifest["cost_usd"] == 0.0


def test_pricing_table_used_for_cost_matches_config_path(tmp_path: Path) -> None:
    """pricing_path の単価表が費用計算に使われる。"""
    pricing_path = _write_pricing(
        tmp_path,
        {
            "gpt-5.4-mini": {"prompt_per_million": 1.0, "completion_per_million": 2.0},
            SNAPSHOT_MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0},
        },
    )
    config_path = _write_config(tmp_path, pricing_path=pricing_path)
    client = _FakeWebSearchClient([_answer(prompt_tokens=1_000_000, completion_tokens=0)])

    outcome = run_live(config_path, web_search_client=client)

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["cost_usd"] == pytest.approx(1.0)
    assert load_pricing(pricing_path).lookup(SNAPSHOT_MODEL) is not None


def test_unknown_web_search_calls_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """web_search 回数不明は cost_usd=null と警告になる。"""
    config_path = _write_config(tmp_path)
    client = _FakeWebSearchClient(
        [
            _answer(
                search_queries=(),
                web_search_calls=None,
                web_search_calls_source=None,
            )
        ]
    )

    with pytest.warns(UserWarning, match="web_search_calls is unknown"):
        outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["web_search_calls"] is None
    assert record["web_search_calls_source"] is None
    assert record["web_search_cost_usd"] is None
    assert record["cost_usd"] is None
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["web_search_calls"] is None
    assert manifest["web_search_cost_usd"] is None
    assert manifest["cost_usd"] is None
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "unknown" in report


def test_missing_web_search_rate_yields_null_cost_and_warning(tmp_path: Path) -> None:
    """web_search 単価未登録は cost_usd=null と警告になる。"""
    pricing_path = _write_pricing(tmp_path, web_search_per_1000_calls_usd=None)
    config_path = _write_config(tmp_path, pricing_path=pricing_path)
    client = _FakeWebSearchClient([_answer(search_queries=["cbx とは", "cbx 安全性"])])

    with pytest.warns(UserWarning, match="no web_search per-call price"):
        outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["web_search_calls"] == 2
    assert record["web_search_cost_usd"] is None
    assert record["cost_usd"] is None
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["web_search_calls"] == 2
    assert manifest["web_search_cost_usd"] is None
    assert manifest["cost_usd"] is None


def test_missing_web_search_calls_falls_back_to_search_queries_proxy(tmp_path: Path) -> None:
    """回答に回数が無くても search_queries があれば代理値を使う。"""
    config_path = _write_config(tmp_path)
    client = _FakeWebSearchClient(
        [
            _answer(
                search_queries=["cbx とは", "cbx 安全性"],
                web_search_calls=None,
                web_search_calls_source=None,
            )
        ]
    )

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["web_search_calls"] == 2
    assert record["web_search_calls_source"] == "search_queries_proxy"
    assert record["web_search_cost_usd"] == pytest.approx(0.02)
    assert record["cost_usd"] == pytest.approx(0.0203)


def test_model_web_search_rate_override_is_used(tmp_path: Path) -> None:
    """モデル別 web_search 単価の上書きが使われる。"""
    pricing_path = _write_pricing(
        tmp_path,
        {
            "gpt-5.4-mini": {"prompt_per_million": 0.75, "completion_per_million": 4.5},
            SNAPSHOT_MODEL: {
                "prompt_per_million": 0.75,
                "completion_per_million": 4.5,
                "web_search_per_1000_calls_usd": 25.0,
            },
        },
        web_search_per_1000_calls_usd=10.0,
    )
    config_path = _write_config(tmp_path, pricing_path=pricing_path)
    client = _FakeWebSearchClient([_answer(search_queries=["a", "b"], web_search_calls=2)])

    outcome = run_live(config_path, web_search_client=client)

    record = _read_records(outcome.results_path)[0]
    assert record["web_search_cost_usd"] == pytest.approx(0.05)
    assert record["cost_usd"] == pytest.approx(0.0003 + 0.05)
