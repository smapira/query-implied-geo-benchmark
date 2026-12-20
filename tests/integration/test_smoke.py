"""Smoke tests for the full benchmark pipeline (E18 / T6-1).

Runs ``configs/smoke.yaml`` (1 query, 5-source candidate pool, Fake LLM,
identity plus one original GEO method) end to end through the runner CLI.
Each test copies the configuration to ``tmp_path`` with ``experiments_dir``
replaced so no ``experiments/`` output is written into the repository.

Offline design
--------------

An autouse fixture blocks socket connections (and counts any attempted call),
sets ``HF_HUB_OFFLINE=1`` / ``HF_DATASETS_OFFLINE=1``, and patches the
already-imported ``datasets`` / ``huggingface_hub`` offline flags so
``datasets.load_dataset`` reads only the local Hugging Face cache. When that
cache is absent the dataset-dependent tests are skipped; an attempted network
connection still fails the test instead of being treated as a missing cache.
"""

from __future__ import annotations

import io
import json
import re
import socket
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import datasets
import pytest
import yaml
from huggingface_hub import constants as hf_hub_constants

from benchmarks import runner as runner_module
from benchmarks.datasets import geobench
from benchmarks.datasets.geobench import DEFAULT_REVISION, DatasetUnavailableError
from benchmarks.runner import load_config
from qigeo.manifest import MANIFEST_FIELDS, UPSTREAM_COMMIT, sha256_file

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE_CONFIG_PATH = REPO_ROOT / "configs" / "smoke.yaml"

EXPECTED_STEP_TYPES: dict[int, set[str]] = {
    1: {"dataset"},  # 1. GEO-Bench の読み込み
    2: {"baseline_answers"},  # 2. 未最適化文書による回答生成
    3: {"optimized_document"},  # 3. 既存 GEO 手法による文書最適化
    4: {"optimized_answers"},  # 4. 最適化後の回答生成
    5: {"citations"},  # 5. 引用抽出
    6: {"evaluation"},  # 6. 評価指標の算出
    7: {"comparison", "derived_metrics"},  # 7. 最適化前後の比較
    8: {"summary"},  # 8. 実験結果の保存
}

# Fields that change between two identical Fake LLM runs.
_VOLATILE_KEYS = frozenset(
    {
        "run_id",
        "started_at",
        "finished_at",
        "wall_time_sec",
        "baseline_wall_time_sec",
    }
)


