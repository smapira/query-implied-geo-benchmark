"""Tests for the shared ``qi_geo:`` runner integration (issue #11).

Every test runs offline with sockets blocked and uses synthetic articles,
queries and BenchItems only.
"""

from __future__ import annotations

import hashlib
import json
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.datasets import geobench
from benchmarks.datasets.geobench import DEFAULT_REVISION, BenchItem, Source
from benchmarks.live.article import Article
from benchmarks.live.pool_runner import run_pool_benchmark
from benchmarks.qi_geo_config import (
    QiGeoSection,
    QiGeoSectionError,
    create_optimizers,
    parse_qi_geo_section,
)
from benchmarks.runner import main as runner_main
from benchmarks.runner import parse_config as parse_runner_config
from benchmarks.runner import run_benchmark
from qigeo.llm import (
    FakeLLMClient,
    LLMResponse,
    Usage,
    WebCitation,
    WebSearchAnswer,
    normalize_url,
)
from qigeo.optimizers import QiGeoOptimizer

TARGET_URL = "https://www.thch-vape.shop/guide/substance/cbx"
TARGET_SITE = "https://www.thch-vape.shop"
COMP_URL = "https://example.com/a"
MODEL = "test-model"
SECRET_QUERY = "synthetic secret evaluation query q4"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _RecordingLLM:
    provider = "recording"

    def __init__(self, handler: Any) -> None:
        self._handler = handler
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
        texts = self._handler(prompt, system, n)
        return LLMResponse(
            texts=texts,
            usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model=model,
            provider=self.provider,
        )


def _non_json_handler(prompt: str, system: str | None, n: int) -> tuple[str, ...]:
    del system
    if "### Source" in prompt:
        return tuple(f"Synthetic answer {index} [1]." for index in range(n))
    return ("not json",)


# --- shared qi_geo section and factory -----------------------------------


def test_parse_qi_geo_section_defaults_and_values() -> None:
    """省略時は既定値、指定時は検証して QiGeoSection になる。"""
    default = parse_qi_geo_section(None)
    assert default.config.max_gaps == 5
    assert default.diagnostics is True
    assert default.to_dict()["diagnostics"] is True

    parsed = parse_qi_geo_section({"max_gaps": 3, "diagnostics": False})
    assert isinstance(parsed, QiGeoSection)
    assert parsed.config.max_gaps == 3
    assert parsed.diagnostics is False

    for bad in ("x", {"unknown": 1}, {"max_gaps": 0}, {"max_intents": 0}, {"diagnostics": "yes"}):
        with pytest.raises(QiGeoSectionError):
            parse_qi_geo_section(bad)


def test_create_optimizers_passes_config_and_diagnostics_only_to_qi_geo(tmp_path: Path) -> None:
    """qi_geo だけに config と diagnostics_dir を渡し、他は既存の形のまま。"""
    section = parse_qi_geo_section({"max_gaps": 2, "diagnostics": True})
    optimizers = create_optimizers(
        ("identity", "qi_geo", "generic_llm"),
        llm=FakeLLMClient(),
        qi_geo=section,
        diagnostics_dir=tmp_path,
    )

    assert set(optimizers) == {"identity", "qi_geo", "generic_llm"}
    qi_geo = optimizers["qi_geo"]
    assert isinstance(qi_geo, QiGeoOptimizer)
    assert qi_geo.config.max_gaps == 2
    assert qi_geo.diagnostics_dir == tmp_path
    assert optimizers["identity"].name == "identity"

    disabled = create_optimizers(
        ("qi_geo",),
        llm=FakeLLMClient(),
        qi_geo=parse_qi_geo_section({"diagnostics": False}),
        diagnostics_dir=tmp_path,
    )
    disabled_qi_geo = disabled["qi_geo"]
    assert isinstance(disabled_qi_geo, QiGeoOptimizer)
    assert disabled_qi_geo.diagnostics_dir is None


# --- benchmarks/runner.py -------------------------------------------------


