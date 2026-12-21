#!/usr/bin/env python3
"""Owner-facing one-stop offline check for the QI-GEO benchmark repository.

Run from the repository root::

    uv run python tools/owner_check.py

Standard library only; no network access and no API key. One command runs the
following checks in order and prints ``✅`` / ``❌`` with a short next action
for every check:

1. **Environment**: ``uv``, Python 3.12 and the verification commands
   (``ruff check .``, ``ruff format --check .``, ``pytest -q``,
   ``tools/verify_provenance.py``, ``tools/check_docs_consistency.py``).
   ``--skip-tests`` skips ``pytest`` (off by default).
2. **Configuration**: ``--dry-run`` of every main configuration (no API call,
   no file written) plus loading ``configs/pricing.yaml`` and
   ``configs/live-cbx-queries.yaml``.
3. **``experiments/`` status**: one line per existing ``run_id`` (kind,
   manifest, recorded ``error``, cost, time). Nothing is written to the
   repository's ``experiments/``.
4. **Offline tool drills** in a temporary directory only: the protected-
   section review (``export`` -> ``approve`` -> ``apply``), the human H1 kit
   (``export`` x2 -> filled CSV -> ``score``), and the Fake LLM smoke run of
   ``benchmarks/runner.py`` with ``configs/smoke.yaml`` (cost 0).

``--json`` prints the same result as machine-readable JSON. Exit code 0 when
every check passes (skips do not fail), 1 otherwise. The human follow-up menu
is ``docs/owner-runbook.md``.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS_DIRNAME = "experiments"
RUNBOOK_RELPATH = "docs/owner-runbook.md"
DEFAULT_TIMEOUT_SEC = 900

STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_SKIP = "skip"

GROUP_ENVIRONMENT = "environment"
GROUP_CONFIGS = "configs"
GROUP_EXPERIMENTS = "experiments"
GROUP_DRILLS = "drills"

GROUP_TITLES: dict[str, str] = {
    GROUP_ENVIRONMENT: "[1/4] 環境",
    GROUP_CONFIGS: "[2/4] 設定の妥当性",
    GROUP_EXPERIMENTS: "[3/4] experiments/ の状態",
    GROUP_DRILLS: "[4/4] 機構のオフライン演習（一時ディレクトリ・Fake LLM・費用 0）",
}
GROUP_ORDER: tuple[str, ...] = tuple(GROUP_TITLES)

MISSING_EXPERIMENTS_DETAIL = "まだ実行なし（初回の実測は docs/owner-runbook.md を参照）"

KIND_LABELS: dict[str, str] = {
    "smoke": "smoke（Fake LLM）",
    "geobench": "GEO-Bench（実 LLM）",
    "live": "live（ライブ引用計測）",
    "pool": "pool（固定プール H2）",
    "h1": "h1（QI-GEO H1 パイロット）",
    "unknown": "不明",
}

OWNER_NEXT_STEPS: tuple[str, ...] = (
    "① オフライン確認: `uv run python tools/owner_check.py`（このコマンド。API キー不要・費用 0）",
    "② H1 パイロット（約 $0.16/回、上限 1 USD）: "
    "`uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml`",
    "③ 保護セクションのレビュー / H1 人手判定: "
    "`benchmarks/live/qi_geo_review.py` と `benchmarks/live/qi_geo_h1_human.py`",
    "④ H2 パイロット（約 $0.12）→ H2 本実験（約 $1.31）: "
    "`uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-qi-geo.yaml` "
    "→ `configs/live-cbx-full-pool.yaml`",
    "⑤ GEO-Bench 上の QI-GEO 再現（約 $5.03、上限 15 USD/実行）: "
    "`uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run` "
    "→ `... --limit 3` → 本実行",
    "手順・判定基準・結果の読み方: docs/owner-runbook.md（H1 の基準は protocol §9.5.1）",
)


@dataclass(frozen=True)
class CheckResult:
    """Result of one owner check (``pass`` / ``fail`` / ``skip``)."""

    id: str
    group: str
    label: str
    status: str
    detail: str
    hint: str | None = None

    @property
    def failed(self) -> bool:
        return self.status == STATUS_FAIL

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class CommandResult:
    """Captured result of one subprocess call."""

    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[..., CommandResult]


def _offline_environment() -> dict[str, str]:
    """Return a subprocess environment that never downloads datasets."""
    env = os.environ.copy()
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_DATASETS_OFFLINE"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def run_command(
    args: Sequence[str | os.PathLike[str]],
    *,
    cwd: Path,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    """Run one command in *cwd* and capture its output (no exception on failure)."""
    resolved = tuple(str(arg) for arg in args)
    try:
        completed = subprocess.run(
            list(resolved),
            cwd=str(cwd),
            env=dict(env) if env is not None else _offline_environment(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return CommandResult(resolved, 127, "", f"command not found: {exc}")
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        return CommandResult(resolved, 124, stdout, f"timeout after {timeout}s: {stderr}")
    except OSError as exc:
        return CommandResult(resolved, 126, "", f"could not run command: {exc}")
    return CommandResult(resolved, completed.returncode, completed.stdout, completed.stderr)


def _shorten(text: str, *, limit: int = 400) -> str:
    collapsed = " ".join(line.strip() for line in text.splitlines() if line.strip())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


def _summary_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return _shorten(lines[-1], limit=200) if lines else ""


def _failure_detail(result: CommandResult) -> str:
    output = result.stderr.strip() or result.stdout.strip()
    if not output:
        return f"exit {result.returncode}"
    return f"exit {result.returncode}: {_shorten(output)}"


# --- environment -----------------------------------------------------------


def environment_checks(
    root: Path,
    *,
    skip_tests: bool = False,
    run: Runner | None = None,
) -> list[CheckResult]:
    """Check ``uv``, Python and the repository verification commands."""
    runner = run or run_command
    results: list[CheckResult] = []

    uv_path = shutil.which("uv")
    if uv_path is None:
        results.append(
            CheckResult(
                "environment.uv",
                GROUP_ENVIRONMENT,
                "uv",
                STATUS_FAIL,
                "uv が見つからない",
                "`uv` をインストールする（README §11.1）",
            )
        )
        uv_exe = "uv"
    else:
        result = runner([uv_path, "--version"], cwd=root, timeout=30)
        if result.returncode == 0:
            detail = _summary_line(result.stdout) or "uv --version 成功"
            results.append(
                CheckResult("environment.uv", GROUP_ENVIRONMENT, "uv", STATUS_PASS, detail)
            )
        else:
            results.append(
                CheckResult(
                    "environment.uv",
                    GROUP_ENVIRONMENT,
                    "uv",
                    STATUS_FAIL,
                    _failure_detail(result),
                    "`uv --version` が成功する状態にする（README §11.1）",
                )
            )
        uv_exe = uv_path

    version = platform.python_version()
    if sys.version_info[:2] == (3, 12):
        results.append(
            CheckResult(
                "environment.python",
                GROUP_ENVIRONMENT,
                "Python",
                STATUS_PASS,
                f"{version}（{sys.executable}）",
            )
        )
    else:
        results.append(
            CheckResult(
                "environment.python",
                GROUP_ENVIRONMENT,
                "Python",
                STATUS_FAIL,
                f"{version}（期待: 3.12。{sys.executable}）",
                "`uv run` で Python 3.12 を使う（README §11.1・pyproject.toml）",
            )
        )

    verifications: list[tuple[str, str, list[str], int, str, bool]] = [
        (
            "environment.ruff_check",
            "ruff check .",
            [uv_exe, "run", "ruff", "check", "."],
            180,
            "`uv run ruff check .` の指摘を直す",
            False,
        ),
        (
            "environment.ruff_format",
            "ruff format --check .",
            [uv_exe, "run", "ruff", "format", "--check", "."],
            180,
            "`uv run ruff format .` を実行して整形する",
            False,
        ),
        (
            "environment.pytest",
            "pytest -q",
            [uv_exe, "run", "pytest", "-q"],
            900,
            "`uv run pytest -q` の失敗を確認して修正する",
            True,
        ),
        (
            "environment.provenance",
            "tools/verify_provenance.py",
            [uv_exe, "run", "python", "tools/verify_provenance.py"],
            120,
            "`uv run python tools/verify_provenance.py` の不一致を確認する"
            "（third_party/geo_optim/ の変更・CRLF を壊していないか）",
            False,
        ),
        (
            "environment.docs_consistency",
            "tools/check_docs_consistency.py",
            [uv_exe, "run", "python", "tools/check_docs_consistency.py"],
            120,
            "`uv run python tools/check_docs_consistency.py` の違反を直す",
            False,
        ),
    ]
    for check_id, label, args, timeout, hint, skip_when_flag in verifications:
        if skip_when_flag and skip_tests:
            results.append(
                CheckResult(
                    check_id,
                    GROUP_ENVIRONMENT,
                    label,
                    STATUS_SKIP,
                    "`--skip-tests` のため省略",
                )
            )
            continue
        result = runner(args, cwd=root, timeout=timeout)
        if result.returncode == 0:
            detail = _summary_line(result.stdout) or "exit 0"
            results.append(CheckResult(check_id, GROUP_ENVIRONMENT, label, STATUS_PASS, detail))
        else:
            results.append(
                CheckResult(
                    check_id,
                    GROUP_ENVIRONMENT,
                    label,
                    STATUS_FAIL,
                    _failure_detail(result),
                    hint,
                )
            )
    return results


# --- configuration ---------------------------------------------------------

CONFIG_DRY_RUNS: tuple[tuple[str, str], ...] = (
    ("configs/smoke.yaml", "benchmarks/runner.py"),
    ("configs/real-smoke.yaml", "benchmarks/runner.py"),
    ("configs/geobench-qi-geo.yaml", "benchmarks/runner.py"),
    ("configs/default.yaml", "benchmarks/runner.py"),
    ("configs/live-cbx.yaml", "benchmarks/live/runner.py"),
    ("configs/live-cbx-pool.yaml", "benchmarks/live/pool_runner.py"),
    ("configs/live-cbx-qi-geo.yaml", "benchmarks/live/pool_runner.py"),
    ("configs/live-cbx-full-pool.yaml", "benchmarks/live/pool_runner.py"),
    ("configs/live-cbx-qi-geo-h1.yaml", "benchmarks/live/qi_geo_h1.py"),
)

PRICING_PROBE = (
    "import sys\n"
    "from benchmarks.metrics.cost import load_pricing\n"
    "table = load_pricing(sys.argv[1])\n"
    "print(f'models={len(table.models)} '"
    "      f'web_search_per_1000_calls_usd={table.web_search_per_1000_calls_usd}')\n"
)
QUERIES_PROBE = (
    "import sys\n"
    "from benchmarks.live.queries import load_query_set\n"
    "query_set = load_query_set(sys.argv[1])\n"
    "print(f'queries={len(query_set.queries)} target_url={query_set.target_url}')\n"
)

EXTRA_CONFIG_PROBES: tuple[tuple[str, str, str], ...] = (
    ("config.pricing", "configs/pricing.yaml", PRICING_PROBE),
    ("config.live-cbx-queries", "configs/live-cbx-queries.yaml", QUERIES_PROBE),
)


def config_checks(root: Path, *, run: Runner | None = None) -> list[CheckResult]:
    """Validate the committed configurations without calling any API."""
    runner = run or run_command
    results: list[CheckResult] = []

    for relative, script in CONFIG_DRY_RUNS:
        slug = Path(relative).stem
        check_id = f"config.{slug}"
        label = f"{relative}（{script} --dry-run）"
        config_path = root / relative
        if not config_path.is_file():
            results.append(
                CheckResult(
                    check_id,
                    GROUP_CONFIGS,
                    label,
                    STATUS_FAIL,
                    f"設定ファイルが見つからない: {relative}",
                    f"{relative} を用意する",
                )
            )
            continue
        result = runner(
            [sys.executable, script, "--config", relative, "--dry-run"],
            cwd=root,
            timeout=120,
        )
        if result.returncode == 0 and "dry_run=true" in result.stdout:
            detail = _summary_line(result.stdout) or "dry_run=true"
            results.append(CheckResult(check_id, GROUP_CONFIGS, label, STATUS_PASS, detail))
        else:
            results.append(
                CheckResult(
                    check_id,
                    GROUP_CONFIGS,
                    label,
                    STATUS_FAIL,
                    _failure_detail(result),
                    f"`{script} --config {relative} --dry-run` のエラーを直す",
                )
            )

    for check_id, relative, probe in EXTRA_CONFIG_PROBES:
        label = f"{relative}（読み込み）"
        path = root / relative
        if not path.is_file():
            results.append(
                CheckResult(
                    check_id,
                    GROUP_CONFIGS,
                    label,
                    STATUS_FAIL,
                    f"ファイルが見つからない: {relative}",
                    f"{relative} を用意する",
                )
            )
            continue
        result = runner(
            [sys.executable, "-c", probe, relative],
            cwd=root,
            timeout=60,
        )
        if result.returncode == 0 and result.stdout.strip():
            results.append(
                CheckResult(
                    check_id,
                    GROUP_CONFIGS,
                    label,
                    STATUS_PASS,
                    _summary_line(result.stdout),
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id,
                    GROUP_CONFIGS,
                    label,
                    STATUS_FAIL,
                    _failure_detail(result),
                    f"{relative} の内容と読み込みエラーを確認する",
                )
            )
    return results


# --- experiments status ----------------------------------------------------


def detect_run_kind(
    run_dir: Path,
    manifest: Mapping[str, Any] | None,
    manifest_name: str | None,
) -> str:
    """Return the run kind from its manifest and output files."""
    if manifest_name == "live_manifest.json":
        return "live"
    if isinstance(manifest, Mapping):
        if "h1" in manifest or "coverage" in manifest or "judge" in manifest:
            return "h1"
        if "pool_limits" in manifest or ("optimizers" in manifest and "target_url" in manifest):
            return "pool"
        if "dataset_id" in manifest:
            config = manifest.get("config")
            if isinstance(config, Mapping):
                llm = config.get("llm")
                if isinstance(llm, Mapping) and llm.get("provider") == "fake":
                    return "smoke"
            return "geobench"
    if (run_dir / "optimized_document.txt").is_file():
        return "h1"
    if (run_dir / "optimized_documents").is_dir():
        return "pool"
    return "unknown"


def _numeric_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _describe_run(run_dir: Path) -> dict[str, Any]:
    """Summarize one ``experiments/<run_id>/`` directory."""
    manifest_path: Path | None = None
    manifest_name: str | None = None
    for name in ("manifest.json", "live_manifest.json"):
        candidate = run_dir / name
        if candidate.is_file():
            manifest_path = candidate
            manifest_name = name
            break
    manifest: Mapping[str, Any] | None = None
    error: str | None = None
    if manifest_path is not None:
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping):
                manifest = loaded
            else:
                error = "manifest が JSON オブジェクトではない"
        except (OSError, json.JSONDecodeError) as exc:
            error = f"manifest を読めない: {exc}"
    if manifest is not None:
        recorded_error = manifest.get("error")
        if isinstance(recorded_error, str) and recorded_error.strip():
            error = recorded_error.strip()
        elif recorded_error not in (None, ""):
            error = str(recorded_error)

    diagnostics_dir = run_dir / "qi_geo"
    diagnostics = (
        sorted(path.name for path in diagnostics_dir.glob("*.json"))
        if diagnostics_dir.is_dir()
        else []
    )
    started_at = manifest.get("started_at") if isinstance(manifest, Mapping) else None
    finished_at = manifest.get("finished_at") if isinstance(manifest, Mapping) else None
    cost = _numeric_or_none(manifest.get("cost_usd")) if isinstance(manifest, Mapping) else None
    web_search_cost = (
        _numeric_or_none(manifest.get("web_search_cost_usd"))
        if isinstance(manifest, Mapping)
        else None
    )
    return {
        "run_id": run_dir.name,
        "kind": detect_run_kind(run_dir, manifest, manifest_name),
        "has_manifest": manifest_path is not None,
        "manifest_file": manifest_name,
        "error": error,
        "cost_usd": cost,
        "web_search_cost_usd": web_search_cost,
        "started_at": started_at if isinstance(started_at, str) else None,
        "finished_at": finished_at if isinstance(finished_at, str) else None,
        "qi_geo_diagnostics": diagnostics,
    }


def collect_experiments(root: Path) -> tuple[list[dict[str, Any]], CheckResult]:
    """List existing ``experiments/<run_id>/`` directories (read-only)."""
    experiments_dir = root / EXPERIMENTS_DIRNAME
    label = f"{EXPERIMENTS_DIRNAME}/"
    if not experiments_dir.exists():
        return [], CheckResult(
            "experiments.status",
            GROUP_EXPERIMENTS,
            label,
            STATUS_PASS,
            MISSING_EXPERIMENTS_DETAIL,
        )
    if not experiments_dir.is_dir():
        return [], CheckResult(
            "experiments.status",
            GROUP_EXPERIMENTS,
            label,
            STATUS_FAIL,
            f"{EXPERIMENTS_DIRNAME} がディレクトリではない",
            f"{EXPERIMENTS_DIRNAME}/ を確認する",
        )
    runs = [
        _describe_run(path)
        for path in sorted(experiments_dir.iterdir())
        if path.is_dir() and not path.name.startswith(".")
    ]
    if not runs:
        return [], CheckResult(
            "experiments.status",
            GROUP_EXPERIMENTS,
            label,
            STATUS_PASS,
            MISSING_EXPERIMENTS_DETAIL,
        )
    error_runs = [run["run_id"] for run in runs if run["error"]]
    detail = f"{len(runs)} 件の実行"
    if error_runs:
        detail += f"（error あり: {', '.join(error_runs)}）"
    else:
        detail += "（error なし）"
    return runs, CheckResult("experiments.status", GROUP_EXPERIMENTS, label, STATUS_PASS, detail)


def format_experiment_line(entry: Mapping[str, Any]) -> str:
    """Render one ``experiments`` entry for the human-readable output."""
    parts = [f"{entry['run_id']}: {KIND_LABELS.get(str(entry['kind']), str(entry['kind']))}"]
    diagnostics = entry.get("qi_geo_diagnostics") or []
    if diagnostics:
        parts.append(f"qi_geo 診断 {len(diagnostics)} 件")
    if not entry.get("has_manifest"):
        parts.append("manifest なし")
    cost = entry.get("cost_usd")
    if cost is None:
        parts.append("cost=記録なし")
    else:
        extra = entry.get("web_search_cost_usd")
        cost_text = f"cost={cost:.6f} USD"
        if isinstance(extra, float):
            cost_text += f"（web_search {extra:.6f} USD を含む）"
        parts.append(cost_text)
    started = entry.get("started_at")
    if started:
        parts.append(f"started={started}")
    if entry.get("error"):
        parts.append(f"error={entry['error']}")
    else:
        parts.append("error なし")
    return " / ".join(parts)


# --- offline drills (temporary directory only) -----------------------------

REVIEW_RUN_ID = "20260101T000000Z-ownercheck-review"
REVIEW_SOURCE_ID = "synthetic_owner_check_source"
REVIEW_HEADING = "# Synthetic owner check guide\n\n"
REVIEW_PLAIN_BLOCK = "Synthetic paragraph keeps the sample in a dry place.\n\n"
REVIEW_SAFETY_HEADING = "## 安全性と医療\n\n"
REVIEW_SAFETY_BLOCK = "Synthetic paragraph about storage safety.\n\n"
REVIEW_APPROVED_ADDITION = "Synthetic approved note about storage."

H1_HUMAN_RUN_ID = "20260101T000000Z-ownercheck-h1"
H1_HUMAN_SOURCE_ID = "synthetic_owner_check_h1_source"
H1_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("synthetic query alpha", "gsc", "synthetic gsc note"),
    ("synthetic query beta", "article", "synthetic article note"),
    ("synthetic query gamma", "paraphrase", "synthetic paraphrase note"),
)
H1_ANSWERS: dict[str, dict[str, str]] = {
    "1": {
        "synthetic query alpha": "1",
        "synthetic query beta": "1",
        "synthetic query gamma": "0",
    },
    "2": {
        "synthetic query alpha": "1",
        "synthetic query beta": "0",
        "synthetic query gamma": "0",
    },
}


def _block_entries(texts: Sequence[tuple[str, str, str]]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    offset = 0
    for anchor_id, kind, text in texts:
        blocks.append(
            {
                "anchor_id": anchor_id,
                "start": offset,
                "end": offset + len(text),
                "kind": kind,
                "text": text,
            }
        )
        offset += len(text)
    return blocks


def _review_diagnostics() -> dict[str, Any]:
    blocks = _block_entries(
        [
            ("b0001", "heading", REVIEW_HEADING),
            ("b0002", "paragraph", REVIEW_PLAIN_BLOCK),
            ("b0003", "heading", REVIEW_SAFETY_HEADING),
            ("b0004", "paragraph", REVIEW_SAFETY_BLOCK),
        ]
    )
    document_text = "".join(block["text"] for block in blocks)
    attempt = {
        "rank": 1,
        "anchor_id": "b0004",
        "concept": "Synthetic storage safety",
        "status": "discarded",
        "reason": "protected_section",
        "detail": "matched protected keyword(s): 安全性, 医療",
        "review_required": True,
        "mode": "addition",
        "addition": REVIEW_APPROVED_ADDITION,
        "grounding": ["synthetic grounding"],
        "original_text": REVIEW_SAFETY_BLOCK,
        "proposed_text": REVIEW_SAFETY_BLOCK + REVIEW_APPROVED_ADDITION,
        "applied_text": None,
        "diff": None,
        "checks": [
            {
                "name": "protected_section",
                "status": "failed",
                "detail": "matched protected keyword(s): 安全性, 医療",
            }
        ],
    }
    return {
        "source_id": REVIEW_SOURCE_ID,
        "text_chars": len(document_text),
        "extraction_fallback": False,
        "extraction": {"blocks": blocks, "extraction_fallback": False},
        "ranking": {
            "ranked_gaps": [
                {
                    "rank": 1,
                    "score": 4.0,
                    "selected": True,
                    "confidence": 0.8,
                    "gap": {
                        "concept": "Synthetic storage safety",
                        "explanation": "Synthetic gap explanation for the review drill.",
                        "rationale": "Synthetic rationale anchored in block b0004.",
                        "confidence": 0.8,
                        "anchor_id": "b0004",
                    },
                }
            ],
            "max_gaps": 5,
            "total_candidates": 1,
        },
        "edits": {
            "attempts": [attempt],
            "edited_anchor_ids": [],
            "review_required_anchor_ids": ["b0004"],
            "has_valid_edits": False,
        },
    }


def drill_review(root: Path, workdir: Path, *, run: Runner | None = None) -> CheckResult:
    """Drill ``qi_geo_review.py``: export -> approve -> apply on synthetic data."""
    runner = run or run_command
    check_id = "drill.review"
    label = "(a) 保護セクションのレビュー: export → approve → apply"
    hint = (
        "`benchmarks/live/qi_geo_review.py` と診断 JSON の形式を確認する"
        "（手順: docs/owner-runbook.md、protocol §11.10）"
    )
    experiments_dir = workdir / EXPERIMENTS_DIRNAME
    run_dir = experiments_dir / REVIEW_RUN_ID
    qi_dir = run_dir / "qi_geo"
    qi_dir.mkdir(parents=True, exist_ok=True)
    (qi_dir / "owner_check_review.json").write_text(
        json.dumps(_review_diagnostics(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    queue_path = run_dir / "qi_geo_review.yaml"
    candidate_path = run_dir / f"cbx_candidate_{REVIEW_RUN_ID}.txt"

    export_result = runner(
        [
            sys.executable,
            "benchmarks/live/qi_geo_review.py",
            "export",
            "--run-id",
            REVIEW_RUN_ID,
            "--experiments-dir",
            str(experiments_dir),
        ],
        cwd=root,
        timeout=120,
    )
    if export_result.returncode != 0:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"export が失敗: {_failure_detail(export_result)}",
            hint,
        )
    if not queue_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"export 後にレビューキューが無い: {queue_path}",
            hint,
        )
    queue_text = queue_path.read_text(encoding="utf-8")
    if "decision: pending" not in queue_text:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "レビューキューに decision: pending が見つからない",
            hint,
        )
    queue_path.write_text(
        queue_text.replace("decision: pending", "decision: approve", 1),
        encoding="utf-8",
    )

    apply_result = runner(
        [
            sys.executable,
            "benchmarks/live/qi_geo_review.py",
            "apply",
            "--run-id",
            REVIEW_RUN_ID,
            "--experiments-dir",
            str(experiments_dir),
        ],
        cwd=root,
        timeout=120,
    )
    if apply_result.returncode != 0:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"apply が失敗: {_failure_detail(apply_result)}",
            hint,
        )
    if not candidate_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"apply 後に候補文書が無い: {candidate_path}",
            hint,
        )
    candidate = candidate_path.read_text(encoding="utf-8")
    if REVIEW_APPROVED_ADDITION not in candidate:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "候補文書に承認した追記が含まれない",
            hint,
        )
    original = REVIEW_HEADING + REVIEW_PLAIN_BLOCK + REVIEW_SAFETY_HEADING + REVIEW_SAFETY_BLOCK
    if not candidate.startswith(REVIEW_HEADING) or len(candidate) <= len(original):
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "候補文書の元ブロック保持・文字数増加を確認できない",
            hint,
        )
    if "approved_applied=1" not in apply_result.stdout:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"apply のサマリに approved_applied=1 が無い: {_shorten(apply_result.stdout)}",
            hint,
        )
    return CheckResult(
        check_id,
        GROUP_DRILLS,
        label,
        STATUS_PASS,
        f"review_items=1 → approve → 候補文書 {len(candidate)} 文字（元 {len(original)} 文字）",
    )


def _write_synthetic_queries(path: Path) -> None:
    lines = [
        'target_url: "https://example.test/guide/substance/cbx"',
        'target_site: "https://example.test"',
        "queries:",
    ]
    for query, source, note in H1_QUERIES:
        lines.extend(
            [
                f'  - query: "{query}"',
                f"    source: {source}",
                f'    note: "{note}"',
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _h1_human_diagnostics() -> dict[str, Any]:
    return {
        "source_id": H1_HUMAN_SOURCE_ID,
        "ranking": {
            "ranked_gaps": [
                {
                    "rank": 1,
                    "score": 4.0,
                    "selected": True,
                    "confidence": 0.8,
                    "gap": {
                        "concept": "Synthetic gap one",
                        "explanation": "Synthetic explanation one.",
                        "rationale": "Synthetic rationale one.",
                        "anchor_id": "b0001",
                    },
                },
                {
                    "rank": 2,
                    "score": 3.5,
                    "selected": True,
                    "confidence": 0.7,
                    "gap": {
                        "concept": "Synthetic gap two",
                        "explanation": "Synthetic explanation two.",
                        "rationale": "Synthetic rationale two.",
                        "anchor_id": "b0002",
                    },
                },
            ],
            "max_gaps": 5,
            "total_candidates": 2,
        },
    }


def _fill_sheet(path: Path, answers: Mapping[str, str]) -> None:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    header = rows[0]
    query_index = header.index("query")
    covered_index = header.index("covered")
    for row in rows[1:]:
        row[covered_index] = answers[row[query_index]]
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(rows)


def drill_h1_human(root: Path, workdir: Path, *, run: Runner | None = None) -> CheckResult:
    """Drill ``qi_geo_h1_human.py``: export x2 -> filled CSV -> score."""
    runner = run or run_command
    check_id = "drill.h1_human"
    label = "(b) H1 人手判定: export（評価者 1・2）→ 合成 CSV → score"
    hint = (
        "`benchmarks/live/qi_geo_h1_human.py` とクエリセットを確認する"
        "（手順: docs/owner-runbook.md、protocol §11.11）"
    )
    experiments_dir = workdir / EXPERIMENTS_DIRNAME
    run_dir = experiments_dir / H1_HUMAN_RUN_ID
    qi_dir = run_dir / "qi_geo"
    qi_dir.mkdir(parents=True, exist_ok=True)
    (qi_dir / "owner_check_h1_human.json").write_text(
        json.dumps(_h1_human_diagnostics(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    queries_path = workdir / "synthetic_queries.yaml"
    _write_synthetic_queries(queries_path)

    for reviewer in ("1", "2"):
        export_result = runner(
            [
                sys.executable,
                "benchmarks/live/qi_geo_h1_human.py",
                "export",
                "--run-id",
                H1_HUMAN_RUN_ID,
                "--experiments-dir",
                str(experiments_dir),
                "--queries",
                str(queries_path),
                "--reviewer",
                reviewer,
            ],
            cwd=root,
            timeout=120,
        )
        if export_result.returncode != 0:
            return CheckResult(
                check_id,
                GROUP_DRILLS,
                label,
                STATUS_FAIL,
                f"export（reviewer {reviewer}）が失敗: {_failure_detail(export_result)}",
                hint,
            )
        sheet_path = run_dir / f"qi_geo_h1_human_r{reviewer}.csv"
        if not sheet_path.is_file():
            return CheckResult(
                check_id,
                GROUP_DRILLS,
                label,
                STATUS_FAIL,
                f"export 後にシートが無い: {sheet_path}",
                hint,
            )
        _fill_sheet(sheet_path, H1_ANSWERS[reviewer])
    candidates_path = run_dir / "qi_geo_h1_human_candidates.md"
    if not candidates_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"export 後に候補一覧が無い: {candidates_path}",
            hint,
        )

    score_result = runner(
        [
            sys.executable,
            "benchmarks/live/qi_geo_h1_human.py",
            "score",
            "--run-id",
            H1_HUMAN_RUN_ID,
            "--experiments-dir",
            str(experiments_dir),
            "--queries",
            str(queries_path),
        ],
        cwd=root,
        timeout=120,
    )
    if score_result.returncode != 0:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"score が失敗: {_failure_detail(score_result)}",
            hint,
        )
    score_path = run_dir / "qi_geo_h1_human_score.json"
    report_path = run_dir / "qi_geo_h1_human_report.md"
    if not score_path.is_file() or not report_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "score 後に score JSON または report.md が無い",
            hint,
        )
    try:
        score = json.loads(score_path.read_text(encoding="utf-8"))
        agreement = score["agreement"]
        reviewers = score["reviewers"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"score JSON を解釈できない: {type(exc).__name__}: {exc}",
            hint,
        )
    if agreement.get("queries") != len(H1_QUERIES) or "cohen_kappa" not in agreement:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "score JSON の queries 件数または cohen_kappa が期待と異なる",
            hint,
        )
    kappa = agreement.get("cohen_kappa")
    interpretation = agreement.get("cohen_kappa_interpretation")
    coverage1 = reviewers.get("1", {}).get("coverage")
    coverage2 = reviewers.get("2", {}).get("coverage")
    return CheckResult(
        check_id,
        GROUP_DRILLS,
        label,
        STATUS_PASS,
        f"queries={agreement.get('queries')} κ={kappa}（{interpretation}）"
        f" カバレッジ 評価者1={coverage1} / 評価者2={coverage2}",
    )


def _smoke_config_text(smoke_text: str, experiments_dir: Path) -> str:
    """Return ``configs/smoke.yaml`` with only ``experiments_dir`` redirected."""
    replacement = f"experiments_dir: {json.dumps(str(experiments_dir))}\n"
    lines: list[str] = []
    replaced = False
    for line in smoke_text.splitlines(keepends=True):
        if line.startswith("experiments_dir:"):
            lines.append(replacement)
            replaced = True
        else:
            lines.append(line)
    if not replaced:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(replacement)
    return "".join(lines)


def drill_smoke(root: Path, workdir: Path, *, run: Runner | None = None) -> CheckResult:
    """Drill the Fake LLM smoke run with a temporary experiments directory."""
    runner = run or run_command
    check_id = "drill.smoke"
    label = "(c) Fake LLM スモーク: benchmarks/runner.py --config configs/smoke.yaml"
    hint = (
        "GEO-Bench のローカルキャッシュ（README §11.4）とエラー内容を確認する"
        "（手順: docs/owner-runbook.md）"
    )
    smoke_path = root / "configs" / "smoke.yaml"
    if not smoke_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"設定ファイルが見つからない: {smoke_path}",
            hint,
        )
    experiments_dir = workdir / EXPERIMENTS_DIRNAME
    experiments_dir.mkdir(parents=True, exist_ok=True)
    config_path = workdir / "smoke.yaml"
    config_path.write_text(
        _smoke_config_text(smoke_path.read_text(encoding="utf-8"), experiments_dir),
        encoding="utf-8",
    )
    result = runner(
        [sys.executable, "benchmarks/runner.py", "--config", str(config_path)],
        cwd=root,
        timeout=300,
    )
    if result.returncode != 0:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"runner が失敗: {_failure_detail(result)}",
            hint,
        )
    match = re.search(r"run_id=(\S+)", result.stdout)
    if match is None:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"runner 出力に run_id が無い: {_shorten(result.stdout)}",
            hint,
        )
    run_id = match.group(1)
    run_dir = experiments_dir / run_id
    manifest_path = run_dir / "manifest.json"
    results_path = run_dir / "results.jsonl"
    if not manifest_path.is_file() or not results_path.is_file():
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "runner 実行後に manifest.json または results.jsonl が無い",
            hint,
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        records = [
            json.loads(line)
            for line in results_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except (OSError, json.JSONDecodeError) as exc:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"manifest/results を読めない: {exc}",
            hint,
        )
    if manifest.get("error"):
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            f"manifest に error が記録された: {manifest.get('error')}",
            hint,
        )
    cost = manifest.get("cost_usd")
    if cost != 0 or not records:
        return CheckResult(
            check_id,
            GROUP_DRILLS,
            label,
            STATUS_FAIL,
            "費用 0 または results レコードを確認できない"
            f"（cost_usd={cost!r}, records={len(records)}）",
            hint,
        )
    return CheckResult(
        check_id,
        GROUP_DRILLS,
        label,
        STATUS_PASS,
        f"run_id={run_id} manifest.json / results.jsonl（{len(records)} 件）・費用 0 USD",
    )


def drill_checks(root: Path, *, run: Runner | None = None) -> list[CheckResult]:
    """Run all three offline drills under one temporary directory."""
    runner = run or run_command
    results: list[CheckResult] = []
    drills: tuple[tuple[str, str, Callable[..., CheckResult], str], ...] = (
        (
            "drill.review",
            GROUP_DRILLS,
            drill_review,
            "(a) 保護セクションのレビュー: export → approve → apply",
        ),
        (
            "drill.h1_human",
            GROUP_DRILLS,
            drill_h1_human,
            "(b) H1 人手判定: export（評価者 1・2）→ 合成 CSV → score",
        ),
        (
            "drill.smoke",
            GROUP_DRILLS,
            drill_smoke,
            "(c) Fake LLM スモーク: benchmarks/runner.py --config configs/smoke.yaml",
        ),
    )
    with tempfile.TemporaryDirectory(prefix="owner_check_") as tmp:
        base = Path(tmp)
        for check_id, group, func, label in drills:
            workdir = base / check_id.replace(".", "_")
            try:
                result = func(root, workdir, run=runner)
            except Exception as exc:  # noqa: BLE001 - report any drill failure
                result = CheckResult(
                    check_id,
                    group,
                    label,
                    STATUS_FAIL,
                    f"例外: {type(exc).__name__}: {exc}",
                    "docs/owner-runbook.md の「⑤ うまくいかないとき」を確認する",
                )
            results.append(result)
    return results


# --- orchestration and output ----------------------------------------------


def next_steps(checks: Sequence[CheckResult]) -> list[str]:
    """Return the per-failure next actions, or the happy-path pointer."""
    steps = [
        f"{check.id}: {check.hint or check.label + ' の失敗を解消する'}"
        for check in checks
        if check.failed
    ]
    if steps:
        return steps
    return ["すべて ✅。docs/owner-runbook.md の「② 安い順の実測メニュー」へ進む。"]


def build_payload(
    checks: Sequence[CheckResult], experiments: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    counts = {
        STATUS_PASS: sum(1 for check in checks if check.status == STATUS_PASS),
        STATUS_FAIL: sum(1 for check in checks if check.status == STATUS_FAIL),
        STATUS_SKIP: sum(1 for check in checks if check.status == STATUS_SKIP),
    }
    return {
        "tool": "owner_check",
        "version": 1,
        "offline": True,
        "cost_usd": 0.0,
        "ok": counts[STATUS_FAIL] == 0,
        "counts": counts,
        "checks": [check.to_dict() for check in checks],
        "experiments": [dict(entry) for entry in experiments],
        "next_steps": next_steps(checks),
        "owner_next_steps": list(OWNER_NEXT_STEPS),
    }


def format_human(checks: Sequence[CheckResult], experiments: Sequence[Mapping[str, Any]]) -> str:
    """Render the human-readable Japanese report."""
    payload = build_payload(checks, experiments)
    symbols = {STATUS_PASS: "✅", STATUS_FAIL: "❌", STATUS_SKIP: "⏭"}
    lines: list[str] = [
        "QI-GEO オーナーチェック（オフライン・費用 0・API キー不要）",
        "",
    ]
    for group in GROUP_ORDER:
        group_checks = [check for check in checks if check.group == group]
        if not group_checks:
            continue
        lines.append(GROUP_TITLES[group])
        for check in group_checks:
            symbol = symbols.get(check.status, "?")
            detail = f": {check.detail}" if check.detail else ""
            lines.append(f"{symbol} {check.label}{detail}")
            if check.id == "experiments.status":
                for entry in experiments:
                    lines.append(f"   - {format_experiment_line(entry)}")
        lines.append("")
    counts = payload["counts"]
    lines.append(
        f"結果: ✅ {counts[STATUS_PASS]} / ❌ {counts[STATUS_FAIL]} / ⏭ {counts[STATUS_SKIP]}"
    )
    lines.append("")
    lines.append("次にやること:")
    for index, step in enumerate(payload["next_steps"], start=1):
        lines.append(f"{index}. {step}")
    lines.append("")
    lines.append("オーナーの次の一歩:")
    for step in OWNER_NEXT_STEPS:
        lines.append(f"- {step}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Owner-facing offline check: environment, configurations, experiments "
            "status and offline tool drills (no API key, cost 0)."
        )
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the result as machine-readable JSON",
    )
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="skip the pytest -q verification command",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="repository root (default: this repository)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python tools/owner_check.py``."""
    args = build_parser().parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    checks: list[CheckResult] = []
    checks.extend(environment_checks(root, skip_tests=args.skip_tests))
    checks.extend(config_checks(root))
    experiments, experiments_check = collect_experiments(root)
    checks.append(experiments_check)
    checks.extend(drill_checks(root))
    payload = build_payload(checks, experiments)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_human(checks, experiments))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