@pytest.fixture(autouse=True)
def network_attempts(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Block and count every external network attempt in smoke tests."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("HF_DATASETS_OFFLINE", "1")
    monkeypatch.setattr(datasets.config, "HF_HUB_OFFLINE", True)
    monkeypatch.setattr(datasets.config, "HF_DATASETS_OFFLINE", True)
    monkeypatch.setattr(hf_hub_constants, "HF_HUB_OFFLINE", True)

    attempts: list[str] = []

    def _blocked(name: str) -> Callable[..., Any]:
        def _raise(*args: Any, **kwargs: Any) -> Any:
            attempts.append(name)
            raise AssertionError(f"network access is forbidden in smoke tests: {name}")

        return _raise

    monkeypatch.setattr(socket.socket, "connect", _blocked("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked("socket.socket.connect_ex"))
    monkeypatch.setattr(socket, "create_connection", _blocked("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", _blocked("socket.getaddrinfo"))

    yield attempts

    assert attempts == [], f"network access attempted during smoke test: {attempts}"


def _cause_chain_has_assertion_error(exc: BaseException) -> bool:
    """Return True if *exc* wraps an AssertionError from the socket blocker."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, AssertionError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


@lru_cache(maxsize=1)
def _probe_local_smoke_dataset() -> tuple[bool, str]:
    """Check that the local HF cache provides the smoke item with 5 sources."""
    try:
        items = geobench.load_geobench(
            split="test",
            revision=DEFAULT_REVISION,
            limit=1,
            seed=42,
        )
    except DatasetUnavailableError as exc:
        if _cause_chain_has_assertion_error(exc):
            raise
        return False, f"GEO-Bench is not present in the local Hugging Face cache: {exc}"
    assert len(items) == 1
    item = items[0]
    assert len(item.sources) == 5, f"expected 5 sources for smoke item, got {len(item.sources)}"
    return True, item.item_id


def _require_local_smoke_dataset() -> str:
    """Return the smoke item id, or skip when the local HF cache is missing."""
    available, detail = _probe_local_smoke_dataset()
    if not available:
        pytest.skip(detail)
    return detail


def _copy_smoke_config(tmp_path: Path, experiments_dir: Path) -> Path:
    """Copy configs/smoke.yaml with experiments_dir redirected under tmp_path."""
    raw = yaml.safe_load(SMOKE_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    raw["experiments_dir"] = str(experiments_dir)
    config_path = tmp_path / "smoke.yaml"
    config_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return config_path


def _run_smoke_cli(config_path: Path, experiments_dir: Path) -> tuple[str, Path]:
    """Run ``main(["--config", ...])`` and return ``(run_id, run_dir)``."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        returncode = runner_module.main(["--config", str(config_path)])
    output = stdout.getvalue()
    error = stderr.getvalue()
    assert returncode == 0, f"runner exited with {returncode}: {error or output}"
    match = re.search(r"run_id=(\S+)", output)
    assert match is not None, f"unexpected runner output: {output!r}"
    run_id = match.group(1)
    run_dir = experiments_dir / run_id
    return run_id, run_dir


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _assert_manifest(run_id: str, run_dir: Path, config_path: Path) -> dict[str, Any]:
    manifest_path = run_dir / "manifest.json"
    results_path = run_dir / "results.jsonl"
    assert manifest_path.is_file()
    assert results_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert set(manifest) == set(MANIFEST_FIELDS)
    assert "error" not in manifest
    assert manifest["run_id"] == run_id
    assert manifest["run_id"] == run_dir.name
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
    config = load_config(config_path)
    assert manifest["config"] == config.to_dict()
    assert manifest["model"] == config.model
    assert manifest["temperature"] == pytest.approx(config.temperature)
    assert manifest["n"] == config.n
    assert manifest["seed"] == config.dataset.seed
    assert manifest["usage_total"] == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    assert manifest["cost_usd"] == 0.0
    assert manifest["wall_time_sec"] > 0.0
    return manifest


def _normalize(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _normalize(item) for key, item in value.items() if key not in _VOLATILE_KEYS}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    return value


def test_smoke_config_matches_t6_1_requirements() -> None:
    """configs/smoke.yaml は 1 クエリ・5 文書・Fake LLM・2 手法の設定。"""
    config = load_config(SMOKE_CONFIG_PATH)

    assert config.dataset.split == "test"
    assert config.dataset.revision == DEFAULT_REVISION
    assert config.dataset.limit == 1
    assert config.dataset.seed == 42
    assert config.llm.provider == "fake"
    assert config.n == 5
    assert config.optimizers == ("identity", "original_geo_statistics_addition")
    assert config.subjective.enabled is False
    assert config.experiments_dir == "experiments"

    item_id = _require_local_smoke_dataset()
    assert item_id == "test:776"


def test_smoke_cli_creates_manifest_and_results(tmp_path: Path) -> None:
    """T6-1: CLI 実行で manifest.json と results.jsonl が生成される。"""
    item_id = _require_local_smoke_dataset()
    experiments_dir = tmp_path / "experiments"
    config_path = _copy_smoke_config(tmp_path, experiments_dir)

    run_id, run_dir = _run_smoke_cli(config_path, experiments_dir)

    _assert_manifest(run_id, run_dir, config_path)
    records = _read_jsonl(run_dir / "results.jsonl")
    dataset_record = next(record for record in records if record["type"] == "dataset")
    assert dataset_record["step"] == 1
    assert dataset_record["item_count"] == 1
    assert dataset_record["limit"] == 1
    assert dataset_record["seed"] == 42
    baseline = next(record for record in records if record["type"] == "baseline_answers")
    assert baseline["item_id"] == item_id
    assert baseline["n_sources"] == 5
    assert len(baseline["answers"]) == 5


def test_smoke_cli_makes_zero_external_network_requests(
    tmp_path: Path, network_attempts: list[str]
) -> None:
    """T6-1: 実行中の外部ネットワークアクセスが 0 回である。"""
    _require_local_smoke_dataset()
    experiments_dir = tmp_path / "experiments"
    config_path = _copy_smoke_config(tmp_path, experiments_dir)

    run_id, run_dir = _run_smoke_cli(config_path, experiments_dir)

    assert network_attempts == []
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "results.jsonl").is_file()
    assert run_dir.name == run_id


def test_smoke_results_cover_all_phase6_steps(tmp_path: Path) -> None:
    """T6-1: plan.md §10 の 8 ステップすべてに対応するレコードがある。"""
    _require_local_smoke_dataset()
    experiments_dir = tmp_path / "experiments"
    config_path = _copy_smoke_config(tmp_path, experiments_dir)

    _, run_dir = _run_smoke_cli(config_path, experiments_dir)

    records = _read_jsonl(run_dir / "results.jsonl")
    assert records
    types_by_step: dict[int, set[str]] = defaultdict(set)
    for record in records:
        assert "type" in record
        types_by_step[record["step"]].add(record["type"])
    assert dict(types_by_step) == EXPECTED_STEP_TYPES
    assert (records[0]["step"], records[0]["type"]) == (1, "dataset")
    assert (records[-1]["step"], records[-1]["type"]) == (8, "summary")

    comparisons = [record for record in records if record["type"] == "comparison"]
    config = load_config(config_path)
    assert {record["optimizer"] for record in comparisons} == set(config.optimizers)
    derived = [record for record in records if record["type"] == "derived_metrics"]
    assert len(derived) == len(config.optimizers) * 3


def test_smoke_fake_llm_two_runs_produce_identical_results(tmp_path: Path) -> None:
    """T6-1: Fake LLM で 2 回実行すると run_id・時刻系を除いて結果が一致する。"""
    _require_local_smoke_dataset()
    experiments_dir = tmp_path / "experiments"
    config_path = _copy_smoke_config(tmp_path, experiments_dir)

    first_id, first_dir = _run_smoke_cli(config_path, experiments_dir)
    second_id, second_dir = _run_smoke_cli(config_path, experiments_dir)

    assert first_id != second_id
    first_manifest = _assert_manifest(first_id, first_dir, config_path)
    second_manifest = _assert_manifest(second_id, second_dir, config_path)
    assert _normalize(first_manifest) == _normalize(second_manifest)

    first_records = _read_jsonl(first_dir / "results.jsonl")
    second_records = _read_jsonl(second_dir / "results.jsonl")
    assert _normalize(first_records) == _normalize(second_records)
