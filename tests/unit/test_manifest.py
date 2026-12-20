"""Tests for the run manifest collection and writing (T3-4).

Every test runs offline with sockets blocked and uses temporary Git
repositories for repository-state scenarios so no real commit is needed.
"""

from __future__ import annotations

import json
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest

from qigeo import manifest as manifest_module
from qigeo.manifest import (
    MANIFEST_FIELDS,
    MANIFEST_FILENAME,
    UPSTREAM_COMMIT,
    RunManifest,
    collect_environment,
    detect_git_state,
    sha256_file,
    write_manifest,
)

ENV_KEYS = {
    "git_sha",
    "dirty",
    "python_version",
    "uv_lock_sha256",
    "upstream_commit",
}


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


def _make_manifest(**overrides: Any) -> RunManifest:
    values: dict[str, Any] = {
        "run_id": "20261220T000000Z-deadbeef",
        "started_at": "2026-12-20T00:00:00+00:00",
        "finished_at": "2026-12-20T00:00:01+00:00",
        "git_sha": "a" * 40,
        "dirty": False,
        "python_version": "3.12.0",
        "uv_lock_sha256": "b" * 64,
        "upstream_commit": UPSTREAM_COMMIT,
        "dataset_id": "GEO-Optim/geo-bench",
        "dataset_revision": "d" * 40,
        "config": {"model": "test-model", "n": 5},
        "model": "test-model",
        "temperature": 0.7,
        "n": 5,
        "seed": 42,
        "usage_total": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "cost_usd": 0.0,
        "wall_time_sec": 0.25,
    }
    values.update(overrides)
    return RunManifest(**values)


def test_initial_repo_without_commit_reports_none_sha_and_dirty_true(tmp_path: Path) -> None:
    """初回コミット前のリポジトリは git_sha=None・dirty=True でクラッシュしない。"""
    repo = _init_repo(tmp_path)
    (repo / "untracked.txt").write_text("hello\n", encoding="utf-8")

    git_sha, dirty = detect_git_state(repo)

    assert git_sha is None
    assert dirty is True


def test_committed_repo_clean_is_false_and_changes_make_dirty_true(tmp_path: Path) -> None:
    """コミット後の通常リポジトリで clean→False、変更・未追跡で True になる。"""
    repo = _init_repo(tmp_path)
    (repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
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
    assert len(head) == 40

    assert detect_git_state(repo) == (head, False)

    (repo / "untracked.txt").write_text("new\n", encoding="utf-8")
    assert detect_git_state(repo) == (head, True)
    (repo / "untracked.txt").unlink()
    assert detect_git_state(repo) == (head, False)

    (repo / "tracked.txt").write_text("v2\n", encoding="utf-8")
    assert detect_git_state(repo) == (head, True)


def test_collect_environment_uses_repo_root_uv_lock_and_upstream_constant(tmp_path: Path) -> None:
    """collect_environment が uv.lock の SHA-256 と固定上流コミットを返す。"""
    repo = _init_repo(tmp_path)
    (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")

    environment = collect_environment(repo)

    assert set(environment) == ENV_KEYS
    assert environment["git_sha"] is None
    assert environment["dirty"] is True
    assert environment["python_version"]
    assert environment["uv_lock_sha256"] == sha256_file(repo / "uv.lock")
    assert environment["upstream_commit"] == UPSTREAM_COMMIT
    assert UPSTREAM_COMMIT == "c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888"


def test_collect_environment_defaults_to_this_repository() -> None:
    """既定の repo_root では実リポジトリの uv.lock と Git 状態を記録する。"""
    environment = collect_environment()

    assert set(environment) == ENV_KEYS
    assert environment["upstream_commit"] == UPSTREAM_COMMIT
    assert environment["python_version"]
    assert environment["uv_lock_sha256"] == sha256_file(manifest_module.REPO_ROOT / "uv.lock")
    git_sha = environment["git_sha"]
    assert git_sha is None or (isinstance(git_sha, str) and len(git_sha) == 40)
    assert isinstance(environment["dirty"], bool)


def test_run_manifest_to_dict_has_all_fields_and_optional_error() -> None:
    """to_dict は必須フィールドをすべて持ち、error は失敗時のみ含む。"""
    manifest = _make_manifest()

    success = manifest.to_dict()
    assert tuple(success) == MANIFEST_FIELDS
    assert "error" not in success

    failed = _make_manifest(error="RuntimeError: boom").to_dict()
    assert tuple(failed) == (*MANIFEST_FIELDS, "error")
    assert failed["error"] == "RuntimeError: boom"


def test_write_manifest_writes_json_atomically(tmp_path: Path) -> None:
    """write_manifest は manifest.json を JSON で書き、一時ファイルを残さない。"""
    target = tmp_path / "run" / MANIFEST_FILENAME
    manifest = _make_manifest(error="ValueError: partial")

    returned = write_manifest(target, manifest)

    assert returned == target
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data == manifest.to_dict()
    assert data["error"] == "ValueError: partial"
    assert sorted(path.name for path in target.parent.iterdir()) == [MANIFEST_FILENAME]


def test_write_manifest_failure_keeps_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """書き込み途中で失敗しても既存 manifest を壊さず一時ファイルを消す。"""
    target = tmp_path / MANIFEST_FILENAME
    write_manifest(target, _make_manifest())
    original = target.read_text(encoding="utf-8")

    def _fail(*args: Any, **kwargs: Any) -> None:
        raise OSError("simulated manifest crash")

    monkeypatch.setattr(manifest_module.os, "replace", _fail)

    with pytest.raises(OSError, match="simulated manifest crash"):
        write_manifest(target, _make_manifest(run_id="replacement"))

    assert target.read_text(encoding="utf-8") == original
    assert sorted(path.name for path in tmp_path.iterdir()) == [MANIFEST_FILENAME]
