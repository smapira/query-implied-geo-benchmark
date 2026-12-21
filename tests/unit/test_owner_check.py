"""Tests for the owner-facing offline check tool (issue #31).

Every test runs offline with synthetic data or Fake LLM only: no API key, no
network access, and no writes to the repository ``experiments/``.
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path
from typing import Any

import pytest

from tools import owner_check
from tools.owner_check import (
    GROUP_CONFIGS,
    GROUP_DRILLS,
    GROUP_ENVIRONMENT,
    GROUP_EXPERIMENTS,
    GROUP_ONLINE,
    STATUS_FAIL,
    STATUS_PASS,
    STATUS_SKIP,
    CheckResult,
    CommandResult,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in owner_check tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class FakeRunner:
    """Record commands and return a synthetic :class:`CommandResult`."""

    def __init__(self, handler: Any) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._handler = handler

    def __call__(
        self,
        args: Any,
        *,
        cwd: Path | None = None,
        timeout: int = 0,
        env: Any = None,
    ) -> CommandResult:
        call = tuple(str(arg) for arg in args)
        self.calls.append(call)
        return self._handler(call)


def _ok(text: str = "ok") -> CommandResult:
    return CommandResult((), 0, text, "")


def _fail(text: str = "synthetic failure") -> CommandResult:
    return CommandResult((), 1, "", text)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# --- environment -----------------------------------------------------------


def test_environment_checks_skip_pytest_when_requested(tmp_path: Path) -> None:
    runner = FakeRunner(lambda args: _ok("uv 0.12.8" if "--version" in args else "ok"))
    checks = owner_check.environment_checks(tmp_path, skip_tests=True, run=runner)
    by_id = {check.id: check for check in checks}

    assert by_id["environment.pytest"].status == STATUS_SKIP
    assert all(check.status == STATUS_PASS for check in checks if check.id != "environment.pytest")
    assert not any("pytest" in " ".join(call) for call in runner.calls)
    # uv + python + 5 verification commands (pytest is skipped).
    assert len(checks) == 7


def test_environment_check_failure_is_reported_and_later_checks_continue(
    tmp_path: Path,
) -> None:
    def handler(args: tuple[str, ...]) -> CommandResult:
        if "ruff" in args and "check" in args:
            return CommandResult(args, 1, "", "E501 synthetic line too long")
        if "pytest" in args:
            return CommandResult(args, 0, "835 passed in 1.00s", "")
        return CommandResult(args, 0, "All checks passed!", "")

    runner = FakeRunner(handler)
    checks = owner_check.environment_checks(tmp_path, run=runner)
    by_id = {check.id: check for check in checks}

    assert list(by_id) == [
        "environment.uv",
        "environment.python",
        "environment.ruff_check",
        "environment.ruff_format",
        "environment.pytest",
        "environment.provenance",
        "environment.docs_consistency",
    ]
    failed = by_id["environment.ruff_check"]
    assert failed.status == STATUS_FAIL
    assert "E501 synthetic line too long" in failed.detail
    assert failed.hint is not None and "ruff check" in failed.hint
    assert by_id["environment.pytest"].status == STATUS_PASS
    assert any("pytest" in " ".join(call) for call in runner.calls)


# --- configuration ---------------------------------------------------------


def _make_config_files(root: Path) -> None:
    for relative, _script in owner_check.CONFIG_DRY_RUNS:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# synthetic config\n", encoding="utf-8")
    for _check_id, relative, _probe in owner_check.EXTRA_CONFIG_PROBES:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# synthetic config\n", encoding="utf-8")


def test_config_checks_run_dry_run_for_every_committed_config(tmp_path: Path) -> None:
    _make_config_files(tmp_path)

    def handler(args: tuple[str, ...]) -> CommandResult:
        if "-c" in args:
            joined = " ".join(args)
            if "pricing" in joined:
                return CommandResult(args, 0, "models=2 web_search_per_1000_calls_usd=10.0", "")
            return CommandResult(args, 0, "queries=17 target_url=https://example.test", "")
        return CommandResult(args, 0, "dry_run=true model=test", "")

    runner = FakeRunner(handler)
    checks = owner_check.config_checks(tmp_path, run=runner)

    assert len(checks) == len(owner_check.CONFIG_DRY_RUNS) + len(owner_check.EXTRA_CONFIG_PROBES)
    assert all(check.status == STATUS_PASS for check in checks)
    joined_calls = [" ".join(call) for call in runner.calls]
    assert any(
        "benchmarks/runner.py --config configs/smoke.yaml --dry-run" in s for s in joined_calls
    )
    assert any(
        "benchmarks/live/runner.py --config configs/live-cbx.yaml" in s for s in joined_calls
    )
    assert any(
        "benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml" in s
        for s in joined_calls
    )
    assert sum(1 for s in joined_calls if "--dry-run" in s) == len(owner_check.CONFIG_DRY_RUNS)
    assert sum(1 for s in joined_calls if " -c " in s) == len(owner_check.EXTRA_CONFIG_PROBES)


def test_config_check_failure_reports_error_and_hint(tmp_path: Path) -> None:
    _make_config_files(tmp_path)

    def handler(args: tuple[str, ...]) -> CommandResult:
        joined = " ".join(args)
        if "live-cbx-full-pool.yaml" in joined:
            return CommandResult(args, 1, "", "synthetic config error")
        if "-c" in args:
            return CommandResult(args, 0, "probe ok", "")
        return CommandResult(args, 0, "dry_run=true", "")

    checks = owner_check.config_checks(tmp_path, run=FakeRunner(handler))
    by_id = {check.id: check for check in checks}
    failed = by_id["config.live-cbx-full-pool"]
    assert failed.status == STATUS_FAIL
    assert failed.group == GROUP_CONFIGS
    assert "synthetic config error" in failed.detail
    assert failed.hint is not None and "--dry-run" in failed.hint
    assert by_id["config.live-cbx-qi-geo-h1"].status == STATUS_PASS


def test_config_checks_report_missing_files(tmp_path: Path) -> None:
    checks = owner_check.config_checks(tmp_path, run=FakeRunner(lambda args: _ok()))
    assert len(checks) == len(owner_check.CONFIG_DRY_RUNS) + len(owner_check.EXTRA_CONFIG_PROBES)
    assert all(check.status == STATUS_FAIL for check in checks)
    assert all("見つからない" in check.detail for check in checks)


# --- experiments status ----------------------------------------------------


def test_collect_experiments_handles_missing_directory(tmp_path: Path) -> None:
    entries, check = owner_check.collect_experiments(tmp_path)
    assert entries == []
    assert check.status == STATUS_PASS
    assert check.group == GROUP_EXPERIMENTS
    assert "まだ実行なし" in check.detail


def test_collect_experiments_lists_kind_error_cost_and_diagnostics(tmp_path: Path) -> None:
    experiments = tmp_path / "experiments"
    _write_json(
        experiments / "run-smoke" / "manifest.json",
        {
            "dataset_id": "GEO-Optim/geo-bench",
            "config": {"llm": {"provider": "fake"}},
            "cost_usd": 0.0,
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T00:00:10+00:00",
        },
    )
    _write_json(
        experiments / "run-live" / "live_manifest.json",
        {
            "cost_usd": 0.5,
            "web_search_cost_usd": 0.1,
            "started_at": "2026-01-02T00:00:00+00:00",
            "error": "synthetic live error",
        },
    )
    _write_json(
        experiments / "run-pool" / "manifest.json",
        {
            "optimizers": ["identity", "qi_geo"],
            "pool_limits": {"max_competitors": 4},
            "cost_usd": 0.2,
        },
    )
    _write_json(
        experiments / "run-h1" / "manifest.json",
        {
            "h1": {"summary": {}},
            "coverage": {},
            "judge": {"model": "test"},
            "cost_usd": 0.16,
        },
    )
    _write_json(
        experiments / "run-h1" / "qi_geo" / "source.json",
        {"source_id": "synthetic"},
    )
    (experiments / "run-incomplete").mkdir(parents=True)
    (experiments / "run-corrupt").mkdir(parents=True)
    (experiments / "run-corrupt" / "manifest.json").write_text("{not json", encoding="utf-8")

    entries, check = owner_check.collect_experiments(tmp_path)
    by_id = {entry["run_id"]: entry for entry in entries}

    assert len(by_id) == 6
    assert by_id["run-smoke"]["kind"] == "smoke"
    assert by_id["run-smoke"]["cost_usd"] == 0.0
    assert by_id["run-live"]["kind"] == "live"
    assert by_id["run-live"]["error"] == "synthetic live error"
    assert by_id["run-live"]["web_search_cost_usd"] == 0.1
    assert by_id["run-pool"]["kind"] == "pool"
    assert by_id["run-h1"]["kind"] == "h1"
    assert by_id["run-h1"]["qi_geo_diagnostics"] == ["source.json"]
    assert by_id["run-corrupt"]["error"] is not None
    assert "manifest を読めない" in by_id["run-corrupt"]["error"]
    assert by_id["run-incomplete"]["has_manifest"] is False
    assert by_id["run-incomplete"]["kind"] == "unknown"
    assert set(by_id["run-smoke"]) == {
        "run_id",
        "kind",
        "has_manifest",
        "manifest_file",
        "error",
        "cost_usd",
        "web_search_cost_usd",
        "started_at",
        "finished_at",
        "qi_geo_diagnostics",
    }
    assert check.status == STATUS_PASS
    assert "6 件の実行" in check.detail
    assert "run-live" in check.detail
    line = owner_check.format_experiment_line(by_id["run-h1"])
    assert "h1（QI-GEO H1 パイロット）" in line
    assert "qi_geo 診断 1 件" in line
    assert "cost=0.160000 USD" in line


def test_collect_experiments_with_only_cache_directory_is_empty(tmp_path: Path) -> None:
    (tmp_path / "experiments" / ".cache").mkdir(parents=True)
    entries, check = owner_check.collect_experiments(tmp_path)
    assert entries == []
    assert check.status == STATUS_PASS
    assert "まだ実行なし" in check.detail


# --- offline drills --------------------------------------------------------


def test_review_drill_passes_and_writes_candidate(tmp_path: Path) -> None:
    workdir = tmp_path / "review"
    result = owner_check.drill_review(REPO_ROOT, workdir)

    assert result.status == STATUS_PASS, result.detail
    assert result.group == GROUP_DRILLS
    run_dir = workdir / "experiments" / owner_check.REVIEW_RUN_ID
    assert (run_dir / "qi_geo_review.yaml").is_file()
    candidate = run_dir / f"cbx_candidate_{owner_check.REVIEW_RUN_ID}.txt"
    assert candidate.is_file()
    text = candidate.read_text(encoding="utf-8")
    assert owner_check.REVIEW_APPROVED_ADDITION in text
    assert text.startswith(owner_check.REVIEW_HEADING)
    assert "review_items=1" in result.detail


def test_review_drill_reports_export_failure(tmp_path: Path) -> None:
    runner = FakeRunner(lambda args: CommandResult(args, 1, "", "synthetic export failure"))
    result = owner_check.drill_review(REPO_ROOT, tmp_path / "review", run=runner)

    assert result.status == STATUS_FAIL
    assert "export が失敗" in result.detail
    assert "synthetic export failure" in result.detail
    assert result.hint is not None and "qi_geo_review.py" in result.hint


def test_h1_human_drill_passes_and_scores_kappa(tmp_path: Path) -> None:
    workdir = tmp_path / "h1"
    result = owner_check.drill_h1_human(REPO_ROOT, workdir)

    assert result.status == STATUS_PASS, result.detail
    run_dir = workdir / "experiments" / owner_check.H1_HUMAN_RUN_ID
    assert (run_dir / "qi_geo_h1_human_r1.csv").is_file()
    assert (run_dir / "qi_geo_h1_human_r2.csv").is_file()
    assert (run_dir / "qi_geo_h1_human_candidates.md").is_file()
    score_path = run_dir / "qi_geo_h1_human_score.json"
    assert score_path.is_file()
    assert (run_dir / "qi_geo_h1_human_report.md").is_file()
    score = json.loads(score_path.read_text(encoding="utf-8"))
    assert score["agreement"]["queries"] == 3
    assert score["agreement"]["cohen_kappa"] == pytest.approx(0.4)
    assert "κ=0.4" in result.detail


def test_h1_human_drill_reports_export_failure(tmp_path: Path) -> None:
    runner = FakeRunner(lambda args: CommandResult(args, 1, "", "synthetic score failure"))
    result = owner_check.drill_h1_human(REPO_ROOT, tmp_path / "h1", run=runner)

    assert result.status == STATUS_FAIL
    assert "export（reviewer 1）が失敗" in result.detail
    assert result.hint is not None and "qi_geo_h1_human.py" in result.hint


def test_smoke_drill_passes_with_fake_llm_and_zero_cost(tmp_path: Path) -> None:
    workdir = tmp_path / "smoke"
    result = owner_check.drill_smoke(REPO_ROOT, workdir)

    if result.status != STATUS_PASS and (
        "GEO-Bench" in result.detail or "DatasetUnavailableError" in result.detail
    ):
        pytest.skip(result.detail)
    assert result.status == STATUS_PASS, result.detail
    manifests = list((workdir / "experiments").glob("*/manifest.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["cost_usd"] == 0.0
    assert "error" not in manifest
    assert (manifests[0].parent / "results.jsonl").is_file()
    assert "費用 0 USD" in result.detail


def test_smoke_drill_reports_runner_failure(tmp_path: Path) -> None:
    runner = FakeRunner(lambda args: CommandResult(args, 1, "", "synthetic smoke failure"))
    result = owner_check.drill_smoke(REPO_ROOT, tmp_path / "smoke", run=runner)

    assert result.status == STATUS_FAIL
    assert "runner が失敗" in result.detail
    assert "synthetic smoke failure" in result.detail
    assert result.hint is not None and "README" in result.hint


def test_drill_checks_run_all_three_under_temporary_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def fake_drill(check_id: str, label: str) -> Any:
        def run(root: Path, workdir: Path, *, run: Any = None) -> CheckResult:
            seen.append(workdir)
            return CheckResult(check_id, GROUP_DRILLS, label, STATUS_PASS, "ok")

        return run

    monkeypatch.setattr(owner_check, "drill_review", fake_drill("drill.review", "a"))
    monkeypatch.setattr(owner_check, "drill_h1_human", fake_drill("drill.h1_human", "b"))
    monkeypatch.setattr(owner_check, "drill_smoke", fake_drill("drill.smoke", "c"))

    checks = owner_check.drill_checks(REPO_ROOT)

    assert [check.id for check in checks] == ["drill.review", "drill.h1_human", "drill.smoke"]
    assert all(check.status == STATUS_PASS for check in checks)
    assert len(seen) == 3
    assert all("owner_check_" in str(path) for path in seen)
    assert all(not path.exists() for path in seen)


def test_drill_checks_convert_exceptions_to_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: Any, **kwargs: Any) -> CheckResult:
        raise RuntimeError("synthetic drill exception")

    monkeypatch.setattr(owner_check, "drill_review", explode)
    monkeypatch.setattr(owner_check, "drill_h1_human", explode)
    monkeypatch.setattr(owner_check, "drill_smoke", explode)

    checks = owner_check.drill_checks(REPO_ROOT)
    assert len(checks) == 3
    assert all(check.status == STATUS_FAIL for check in checks)
    assert all("synthetic drill exception" in check.detail for check in checks)


# --- online check (FakeRunner only; no real API call) ----------------------


def _write_smoke_config(root: Path) -> None:
    path = root / "configs" / "real-smoke.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# synthetic real-smoke config\n", encoding="utf-8")


def _online_comparison(optimizer: str, pawc: float, word_count: float, rate: float) -> str:
    return json.dumps(
        {
            "type": "comparison",
            "step": 7,
            "item_id": "test:776",
            "optimizer": optimizer,
            "optimized": {
                "citation_rate": {"rate": rate},
                "word_count_impression": word_count,
                "pawc": pawc,
            },
        },
        ensure_ascii=False,
    )


def test_online_check_requires_api_key_and_never_calls_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _write_smoke_config(tmp_path)
    runner = FakeRunner(lambda args: CommandResult(args, 0, "should not run", ""))

    check, summary = owner_check.online_check(tmp_path, run=runner)

    assert check.status == STATUS_FAIL
    assert check.group == GROUP_ONLINE
    assert "OPENAI_API_KEY" in check.detail
    assert check.hint is not None and "set -a" in check.hint and ".env" in check.hint
    assert runner.calls == []
    assert summary["status"] == STATUS_FAIL
    assert summary["cost_usd"] is None
    assert summary["run_id"] is None


def test_online_check_parses_manifest_and_metric_means(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key-value-not-real")
    _write_smoke_config(tmp_path)
    run_dir = tmp_path / "experiments" / "20260101T000000Z-online"

    def handler(args: tuple[str, ...]) -> CommandResult:
        _write_json(
            run_dir / "manifest.json",
            {
                "run_id": "20260101T000000Z-online",
                "model": "gpt-5.4-mini",
                "cost_usd": 0.0282645,
                "wall_time_sec": 42.5,
                "config": {"budget_usd": 0.1, "llm": {"provider": "openai_compatible"}},
                "dataset_id": "GEO-Optim/geo-bench",
            },
        )
        records = [
            _online_comparison("identity", 0.4, 1.0, 1.0),
            _online_comparison("identity", 0.6, 2.0, 0.0),
            _online_comparison("original_geo_statistics_addition", 0.7, 1.5, 1.0),
            _online_comparison("original_geo_statistics_addition", 0.9, 2.5, 0.0),
        ]
        (run_dir / "results.jsonl").write_text("\n".join(records) + "\n", encoding="utf-8")
        return CommandResult(args, 0, "run_id=20260101T000000Z-online", "")

    runner = FakeRunner(handler)
    check, summary = owner_check.online_check(tmp_path, run=runner)

    assert check.status == STATUS_PASS, check.detail
    assert check.group == GROUP_ONLINE
    assert "run_id=20260101T000000Z-online" in check.detail
    assert "model=gpt-5.4-mini" in check.detail
    assert "cost=0.028265 USD" in check.detail
    assert "budget_usd=0.100000" in check.detail
    assert "所要時間=42.5 秒" in check.detail
    assert "experiments/20260101T000000Z-online/" in check.detail
    assert "identity: pawc=0.5000 word_count_impression=1.5000 citation_rate=0.5000" in (
        check.detail
    )
    assert (
        "original_geo_statistics_addition: pawc=0.8000 "
        "word_count_impression=2.0000 citation_rate=0.5000"
    ) in check.detail
    assert "synthetic-key-value-not-real" not in check.detail
    assert "synthetic-key-value-not-real" not in json.dumps(summary)
    assert runner.calls == [
        (
            sys.executable,
            "benchmarks/runner.py",
            "--config",
            "configs/real-smoke.yaml",
        )
    ]
    assert summary == {
        "enabled": True,
        "status": STATUS_PASS,
        "run_id": "20260101T000000Z-online",
        "model": "gpt-5.4-mini",
        "cost_usd": 0.0282645,
        "budget_usd": 0.1,
        "wall_time_sec": 42.5,
        "run_dir": "experiments/20260101T000000Z-online",
        "metrics": {
            "identity": {
                "pawc": 0.5,
                "word_count_impression": 1.5,
                "citation_rate": 0.5,
            },
            "original_geo_statistics_addition": {
                "pawc": 0.8,
                "word_count_impression": 2.0,
                "citation_rate": 0.5,
            },
        },
        "error": None,
    }


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [
        (
            {"cost_usd": 0.01, "error": "BudgetExceededError: synthetic limit"},
            "BudgetExceededError: synthetic limit",
        ),
        ({"cost_usd": None}, "cost_usd が null"),
        (
            {
                "cost_usd": 0.15,
                "config": {"budget_usd": 0.1},
            },
            "budget_usd 0.100000 USD を超えた",
        ),
    ],
)
def test_online_check_fails_on_error_missing_cost_or_over_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: dict[str, Any],
    expected: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key-value-not-real")
    _write_smoke_config(tmp_path)
    run_dir = tmp_path / "experiments" / "20260101T000000Z-fail"

    def handler(args: tuple[str, ...]) -> CommandResult:
        _write_json(
            run_dir / "manifest.json",
            {"run_id": "20260101T000000Z-fail", "model": "gpt-5.4-mini", **manifest},
        )
        (run_dir / "results.jsonl").write_text(
            _online_comparison("identity", 0.5, 1.0, 1.0) + "\n", encoding="utf-8"
        )
        return CommandResult(args, 0, "run_id=20260101T000000Z-fail", "")

    check, summary = owner_check.online_check(tmp_path, run=FakeRunner(handler))

    assert check.status == STATUS_FAIL
    assert expected in check.detail
    assert "部分結果: run_id=20260101T000000Z-fail" in check.detail
    assert "identity: pawc=0.5000" in check.detail
    assert summary["status"] == STATUS_FAIL
    assert check.hint is not None and "owner-runbook.md" in check.hint


def test_online_check_reports_runner_failure_without_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key-value-not-real")
    _write_smoke_config(tmp_path)
    runner = FakeRunner(lambda args: CommandResult(args, 124, "", "timeout after 900s: synthetic"))

    check, summary = owner_check.online_check(tmp_path, run=runner)

    assert check.status == STATUS_FAIL
    assert "runner が失敗" in check.detail
    assert "timeout after 900s" in check.detail
    assert summary["status"] == STATUS_FAIL
    assert summary["error"] is not None


# --- CLI / JSON / exit code ------------------------------------------------


def _patch_fast_checks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    environment: list[CheckResult] | None = None,
    configs: list[CheckResult] | None = None,
    drills: list[CheckResult] | None = None,
) -> None:
    env_checks = environment or [
        CheckResult("environment.uv", GROUP_ENVIRONMENT, "uv", STATUS_PASS, "uv 0.12")
    ]
    config_results = configs or [
        CheckResult(
            "config.smoke", GROUP_CONFIGS, "configs/smoke.yaml", STATUS_PASS, "dry_run=true"
        )
    ]
    drill_results = drills or [CheckResult("drill.review", GROUP_DRILLS, "(a)", STATUS_PASS, "ok")]
    monkeypatch.setattr(owner_check, "environment_checks", lambda root, **_: list(env_checks))
    monkeypatch.setattr(owner_check, "config_checks", lambda root, **_: list(config_results))
    monkeypatch.setattr(owner_check, "drill_checks", lambda root, **_: list(drill_results))


def test_main_json_shape_and_exit_zero_without_experiments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _patch_fast_checks(monkeypatch)

    code = owner_check.main(["--json", "--skip-tests", "--root", str(root)])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tool"] == "owner_check"
    assert payload["version"] == 1
    assert payload["offline"] is True
    assert payload["cost_usd"] == 0.0
    assert payload["ok"] is True
    assert payload["counts"] == {STATUS_PASS: 4, STATUS_FAIL: 0, STATUS_SKIP: 0}
    assert set(payload) == {
        "tool",
        "version",
        "offline",
        "cost_usd",
        "ok",
        "counts",
        "checks",
        "experiments",
        "next_steps",
        "owner_next_steps",
    }
    assert [check["id"] for check in payload["checks"]] == [
        "environment.uv",
        "config.smoke",
        "experiments.status",
        "drill.review",
    ]
    assert set(payload["checks"][0]) == {"id", "group", "label", "status", "detail", "hint"}
    assert payload["experiments"] == []
    assert payload["next_steps"]
    assert payload["owner_next_steps"]


def test_main_json_includes_experiments_entries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write_json(
        root / "experiments" / "run-smoke" / "manifest.json",
        {
            "dataset_id": "GEO-Optim/geo-bench",
            "config": {"llm": {"provider": "fake"}},
            "cost_usd": 0.0,
        },
    )
    _patch_fast_checks(monkeypatch)

    code = owner_check.main(["--json", "--root", str(root)])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["experiments"]) == 1
    assert payload["experiments"][0]["run_id"] == "run-smoke"
    assert payload["experiments"][0]["kind"] == "smoke"


def test_main_reports_failure_exit_code_one_and_next_steps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _patch_fast_checks(
        monkeypatch,
        environment=[
            CheckResult(
                "environment.ruff_check",
                GROUP_ENVIRONMENT,
                "ruff check .",
                STATUS_FAIL,
                "exit 1: synthetic lint error",
                "synthetic fix hint",
            )
        ],
    )

    code = owner_check.main(["--root", str(root)])

    assert code == 1
    output = capsys.readouterr().out
    assert "❌" in output
    assert "synthetic lint error" in output
    assert "次にやること:" in output
    assert "synthetic fix hint" in output
    assert "オーナーの次の一歩:" in output


def test_main_json_failure_sets_ok_false_and_hints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _patch_fast_checks(
        monkeypatch,
        drills=[
            CheckResult(
                "drill.smoke",
                GROUP_DRILLS,
                "(c)",
                STATUS_FAIL,
                "exit 1: synthetic runner error",
                "synthetic drill hint",
            )
        ],
    )

    code = owner_check.main(["--json", "--root", str(root)])

    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["counts"][STATUS_FAIL] == 1
    assert payload["next_steps"] == ["drill.smoke: synthetic drill hint"]


def test_main_skip_tests_is_passed_to_environment_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    flags: list[bool] = []

    def env_checks(root: Path, *, skip_tests: bool = False, run: Any = None) -> list[CheckResult]:
        flags.append(skip_tests)
        return [CheckResult("environment.pytest", GROUP_ENVIRONMENT, "pytest", STATUS_SKIP, "skip")]

    monkeypatch.setattr(owner_check, "environment_checks", env_checks)
    monkeypatch.setattr(owner_check, "config_checks", lambda root, **_: [])
    monkeypatch.setattr(owner_check, "drill_checks", lambda root, **_: [])

    assert owner_check.main(["--json", "--skip-tests", "--root", str(root)]) == 0
    capsys.readouterr()
    assert flags == [True]


def test_main_without_online_never_calls_online_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _patch_fast_checks(monkeypatch)

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("online check must not run without --online")

    monkeypatch.setattr(owner_check, "online_check", explode)

    code = owner_check.main(["--json", "--skip-tests", "--root", str(root)])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["offline"] is True
    assert "online" not in payload


def test_main_online_json_includes_online_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _patch_fast_checks(monkeypatch)
    summary = {
        "enabled": True,
        "status": STATUS_PASS,
        "run_id": "20260101T000000Z-online",
        "model": "gpt-5.4-mini",
        "cost_usd": 0.0282645,
        "budget_usd": 0.1,
        "wall_time_sec": 42.5,
        "run_dir": "experiments/20260101T000000Z-online",
        "metrics": {"identity": {"pawc": 0.5}},
        "error": None,
    }
    monkeypatch.setattr(
        owner_check,
        "online_check",
        lambda root, **_: (
            CheckResult("online.smoke", GROUP_ONLINE, "(online)", STATUS_PASS, "run_id=x"),
            summary,
        ),
    )

    code = owner_check.main(["--json", "--online", "--skip-tests", "--root", str(root)])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["offline"] is False
    assert payload["cost_usd"] == pytest.approx(0.0282645)
    assert payload["online"]["run_id"] == "20260101T000000Z-online"
    assert payload["online"]["model"] == "gpt-5.4-mini"
    assert [check["id"] for check in payload["checks"]][-1] == "online.smoke"
    assert payload["checks"][-1]["group"] == GROUP_ONLINE


def test_human_output_numbers_five_groups_with_online(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    checks = [
        CheckResult("environment.uv", GROUP_ENVIRONMENT, "uv", STATUS_PASS, "uv 0.12"),
        CheckResult("config.smoke", GROUP_CONFIGS, "configs/smoke.yaml", STATUS_PASS, "ok"),
        CheckResult("experiments.status", GROUP_EXPERIMENTS, "experiments/", STATUS_PASS, "ok"),
        CheckResult("drill.review", GROUP_DRILLS, "(a)", STATUS_PASS, "ok"),
        CheckResult(
            "online.smoke",
            GROUP_ONLINE,
            "(online)",
            STATUS_PASS,
            "run_id=x / model=gpt-5.4-mini / cost=0.028264 USD",
        ),
    ]
    summary = {
        "enabled": True,
        "status": STATUS_PASS,
        "run_id": "x",
        "model": "gpt-5.4-mini",
        "cost_usd": 0.028264,
        "budget_usd": 0.1,
        "wall_time_sec": 42.5,
        "run_dir": "experiments/x",
        "metrics": {},
        "error": None,
    }

    output = owner_check.format_human(checks, [], summary)

    assert "[1/5] 環境" in output
    assert "[4/5] 機構のオフライン演習（一時ディレクトリ・Fake LLM・費用 0）" in output
    assert "[5/5] オンライン確認（実 LLM 最小スモーク・1 回のみ）" in output
    assert "オンライン確認を含む" in output
    assert "オンライン" not in owner_check.format_human(checks[:4], [])


def test_human_output_lists_experiments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "repo"
    _write_json(
        root / "experiments" / "run-smoke" / "manifest.json",
        {
            "dataset_id": "GEO-Optim/geo-bench",
            "config": {"llm": {"provider": "fake"}},
            "cost_usd": 0.0,
        },
    )
    _patch_fast_checks(monkeypatch)
    checks = [
        CheckResult("environment.uv", GROUP_ENVIRONMENT, "uv", STATUS_PASS, "uv 0.12"),
        CheckResult(
            "experiments.status", GROUP_EXPERIMENTS, "experiments/", STATUS_PASS, "1 件の実行"
        ),
    ]
    entries, _ = owner_check.collect_experiments(root)

    output = owner_check.format_human(checks, entries)

    assert "run-smoke: smoke（Fake LLM）" in output
    assert "結果: ✅ 2 / ❌ 0 / ⏭ 0" in output
    assert "オーナーの次の一歩:" in output
