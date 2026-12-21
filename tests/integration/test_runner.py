"""End-to-end integration tests for benchmarks/runner.py (E17: T3-4, T4-7, T4-9).

Every test runs offline with sockets blocked, injects synthetic BenchItems by
monkeypatching ``benchmarks.datasets.geobench.load_geobench``, and writes all
run output under ``tmp_path``.
"""

from __future__ import annotations

import json
import socket
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks import runner as runner_module
from benchmarks.datasets import geobench
from benchmarks.datasets.geobench import DEFAULT_REVISION, BenchItem, Source
from benchmarks.runner import BudgetExceededError, load_config, run_benchmark
from qigeo.adapters.upstream_prompts import GEVAL_PROMPT_NAMES
from qigeo.llm import FakeLLMClient, LLMResponse, Usage
from qigeo.manifest import MANIFEST_FIELDS, UPSTREAM_COMMIT, sha256_file

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_PRICING = REPO_ROOT / "configs" / "pricing.yaml"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_item(
    item_id: str = "test:0",
    *,
    target_index: int = 2,
    source_count: int = 4,
) -> BenchItem:
    sources = tuple(
        Source(
            url=f"https://example.invalid/{item_id}/source/{index}",
            raw_text=f"Synthetic raw text {item_id} {index}",
            cleaned_text=(
                f"Synthetic document {item_id} source {index}. It contains two synthetic sentences."
            ),
        )
        for index in range(source_count)
    )
    return BenchItem(
        item_id=item_id,
        query=f"synthetic evaluation query for {item_id}",
        tags=("synthetic-tag",),
        sources=sources,
        target_index=target_index,
        dataset_revision=DEFAULT_REVISION,
    )


