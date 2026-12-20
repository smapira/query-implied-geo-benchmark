"""Experiment manifest collection and persistence (T3-4).

A manifest records the environment and run conditions of one benchmark run
so an experiment can be traced and reproduced (``docs/implementation-plan.md``
§3 C7, ``documents/plan.md`` §8). :func:`collect_environment` gathers the
repository state without requiring a first Git commit, and
:func:`write_manifest` saves a :class:`RunManifest` as JSON atomically.

Collected environment fields:

- ``git_sha``: ``git rev-parse --verify HEAD``. Repositories before their
  first commit (or non-Git directories) yield ``None`` instead of failing.
- ``dirty``: ``True`` when ``git status --porcelain`` prints anything,
  including untracked files. Before the first commit the worktree therefore
  reports ``True`` once any file exists.
- ``python_version``: ``platform.python_version()``.
- ``uv_lock_sha256``: SHA-256 of ``<repo>/uv.lock``, or ``None`` if missing.
- ``upstream_commit``: pinned upstream GEO-optim/GEO commit
  (:data:`UPSTREAM_COMMIT`).

The manifest body always contains :data:`MANIFEST_FIELDS`. The optional
``error`` field is included only when the run failed (a
``"<ExceptionType>: <message>"`` string).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

UPSTREAM_COMMIT = "c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888"
MANIFEST_FILENAME = "manifest.json"
REPO_ROOT = Path(__file__).resolve().parents[2]

MANIFEST_FIELDS: tuple[str, ...] = (
    "run_id",
    "started_at",
    "finished_at",
    "git_sha",
    "dirty",
    "python_version",
    "uv_lock_sha256",
    "upstream_commit",
    "dataset_id",
    "dataset_revision",
    "config",
    "model",
    "temperature",
    "n",
    "seed",
    "usage_total",
    "cost_usd",
    "wall_time_sec",
)


def sha256_file(path: str | os.PathLike[str]) -> str:
    """Return the lowercase hex SHA-256 digest of *path*."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_git(repo_root: Path, *args: str) -> tuple[int, str]:
    """Run ``git <args>`` in *repo_root*, returning ``(returncode, stdout)``."""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, ValueError):
        return 127, ""
    return completed.returncode, completed.stdout


def detect_git_state(
    repo_root: str | os.PathLike[str] | None = None,
) -> tuple[str | None, bool]:
    """Return ``(git_sha, dirty)`` for *repo_root* without raising.

    ``git_sha`` is ``None`` when ``HEAD`` cannot be resolved (for example a
    repository with no commits yet). ``dirty`` is ``True`` when ``git status
    --porcelain`` reports any change or untracked file; if Git itself is
    unavailable or the directory is not a repository, ``dirty`` is ``False``.
    """
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    sha_code, sha_out = _run_git(root, "rev-parse", "--verify", "HEAD")
    git_sha = sha_out.strip() if sha_code == 0 and sha_out.strip() else None
    status_code, status_out = _run_git(root, "status", "--porcelain")
    dirty = bool(status_out.strip()) if status_code == 0 else False
    return git_sha, dirty


def collect_environment(
    repo_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Collect the environment fields recorded in every manifest.

    Returns a mapping with ``git_sha``, ``dirty``, ``python_version``,
    ``uv_lock_sha256`` and ``upstream_commit``. ``repo_root`` defaults to the
    repository containing this module.
    """
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    git_sha, dirty = detect_git_state(root)
    uv_lock = root / "uv.lock"
    return {
        "git_sha": git_sha,
        "dirty": dirty,
        "python_version": platform.python_version(),
        "uv_lock_sha256": sha256_file(uv_lock) if uv_lock.is_file() else None,
        "upstream_commit": UPSTREAM_COMMIT,
    }


@dataclass(frozen=True)
class RunManifest:
    """Serializable manifest of one benchmark run.

    All fields are required except ``error``, which is set when the run failed
    partway through. ``usage_total`` is a mapping with ``prompt_tokens``,
    ``completion_tokens`` and ``total_tokens`` keys. ``cost_usd`` is ``None``
    when a billable model has no pricing entry (see ``benchmarks.metrics.cost``).
    """

    run_id: str
    started_at: str
    finished_at: str
    git_sha: str | None
    dirty: bool
    python_version: str
    uv_lock_sha256: str | None
    upstream_commit: str
    dataset_id: str
    dataset_revision: str
    config: dict[str, Any]
    model: str
    temperature: float
    n: int
    seed: int | None
    usage_total: dict[str, int]
    cost_usd: float | None
    wall_time_sec: float
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the manifest as a JSON-compatible dict in field order."""
        data: dict[str, Any] = {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "git_sha": self.git_sha,
            "dirty": self.dirty,
            "python_version": self.python_version,
            "uv_lock_sha256": self.uv_lock_sha256,
            "upstream_commit": self.upstream_commit,
            "dataset_id": self.dataset_id,
            "dataset_revision": self.dataset_revision,
            "config": self.config,
            "model": self.model,
            "temperature": self.temperature,
            "n": self.n,
            "seed": self.seed,
            "usage_total": dict(self.usage_total),
            "cost_usd": self.cost_usd,
            "wall_time_sec": self.wall_time_sec,
        }
        if self.error is not None:
            data["error"] = self.error
        return data


def write_manifest(path: str | os.PathLike[str], manifest: RunManifest) -> Path:
    """Write *manifest* to *path* atomically as pretty-printed JSON.

    The file is written to a temporary sibling and published with
    :func:`os.replace`, so a crash cannot leave a truncated manifest.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest.to_dict(), handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


__all__ = [
    "MANIFEST_FIELDS",
    "MANIFEST_FILENAME",
    "REPO_ROOT",
    "UPSTREAM_COMMIT",
    "RunManifest",
    "collect_environment",
    "detect_git_state",
    "sha256_file",
    "write_manifest",
]