def _make_item() -> BenchItem:
    sources = tuple(
        Source(
            url=f"https://example.invalid/source/{index}",
            raw_text=f"Synthetic raw {index}",
            cleaned_text=f"Synthetic document {index}. It has two synthetic sentences.",
        )
        for index in range(2)
    )
    return BenchItem(
        item_id="test:0",
        query=SECRET_QUERY,
        tags=("synthetic-tag",),
        sources=sources,
        target_index=1,
        dataset_revision=DEFAULT_REVISION,
    )


def _write_runner_config(
    tmp_path: Path,
    *,
    optimizers: list[str],
    qi_geo: dict[str, Any] | None = None,
) -> Path:
    data: dict[str, Any] = {
        "dataset": {"split": "test", "revision": DEFAULT_REVISION, "limit": 1, "seed": 7},
        "llm": {"provider": "fake"},
        "model": MODEL,
        "temperature": 0.0,
        "n": 1,
        "max_tokens": 64,
        "optimizers": optimizers,
        "cache": {"enabled": False, "path": None},
        "pricing_path": str(tmp_path / "pricing.yaml"),
        "experiments_dir": str(tmp_path / "experiments"),
    }
    if qi_geo is not None:
        data["qi_geo"] = qi_geo
    (tmp_path / "pricing.yaml").write_text(
        yaml.safe_dump(
            {"models": {MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0}}}
        ),
        encoding="utf-8",
    )
    path = tmp_path / "runner.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_runner_with_qi_geo_writes_diagnostics_under_run_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """runner.py は qi_geo に設定を渡し、experiments/<run_id>/qi_geo に診断を書く。"""
    item = _make_item()
    monkeypatch.setattr(geobench, "load_geobench", lambda **kwargs: [item])
    config_path = _write_runner_config(
        tmp_path,
        optimizers=["identity", "qi_geo"],
        qi_geo={"chunk_chars": 64, "chunk_overlap_chars": 8, "max_gaps": 2},
    )
    llm = _RecordingLLM(_non_json_handler)

    outcome = run_benchmark(config_path, llm=llm)

    diagnostics_file = outcome.run_dir / "qi_geo" / "test_0_source_1.json"
    assert diagnostics_file.is_file()
    data = json.loads(diagnostics_file.read_text(encoding="utf-8"))
    assert data["config"]["max_gaps"] == 2
    assert data["source_id"] == "test:0:source:1"
    assert "llm_usage" in data
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["config"]["qi_geo"]["max_gaps"] == 2
    assert manifest["config"]["qi_geo"]["diagnostics"] is True
    optimizer_calls = [call for call in llm.calls if "### Source" not in call["prompt"]]
    assert optimizer_calls
    assert all(SECRET_QUERY not in call["prompt"] for call in optimizer_calls)


def test_runner_without_qi_geo_or_diagnostics_disabled_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """qi_geo を含まない場合や diagnostics: false では qi_geo ディレクトリを作らない。"""
    monkeypatch.setattr(geobench, "load_geobench", lambda **kwargs: [_make_item()])
    no_qi_geo = _write_runner_config(tmp_path, optimizers=["identity"])
    first = run_benchmark(no_qi_geo, llm=FakeLLMClient())
    assert not (first.run_dir / "qi_geo").exists()

    disabled = _write_runner_config(
        tmp_path, optimizers=["identity", "qi_geo"], qi_geo={"diagnostics": False}
    )
    second = run_benchmark(disabled, llm=FakeLLMClient())
    assert not (second.run_dir / "qi_geo").exists()


def test_runner_cli_dry_run_validates_qi_geo_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """runner.py --dry-run は qi_geo を含む設定を検証し、実行しない。"""
    config_path = _write_runner_config(
        tmp_path, optimizers=["identity", "qi_geo"], qi_geo={"max_gaps": 3, "diagnostics": False}
    )

    returncode = runner_main(["--config", str(config_path), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert "optimizers=identity,qi_geo" in output
    assert "qi_geo_max_gaps=3" in output
    assert "qi_geo_diagnostics=false" in output
    assert not (tmp_path / "experiments").exists()


def test_runner_config_rejects_unknown_qi_geo_key() -> None:
    """runner の qi_geo 未知キーは ConfigError になる。"""
    with pytest.raises(ValueError, match="qi_geo"):
        parse_runner_config({"model": "m", "qi_geo": {"unknown": 1}})


# --- benchmarks/live/pool_runner.py ---------------------------------------


def _article(url: str, body: str) -> Article:
    return Article(
        url=url,
        title="synthetic title",
        h1="synthetic title",
        body_text=body,
        sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        updated_at=None,
        fetched_at=datetime(2026, 12, 21, tzinfo=UTC),
        jsonld_types=(),
        headings=("Synthetic heading",),
        faq_questions=("Synthetic question?",),
    )


class _FakeWebSearch:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def answer(self, query: str, *, model: str) -> Any:
        self.calls.append((query, model))
        citation = WebCitation(
            url=COMP_URL,
            normalized_url=normalize_url(COMP_URL),
            title="comp",
            start_index=0,
            end_index=5,
        )
        return WebSearchAnswer(
            answer_text="search answer",
            citations=(citation,),
            search_queries=(query,),
            usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model=model,
            web_search_calls=1,
            web_search_calls_source="search_queries_proxy",
        )


def test_pool_runner_with_qi_geo_writes_diagnostics_and_keeps_queries_out(
    tmp_path: Path,
) -> None:
    """pool_runner.py は qi_geo を設定付きで実行し、診断を run_dir に書く。"""
    queries_path = tmp_path / "queries.yaml"
    queries_path.write_text(
        yaml.safe_dump(
            {
                "target_url": TARGET_URL,
                "target_site": TARGET_SITE,
                "queries": [{"query": SECRET_QUERY, "source": "gsc", "note": "n"}],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    pricing_path = tmp_path / "pricing.yaml"
    pricing_path.write_text(
        yaml.safe_dump(
            {
                "models": {MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0}},
                "web_search_per_1000_calls_usd": 10.0,
            }
        ),
        encoding="utf-8",
    )
    config_path = tmp_path / "pool.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "model": MODEL,
                "temperature": 0.0,
                "n": 1,
                "max_tokens": 64,
                "queries_path": str(queries_path),
                "optimizers": ["identity", "qi_geo"],
                "qi_geo": {"chunk_chars": 64, "chunk_overlap_chars": 8, "max_gaps": 2},
                "pool": {"max_competitors": 1, "max_chars": 6000, "fetch_timeout_sec": 30.0},
                "llm": {"provider": "openai_compatible"},
                "web_search": {"provider": "openai_web_search"},
                "cache": {"enabled": False, "path": None},
                "pricing_path": str(pricing_path),
                "experiments_dir": str(tmp_path / "experiments"),
                "budget_usd": 10.0,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    pages = {
        TARGET_URL: _article(TARGET_URL, "Synthetic target body sentence one. Two."),
        COMP_URL: _article(COMP_URL, "Synthetic competitor body sentence."),
    }
    llm = _RecordingLLM(_non_json_handler)

    outcome = run_pool_benchmark(
        config_path,
        web_search_client=_FakeWebSearch(),
        llm=llm,
        fetcher=lambda url: pages[url],
    )

    diagnostics_file = outcome.run_dir / "qi_geo" / "live-cbx_target_source_0.json"
    assert diagnostics_file.is_file()
    assert outcome.manifest["config"]["qi_geo"]["max_gaps"] == 2
    assert "qi_geo" in outcome.manifest["config"]["optimizers"]
    optimizer_calls = [call for call in llm.calls if "### Source" not in call["prompt"]]
    assert optimizer_calls
    assert all(SECRET_QUERY not in call["prompt"] for call in optimizer_calls)