def _install_dataset(
    monkeypatch: pytest.MonkeyPatch,
    items: list[BenchItem],
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_load_geobench(
        split: str = "test",
        revision: str = DEFAULT_REVISION,
        limit: int | None = None,
        seed: int | None = None,
    ) -> list[BenchItem]:
        calls.append({"split": split, "revision": revision, "limit": limit, "seed": seed})
        return list(items)

    monkeypatch.setattr(geobench, "load_geobench", fake_load_geobench)
    return calls


def _write_config(
    tmp_path: Path,
    *,
    experiments_dir: Path,
    optimizers: tuple[str, ...] = ("identity",),
    model: str = "test-model",
    pricing_path: Path = REPO_PRICING,
    cache_enabled: bool = False,
    limit: int = 1,
    seed: int = 7,
    n: int = 2,
    subjective_enabled: bool = False,
    subjective_max_items: int | None = None,
    budget_usd: float | None = None,
) -> Path:
    subjective: dict[str, Any] = {"enabled": subjective_enabled, "scoring": "parse"}
    if subjective_max_items is not None:
        subjective["max_items"] = subjective_max_items
    data: dict[str, Any] = {
        "dataset": {
            "split": "test",
            "revision": DEFAULT_REVISION,
            "limit": limit,
            "seed": seed,
        },
        "llm": {"provider": "fake"},
        "model": model,
        "temperature": 0.7,
        "n": n,
        "max_tokens": 128,
        "optimizers": list(optimizers),
        "metrics": {
            "objective_mode": "paper",
            "pos_index_base": 0,
            "word_count_definition": "all_tokens",
        },
        "subjective": subjective,
        "cache": {"enabled": cache_enabled, "path": None},
        "pricing_path": str(pricing_path),
        "experiments_dir": str(experiments_dir),
    }
    if budget_usd is not None:
        data["budget_usd"] = budget_usd
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return config_path


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _write_pricing(tmp_path: Path, models: dict[str, dict[str, float]] | None = None) -> Path:
    path = tmp_path / "pricing.yaml"
    path.write_text(yaml.safe_dump({"models": models or {}}), encoding="utf-8")
    return path


class _MeteredLLMClient:
    """Deterministic local client with configurable nonzero token usage."""

    provider = "test_provider"

    def __init__(
        self,
        *,
        prompt_tokens: int = 1000,
        completion_tokens: int = 500,
        texts: tuple[str, ...] | None = None,
    ) -> None:
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self._texts = texts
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
        if self._texts is None:
            texts = tuple(f"Synthetic answer {index + 1} [3]." for index in range(n))
        else:
            texts = tuple(self._texts[:n])
        return LLMResponse(
            texts=texts,
            usage=Usage(
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
                total_tokens=self.prompt_tokens + self.completion_tokens,
            ),
            model=model,
            provider=self.provider,
        )


class _SubjectiveTestLLMClient:
    """Local deterministic client for G-Eval integration tests."""

    provider = "test_provider"

    def __init__(self) -> None:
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
        if "### Source" in prompt:
            suffix = " fine" if "OPTIMIZED" in prompt else ""
            texts = tuple(f"Synthetic answer [3]{suffix}." for _ in range(n))
        elif "Evaluation Form" in prompt or "Evaluation Criteria" in prompt:
            texts = ("5" if "fine" in prompt else "4",)
        else:
            texts = ("```\nOPTIMIZED synthetic document.\n```",)
        return LLMResponse(
            texts=texts,
            usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model=model,
            provider=self.provider,
        )


class _FailingLLMClient(FakeLLMClient):
    """Fake client that raises on a configured completion call number."""

    def __init__(self, fail_on_call: int) -> None:
        self.fail_on_call = fail_on_call
        self.calls = 0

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
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise RuntimeError("simulated runner failure")
        return super().complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def test_runner_end_to_end_fake_llm_manifest_and_all_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T3-4/T4-7: Fake LLM で 1 item を端から端まで実行し手順 1〜8 を保存する。"""
    item = _make_item()
    calls = _install_dataset(monkeypatch, [item])
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity", "original_geo_statistics_addition"),
        cache_enabled=True,
        limit=1,
        seed=7,
        n=2,
    )

    outcome = run_benchmark(config_path, llm=FakeLLMClient())

    assert calls == [
        {
            "split": "test",
            "revision": DEFAULT_REVISION,
            "limit": 1,
            "seed": 7,
        }
    ]
    assert outcome.run_dir == tmp_path / "experiments" / outcome.run_id
    assert outcome.results_path == outcome.run_dir / "results.jsonl"
    assert outcome.manifest_path == outcome.run_dir / "manifest.json"
    assert outcome.manifest_path.is_file()
    assert outcome.results_path.is_file()

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert set(manifest) == set(MANIFEST_FIELDS)
    assert "error" not in manifest
    assert manifest["run_id"] == outcome.run_id
    assert manifest["started_at"] and manifest["finished_at"]
    started = datetime.fromisoformat(manifest["started_at"])
    finished = datetime.fromisoformat(manifest["finished_at"])
    assert finished >= started
    assert manifest["git_sha"] is None or len(manifest["git_sha"]) == 40
    assert isinstance(manifest["dirty"], bool)
    assert manifest["python_version"]
    assert manifest["uv_lock_sha256"] == sha256_file(REPO_ROOT / "uv.lock")
    assert manifest["upstream_commit"] == UPSTREAM_COMMIT
    assert manifest["dataset_id"] == geobench.DATASET_ID
    assert manifest["dataset_revision"] == DEFAULT_REVISION
    assert manifest["config"] == load_config(config_path).to_dict()
    assert manifest["model"] == "test-model"
    assert manifest["temperature"] == pytest.approx(0.7)
    assert manifest["n"] == 2
    assert manifest["seed"] == 7
    assert manifest["usage_total"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    assert manifest["cost_usd"] == 0.0
    assert manifest["wall_time_sec"] > 0.0

    cache_file = tmp_path / "experiments" / ".cache" / "llm_cache.jsonl"
    assert cache_file.is_file()

    records = _read_jsonl(outcome.results_path)
    assert records
    types_by_step: dict[int, set[str]] = defaultdict(set)
    for record in records:
        assert "type" in record
        types_by_step[record["step"]].add(record["type"])
    assert set(types_by_step) == {1, 2, 3, 4, 5, 6, 7, 8}
    assert types_by_step[1] == {"dataset"}
    assert types_by_step[2] == {"baseline_answers"}
    assert types_by_step[3] == {"optimized_document"}
    assert types_by_step[4] == {"optimized_answers"}
    assert types_by_step[5] == {"citations"}
    assert types_by_step[6] == {"evaluation"}
    assert types_by_step[7] == {"comparison", "derived_metrics"}
    assert types_by_step[8] == {"summary"}

    comparisons = [record for record in records if record["type"] == "comparison"]
    assert {(record["item_id"], record["optimizer"]) for record in comparisons} == {
        ("test:0", "identity"),
        ("test:0", "original_geo_statistics_addition"),
    }
    for record in comparisons:
        assert record["cost_usd"] == 0.0
        assert record["baseline_cost_usd"] == 0.0
        assert record["usage"] == {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        assert record["wall_time_sec"] > 0.0
        assert set(record["baseline"]) == {
            "citation_rate",
            "word_count_impression",
            "pawc",
        }
        assert set(record["optimized"]) == set(record["baseline"])
        assert set(record["delta"]) == {
            "citation_rate",
            "word_count_impression",
            "pawc",
        }

    derived = [record for record in records if record["type"] == "derived_metrics"]
    assert len(derived) == 2 * 3
    for record in derived:
        assert set(record["values"]) == {
            "mean_gain",
            "win_tie_rate",
            "worst_case_performance",
            "downside_risk",
        }
        assert record["item_count"] == 1
    identity_citation = next(
        record
        for record in derived
        if record["optimizer"] == "identity" and record["metric"] == "citation_rate"
    )
    assert identity_citation["values"] == {
        "mean_gain": 0.0,
        "win_tie_rate": 1.0,
        "worst_case_performance": 0.0,
        "downside_risk": 0.0,
    }

    summary = records[-1]
    assert summary["type"] == "summary"
    assert summary["step"] == 8
    assert summary["run_id"] == outcome.run_id
    assert summary["item_count"] == 1
    assert summary["optimizers"] == ["identity", "original_geo_statistics_addition"]
    assert summary["usage_total"] == manifest["usage_total"]
    assert summary["cost_usd"] == 0.0
    assert summary["wall_time_sec"] > 0.0


def test_runner_load_geobench_seam_can_be_monkeypatched_on_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """load_geobench は runner モジュール上でも差し替え可能な継ぎ目を持つ。"""
    item = _make_item()
    calls: list[dict[str, Any]] = []

    def fake_load_geobench(
        *, split: str, revision: str, limit: int | None, seed: int | None
    ) -> list[BenchItem]:
        calls.append({"split": split, "revision": revision, "limit": limit, "seed": seed})
        return [item]

    monkeypatch.setattr(runner_module, "load_geobench", fake_load_geobench)
    config_path = _write_config(tmp_path, experiments_dir=tmp_path / "experiments", n=1)

    outcome = run_benchmark(config_path, llm=FakeLLMClient())

    assert calls == [{"split": "test", "revision": DEFAULT_REVISION, "limit": 1, "seed": 7}]
    assert outcome.manifest_path.is_file()
    assert outcome.results_path.is_file()


def test_runner_manifest_reflects_dirty_and_clean_git_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T3-4: 未コミット変更ありで dirty=true、初回コミット前は git_sha=null。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(tmp_path, experiments_dir=experiments_dir, n=1)

    initial = run_benchmark(config_path, llm=FakeLLMClient(), repo_root=repo)
    initial_manifest = json.loads(initial.manifest_path.read_text(encoding="utf-8"))
    assert initial_manifest["git_sha"] is None
    assert initial_manifest["dirty"] is True
    assert initial_manifest["uv_lock_sha256"] is None

    _git(repo, "add", "tracked.txt")
    _git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    head = _git(repo, "rev-parse", "HEAD")
    committed = run_benchmark(config_path, llm=FakeLLMClient(), repo_root=repo)
    committed_manifest = json.loads(committed.manifest_path.read_text(encoding="utf-8"))
    assert committed_manifest["git_sha"] == head
    assert committed_manifest["dirty"] is False

    (repo / "tracked.txt").write_text("v2\n", encoding="utf-8")
    modified = run_benchmark(config_path, llm=FakeLLMClient(), repo_root=repo)
    modified_manifest = json.loads(modified.manifest_path.read_text(encoding="utf-8"))
    assert modified_manifest["git_sha"] == head
    assert modified_manifest["dirty"] is True


def test_runner_failure_midway_writes_error_manifest_and_partial_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T3-4: 実行途中で失敗しても error 付き manifest と部分結果が残る。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    experiments_dir = tmp_path / "experiments"
    config_path = _write_config(
        tmp_path,
        experiments_dir=experiments_dir,
        optimizers=("identity", "original_geo_statistics_addition"),
        cache_enabled=False,
        n=1,
    )
    failing = _FailingLLMClient(fail_on_call=3)

    with pytest.raises(RuntimeError, match="simulated runner failure"):
        run_benchmark(config_path, llm=failing)

    assert failing.calls == 3
    run_dirs = list(experiments_dir.iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    manifest_path = run_dir / "manifest.json"
    results_path = run_dir / "results.jsonl"
    assert manifest_path.is_file()
    assert results_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert set(manifest) == set(MANIFEST_FIELDS) | {"error"}
    assert manifest["error"] == "RuntimeError: simulated runner failure"
    assert manifest["finished_at"]
    assert manifest["cost_usd"] == 0.0
    assert manifest["wall_time_sec"] > 0.0

    records = _read_jsonl(results_path)
    assert records
    assert all(record["type"] != "summary" for record in records)
    assert {record["type"] for record in records} >= {
        "dataset",
        "baseline_answers",
        "optimized_document",
        "optimized_answers",
        "citations",
        "evaluation",
        "comparison",
    }
    comparisons = [record for record in records if record["type"] == "comparison"]
    assert [(record["item_id"], record["optimizer"]) for record in comparisons] == [
        ("test:0", "identity")
    ]
    assert {record["step"] for record in records} == {1, 2, 3, 4, 5, 6, 7}


def test_runner_unpriced_model_sets_none_cost_with_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T4-7: pricing に無いモデルの費用は None になり警告が出る。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    pricing_path = _write_pricing(tmp_path, models={})
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        model="unpriced-model",
        pricing_path=pricing_path,
        cache_enabled=False,
        n=1,
    )

    with pytest.warns(UserWarning, match="unpriced-model"):
        outcome = run_benchmark(config_path, llm=_MeteredLLMClient())

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["cost_usd"] is None
    assert manifest["usage_total"] == {
        "prompt_tokens": 2000,
        "completion_tokens": 1000,
        "total_tokens": 3000,
    }

    records = _read_jsonl(outcome.results_path)
    baseline = next(record for record in records if record["type"] == "baseline_answers")
    assert baseline["cost_usd"] is None
    assert baseline["usage"] == {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
    }
    comparison = next(record for record in records if record["type"] == "comparison")
    assert comparison["cost_usd"] is None
    summary = records[-1]
    assert summary["type"] == "summary"
    assert summary["cost_usd"] is None
    assert summary["usage_total"] == manifest["usage_total"]


def test_runner_records_query_and_total_cost_from_pricing_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T4-7: pricing.yaml の単価からクエリ単位費用と全体費用を results.jsonl に記録する。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    pricing_path = _write_pricing(
        tmp_path,
        models={
            "priced-model": {
                "prompt_per_million": 2.0,
                "completion_per_million": 4.0,
            }
        },
    )
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity", "original_geo_statistics_addition"),
        model="priced-model",
        pricing_path=pricing_path,
        cache_enabled=False,
        n=1,
    )
    # One call with prompt=1000 / completion=500 costs 0.002 + 0.002 = 0.004 USD.
    client = _MeteredLLMClient(prompt_tokens=1000, completion_tokens=500)

    outcome = run_benchmark(config_path, llm=client)

    # baseline answers, identity answers, original_geo optimize, original_geo answers.
    assert len(client.calls) == 4
    expected_usage = {
        "prompt_tokens": 4000,
        "completion_tokens": 2000,
        "total_tokens": 6000,
    }
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["usage_total"] == expected_usage
    assert manifest["cost_usd"] == pytest.approx(0.016)

    records = _read_jsonl(outcome.results_path)
    baseline = next(record for record in records if record["type"] == "baseline_answers")
    assert baseline["cost_usd"] == pytest.approx(0.004)
    assert baseline["usage"] == {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
    }

    documents = {
        record["optimizer"]: record for record in records if record["type"] == "optimized_document"
    }
    assert documents["identity"]["cost_usd"] == 0.0
    assert documents["original_geo_statistics_addition"]["cost_usd"] == pytest.approx(0.004)

    answers = {
        record["optimizer"]: record for record in records if record["type"] == "optimized_answers"
    }
    assert answers["identity"]["cost_usd"] == pytest.approx(0.004)
    assert answers["original_geo_statistics_addition"]["cost_usd"] == pytest.approx(0.004)

    comparisons = {
        record["optimizer"]: record for record in records if record["type"] == "comparison"
    }
    assert comparisons["identity"]["cost_usd"] == pytest.approx(0.004)
    assert comparisons["identity"]["usage"] == {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
    }
    assert comparisons["original_geo_statistics_addition"]["cost_usd"] == pytest.approx(0.008)
    assert comparisons["original_geo_statistics_addition"]["usage"] == {
        "prompt_tokens": 2000,
        "completion_tokens": 1000,
        "total_tokens": 3000,
    }

    summary = records[-1]
    assert summary["type"] == "summary"
    assert summary["cost_usd"] == pytest.approx(0.016)
    assert summary["usage_total"] == expected_usage


def test_runner_cache_hit_skips_provider_call_and_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """キャッシュヒットはプロバイダ呼び出しと usage/cost に加算されない。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    pricing_path = _write_pricing(
        tmp_path,
        models={
            "priced-model": {
                "prompt_per_million": 2.0,
                "completion_per_million": 4.0,
            }
        },
    )
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity",),
        model="priced-model",
        pricing_path=pricing_path,
        cache_enabled=True,
        n=1,
    )
    client = _MeteredLLMClient(prompt_tokens=1000, completion_tokens=500)

    outcome = run_benchmark(config_path, llm=client)

    # Baseline answer prompt equals the identity optimized prompt: second call is a cache hit.
    assert len(client.calls) == 1
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["usage_total"] == {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
    }
    assert manifest["cost_usd"] == pytest.approx(0.004)
    records = _read_jsonl(outcome.results_path)
    comparison = next(record for record in records if record["type"] == "comparison")
    assert comparison["cost_usd"] == 0.0
    assert comparison["usage"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    assert comparison["baseline_cost_usd"] == pytest.approx(0.004)


def test_runner_records_citations_and_nonzero_metrics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """引用抽出と評価指標が results.jsonl に記録され、identity の差分が 0 になる。"""
    item = _make_item(target_index=2, source_count=4)
    _install_dataset(monkeypatch, [item])
    pricing_path = _write_pricing(tmp_path, models={})
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity",),
        model="citation-model",
        pricing_path=pricing_path,
        cache_enabled=False,
        n=1,
    )
    client = _MeteredLLMClient(
        prompt_tokens=0,
        completion_tokens=0,
        texts=("Alpha beta [3]. Gamma delta [9].",),
    )

    outcome = run_benchmark(config_path, llm=client)

    records = _read_jsonl(outcome.results_path)
    citations = next(record for record in records if record["type"] == "citations")
    expected_sentences = [
        {"index": 0, "citations": [3], "invalid_citations": []},
        {"index": 1, "citations": [], "invalid_citations": [9]},
    ]
    assert citations["baseline"][0]["sentences"] == expected_sentences
    assert citations["optimized"][0]["sentences"] == expected_sentences

    evaluation = next(record for record in records if record["type"] == "evaluation")
    baseline = evaluation["baseline"]
    assert baseline["citation_rate"] == {
        "rate": 1.0,
        "cited": 1,
        "total": 1,
        "skipped": False,
    }
    assert baseline["word_count_impression"] > 0.0
    assert baseline["pawc"] > 0.0
    assert evaluation["optimized"] == baseline

    comparison = next(record for record in records if record["type"] == "comparison")
    assert comparison["delta"] == {
        "citation_rate": 0.0,
        "word_count_impression": 0.0,
        "pawc": 0.0,
    }
    identity_derived = next(
        record
        for record in records
        if record["type"] == "derived_metrics"
        and record["optimizer"] == "identity"
        and record["metric"] == "citation_rate"
    )
    assert identity_derived["values"]["win_tie_rate"] == 1.0

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["cost_usd"] == 0.0
    assert manifest["usage_total"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }


