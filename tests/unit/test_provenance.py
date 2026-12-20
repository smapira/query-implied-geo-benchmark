"""Tests for upstream provenance pinning (T2-1).

Covers the four scenarios in docs/implementation-plan.md T2-1:
1. every vendored file matches UPSTREAM.md -> exit 0,
2. one modified file in a temporary copy -> exit 1 and the file name is printed,
3. LICENSE is byte-identical to upstream (SHA-256),
4. THIRD_PARTY_NOTICES.md records URL, commit, license, and modifications.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GEOPTIM_DIR = REPO_ROOT / "third_party" / "geo_optim"
VERIFY_SCRIPT = REPO_ROOT / "tools" / "verify_provenance.py"
NOTICES_PATH = REPO_ROOT / "THIRD_PARTY_NOTICES.md"

UPSTREAM_REPO_URL = "https://github.com/GEO-optim/GEO"
UPSTREAM_COMMIT = "c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888"
UPSTREAM_LICENSE_SHA256 = "1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6"


def _run_verify(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VERIFY_SCRIPT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _copy_vendored_tree(destination: Path) -> None:
    shutil.copytree(
        GEOPTIM_DIR,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
    )


def test_verify_provenance_exits_zero_for_all_vendored_files() -> None:
    """全 vendored ファイルの SHA-256 が UPSTREAM.md と一致し exit 0。"""
    result = _run_verify()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK:" in result.stdout


def test_verify_provenance_exits_one_for_modified_file(tmp_path: Path) -> None:
    """1 ファイル改変の一時コピーで exit 1 になり、ファイル名が出力される。"""
    copied_root = tmp_path / "geo_optim"
    _copy_vendored_tree(copied_root)
    modified = copied_root / "metrics_objective.py"
    original_bytes = modified.read_bytes()
    original_digest = hashlib.sha256(original_bytes).hexdigest()
    modified.write_bytes(original_bytes + b"\n# modified in test copy\n")

    result = _run_verify("--root", str(copied_root))

    assert result.returncode == 1
    assert "metrics_objective.py" in result.stdout
    assert "sha256 mismatch" in result.stdout
    # The real vendored file must not be modified by this test.
    actual = hashlib.sha256((GEOPTIM_DIR / "metrics_objective.py").read_bytes()).hexdigest()
    assert actual == original_digest


def test_vendored_license_matches_upstream_sha256() -> None:
    """third_party/geo_optim/LICENSE の内容が上流と一致（改行コード差のみ許容）。"""
    license_path = GEOPTIM_DIR / "LICENSE"
    data = license_path.read_bytes()
    crlf = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    assert hashlib.sha256(crlf).hexdigest() == UPSTREAM_LICENSE_SHA256


def test_third_party_notices_records_attribution_and_modifications() -> None:
    """THIRD_PARTY_NOTICES.md に URL・コミット・ライセンス・変更の有無が記載されている。"""
    notices = NOTICES_PATH.read_text(encoding="utf-8")
    assert UPSTREAM_REPO_URL in notices
    assert UPSTREAM_COMMIT in notices
    assert "Apache-2.0" in notices
    assert "Apache License 2.0" in notices
    assert "変更の有無" in notices
    assert "変更あり" in notices
    assert "CC BY-SA 4.0" in notices
    assert "含まない" in notices