def test_runner_subjective_enabled_scores_target_and_subset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """subjective.enabled で max_items 件だけ G-Eval を採点し差分を記録する。"""
    items = [_make_item("test:0"), _make_item("test:1")]
    _install_dataset(monkeypatch, items)
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity", "original_geo_statistics_addition"),
        cache_enabled=False,
        n=2,
        subjective_enabled=True,
        subjective_max_items=1,
    )
    client = _SubjectiveTestLLMClient()

    outcome = run_benchmark(config_path, llm=client)

    records = _read_jsonl(outcome.results_path)
    baseline_records = [r for r in records if r["type"] == "subjective_baseline"]
    assert len(baseline_records) == 1
    assert baseline_records[0]["item_id"] == "test:0"
    assert baseline_records[0]["step"] == 6
    assert baseline_records[0]["source_index"] == items[0].target_index
    baseline_scores = baseline_records[0]["scores"]
    assert baseline_scores["score"] == pytest.approx(4.0)
    assert baseline_scores["answer_count"] == 2
    assert baseline_scores["scored_answer_count"] == 2
    assert set(baseline_scores["metric_means"]) == set(GEVAL_PROMPT_NAMES)
    assert all(value == pytest.approx(4.0) for value in baseline_scores["metric_means"].values())

    subjective = [r for r in records if r["type"] == "subjective"]
    assert {(r["item_id"], r["optimizer"]) for r in subjective} == {
        ("test:0", "identity"),
        ("test:0", "original_geo_statistics_addition"),
    }
    by_optimizer = {r["optimizer"]: r for r in subjective}
    assert by_optimizer["identity"]["delta"]["score"] == pytest.approx(0.0)
    original = by_optimizer["original_geo_statistics_addition"]
    assert original["optimized"]["score"] == pytest.approx(5.0)
    assert original["delta"]["score"] == pytest.approx(1.0)
    assert all(
        value == pytest.approx(1.0)
        for value in by_optimizer["original_geo_statistics_addition"]["delta"][
            "metric_means"
        ].values()
    )

    derived = [r for r in records if r["type"] == "derived_metrics" and r["metric"] == "subjective"]
    assert len(derived) == 2
    identity_derived = next(r for r in derived if r["optimizer"] == "identity")
    assert identity_derived["item_count"] == 1
    assert identity_derived["values"] == {
        "mean_gain": 0.0,
        "win_tie_rate": 1.0,
        "worst_case_performance": 0.0,
        "downside_risk": 0.0,
    }
    delta_derived = next(r for r in derived if r["optimizer"] == "original_geo_statistics_addition")
    assert delta_derived["values"]["mean_gain"] == pytest.approx(1.0)
    assert delta_derived["values"]["win_tie_rate"] == pytest.approx(1.0)

    summary = records[-1]
    assert summary["subjective_enabled"] is True
    assert summary["subjective_item_count"] == 1
    # Item 1: baseline 1 answer + 14 G-Eval; identity 1 answer + 14 G-Eval;
    # original_geo 1 optimize + 1 answer + 14 G-Eval. Item 2: baseline 1 answer;
    # identity 1 answer; original_geo 1 optimize + 1 answer. Total = 50.
    assert len(client.calls) == 50


def test_runner_subjective_disabled_writes_no_subjective_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """subjective.enabled=false では主観レコードを書かない。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity",),
        cache_enabled=False,
        n=1,
    )

    outcome = run_benchmark(config_path, llm=_SubjectiveTestLLMClient())

    records = _read_jsonl(outcome.results_path)
    assert not any(r["type"] in {"subjective", "subjective_baseline"} for r in records)
    assert not any(r["type"] == "derived_metrics" and r["metric"] == "subjective" for r in records)


def test_runner_budget_exceeded_stops_with_error_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """記録費用が budget_usd を超えたら中止し、error 付き manifest を残す。"""
    item = _make_item()
    _install_dataset(monkeypatch, [item])
    pricing_path = _write_pricing(
        tmp_path,
        models={
            "priced-model": {
                "prompt_per_million": 2.0,
                "completion_per_million": 4.0,
            }
        },
    )
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity",),
        model="priced-model",
        pricing_path=pricing_path,
        cache_enabled=False,
        n=1,
        budget_usd=0.001,
    )

    with pytest.raises(BudgetExceededError, match="budget_usd"):
        run_benchmark(config_path, llm=_MeteredLLMClient())

    run_dirs = list((tmp_path / "experiments").iterdir())
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert "BudgetExceededError" in manifest["error"]
    assert manifest["cost_usd"] == pytest.approx(0.004)
    records = _read_jsonl(run_dirs[0] / "results.jsonl")
    assert {r["type"] for r in records} == {"dataset", "baseline_answers"}


def test_runner_cli_dry_run_accepts_limit_and_experiments_overrides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--limit / --experiments-dir は dry-run でも実効設定に反映される。"""
    config_path = _write_config(
        tmp_path,
        experiments_dir=tmp_path / "experiments",
        optimizers=("identity",),
        n=1,
    )
    target_dir = tmp_path / "override-exp"

    code = runner_module.main(
        [
            "--config",
            str(config_path),
            "--dry-run",
            "--limit",
            "2",
            "--experiments-dir",
            str(target_dir),
        ]
    )

    assert code == 0
    output = capsys.readouterr().out
    assert "dataset_limit=2" in output
    assert f"experiments_dir={target_dir}" in output
    assert not target_dir.exists()

    assert runner_module.main(["--config", str(config_path), "--dry-run", "--limit", "-1"]) == 1
    assert "dataset.limit" in capsys.readouterr().err
