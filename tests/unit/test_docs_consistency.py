"""Tests for the documentation consistency checker (issue #31).

Each rule of ``tools/check_docs_consistency.py`` is exercised on a synthetic
repository (no network), and the real repository documents are pinned to zero
violations.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.check_docs_consistency import (
    Violation,
    check_docs_consistency,
    target_documents,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECK_SCRIPT = REPO_ROOT / "tools" / "check_docs_consistency.py"

MINIMAL_PROTOCOL = """# プロトコル

## 1. 目的

### 1.1 何を測るか

## 2. 手順
"""

MINIMAL_AGENTS = """# AGENTS

## 3. 現在の状況

### 3.4 issue の状況

完了・クローズ済み:
- #1〜#7: 初期フェーズ

オープン（`human-action` ラベル）:
- #10 何かしらの作業

### 3.5 次に優先する未実施項目

1. **#10 何かしらの作業**
"""

MINIMAL_SCHEDULE = """# スケジュール

## 2.2 次期検証フェーズ（直列順、issue #1〜#7）

| # | 状態 | タスク |
|---|---|---|
| R1 | 完了 | 何か |

## 2.3 オーナー検証恒久対応フェーズ（直列順、issue #10）

| # | 状態 | タスク（issue） |
|---|---|---|
| S1 | 未着手 | 何か（#10） |

- 全体ゴールは #10。
"""


def _make_repo(root: Path) -> Path:
    (root / "documents").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text(MINIMAL_AGENTS, encoding="utf-8")
    (root / "documents" / "schedule.md").write_text(MINIMAL_SCHEDULE, encoding="utf-8")
    (root / "docs" / "live-validation-protocol.md").write_text(MINIMAL_PROTOCOL, encoding="utf-8")
    return root


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _kinds(violations: Sequence[Violation]) -> list[str]:
    return [violation.kind for violation in violations]


def test_real_repository_documents_have_no_violations() -> None:
    """実ドキュメント（AGENTS.md / README.md / documents / docs）は 0 件。"""
    assert check_docs_consistency(REPO_ROOT) == []


def test_cli_exits_zero_and_prints_ok(tmp_path: Path) -> None:
    """CLI は 0 件なら OK: を出して exit 0。"""
    root = _make_repo(tmp_path / "repo")
    result = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK:" in result.stdout


def test_cli_exits_one_and_lists_violations(tmp_path: Path) -> None:
    """CLI は違反があれば種類・ファイル・行・内容を出して exit 1。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "docs/broken.md", "[missing](no-such-file.md)\n")
    result = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "FAIL: リンク切れ: docs/broken.md:1:" in result.stdout


def test_relative_links_point_to_existing_files(tmp_path: Path) -> None:
    """相対リンク（アンカー付き含む、配置ディレクトリ基準）は存在すれば通る。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "documents/guide.md", "本文\n")
    _write(root, "docs/other.md", "本文\n")
    _write(
        root,
        "docs/page.md",
        "[ガイド](../documents/guide.md)\n"
        "[アンカー](other.md#section)\n"
        "[外部](https://example.com/page)\n"
        "[見出しのみ](#local)\n"
        "[生成物](experiments/<run_id>/manifest.json)\n",
    )
    assert check_docs_consistency(root) == []


def test_broken_relative_link_is_reported(tmp_path: Path) -> None:
    """存在しないリンク先はリンク切れとして報告される。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "docs/page.md", "本文\n[無い](../documents/missing.md#x)\n")
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["リンク切れ"]
    assert violations[0].file == "docs/page.md"
    assert violations[0].line == 2
    assert "missing.md" in violations[0].message


def test_backticked_paths_must_exist(tmp_path: Path) -> None:
    """バッククォートのリポジトリパスが無ければパス無し。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "docs/page.md", "参照: `benchmarks/missing.py`\n")
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["パス無し"]
    assert violations[0].line == 1
    assert "benchmarks/missing.py" in violations[0].message


def test_existing_backticked_paths_with_suffixes_pass(tmp_path: Path) -> None:
    """存在するパスは :行 や ::symbol を外して照合し通る。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "tests/unit/test_x.py", "def test_a() -> None:\n    pass\n")
    _write(root, "src/qigeo/mod.py", "")
    _write(
        root,
        "docs/page.md",
        "`tests/unit/test_x.py` と `tests/unit/test_x.py:1` と\n"
        "`tests/unit/test_x.py::test_a` と `src/qigeo/mod.py`\n",
    )
    assert check_docs_consistency(root) == []


def test_backtick_exclusions_are_skipped(tmp_path: Path) -> None:
    """テンプレート・グロブ・省略・生成物・計画成果物・削除済み・上流パスは除外。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "docs/page.md",
        "`experiments/<run_id>/manifest.json`\n"
        "`configs/*.yaml`\n"
        "`benchmarks/...`\n"
        "`benchmarks/runner.py --config configs/smoke.yaml`\n"
        "`configs/geobench-qi-geo.yaml`\n"
        "`src/utils.py` は上流のパスである\n"
        "`docs/GEO/README.md` は上流のパスである\n"
        "`benchmarks/old_removed.py` は削除した\n",
    )
    assert check_docs_consistency(root) == []


def test_fenced_code_blocks_are_not_checked(tmp_path: Path) -> None:
    """フェンス内のリンク・パスは検査しない。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "docs/page.md",
        "```sh\n# [x](missing.md) `benchmarks/missing.py`\n```\n",
    )
    assert check_docs_consistency(root) == []


def test_section_references_must_exist(tmp_path: Path) -> None:
    """protocol 内の §x.y は実在する見出し番号を指す。"""
    root = _make_repo(tmp_path / "repo")
    protocol = "docs/live-validation-protocol.md"
    _write(
        root,
        protocol,
        MINIMAL_PROTOCOL + "\n§1 と §1.1 は実在。§9.9 は存在しない。\n",
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["節参照"]
    assert "§9.9" in violations[0].message
    assert violations[0].file == protocol


def test_section_references_to_other_documents_use_their_headings(tmp_path: Path) -> None:
    """同じ行で別ドキュメントを指す § は、その文書の見出しと照合する。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "README.md", "# README\n\n## 12. 実行方法\n\n### 12.4 例\n")
    protocol = "docs/live-validation-protocol.md"
    _write(
        root,
        protocol,
        MINIMAL_PROTOCOL + "\n`README.md` §12.4 は実在。§12.9 は無い。\n",
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["節参照"]
    assert "§12.9" in violations[0].message
    assert "README.md" in violations[0].message


def test_section_references_outside_protocol_are_not_checked(tmp_path: Path) -> None:
    """protocol 以外の § 参照は対象外。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "docs/other.md", "`docs/live-validation-protocol.md` §99.9 を参照。\n")
    assert check_docs_consistency(root) == []


def test_matching_issue_lists_pass(tmp_path: Path) -> None:
    """AGENTS.md §3.4 と schedule.md §2.3 の issue が整合していれば通る。"""
    root = _make_repo(tmp_path / "repo")
    assert check_docs_consistency(root) == []


def test_completed_s_row_must_be_closed_in_agents(tmp_path: Path) -> None:
    """S 表で完了の行の issue が AGENTS.md §3.4 のオープンにだけあると失敗。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "documents/schedule.md",
        MINIMAL_SCHEDULE.replace("| S1 | 未着手 |", "| S1 | 完了 |"),
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["issue 一覧"]
    assert "完了済み一覧に無い" in violations[0].message
    assert "#10" in violations[0].message


def test_pending_s_row_must_be_open_in_agents(tmp_path: Path) -> None:
    """S 表で未完了の行の issue が AGENTS.md §3.4 の完了済みだけにあると失敗。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "AGENTS.md",
        MINIMAL_AGENTS.replace(
            "- #1〜#7: 初期フェーズ",
            "- #1〜#7: 初期フェーズ\n- #10 恒久対応",
        )
        .replace("- #10 何かしらの作業\n", "")
        .replace("1. **#10 何かしらの作業**", "1. **未着手の項目なし**"),
    )
    violations = check_docs_consistency(root)
    assert [violation.kind for violation in violations] == ["issue 一覧"]
    assert "オープン一覧に無い" in violations[0].message
    assert "#10" in violations[0].message


def test_issue_only_in_schedule_is_reported(tmp_path: Path) -> None:
    """schedule.md §2.3 だけに載る issue は不一致として報告される。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "documents/schedule.md",
        MINIMAL_SCHEDULE + "\n- 追加タスクは #12。\n",
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["issue 一覧"]
    assert "#12" in violations[0].message


def test_issue_only_in_agents_is_reported(tmp_path: Path) -> None:
    """AGENTS.md §3.4 だけに載るオープン issue は不一致として報告される。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "AGENTS.md",
        MINIMAL_AGENTS.replace(
            "オープン（`human-action` ラベル）:\n- #10 何かしらの作業",
            "オープン（`human-action` ラベル）:\n- #10 何かしらの作業\n- #13 別の作業",
        ),
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["issue 一覧"]
    assert "#13" in violations[0].message


def test_r_table_issue_must_be_closed_in_agents(tmp_path: Path) -> None:
    """R 表（§2.2）の issue が AGENTS.md §3.4 の完了済み一覧に無いと失敗。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "AGENTS.md",
        MINIMAL_AGENTS.replace("#1〜#7", "#1〜#6"),
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["issue 一覧"]
    assert "#7" in violations[0].message


def test_priority_issue_must_be_in_open_list(tmp_path: Path) -> None:
    """§3.5 の issue が §3.4 のオープン一覧に無いと失敗。"""
    root = _make_repo(tmp_path / "repo")
    _write(
        root,
        "AGENTS.md",
        MINIMAL_AGENTS.replace(
            "1. **#10 何かしらの作業**",
            "1. **#10 何かしらの作業**\n2. **#99 未知の項目**",
        ),
    )
    violations = check_docs_consistency(root)
    assert _kinds(violations) == ["issue 一覧"]
    assert "#99" in violations[0].message


def test_out_of_scope_documents_are_not_checked(tmp_path: Path) -> None:
    """THIRD_PARTY_NOTICES.md と third_party/ は対象外。"""
    root = _make_repo(tmp_path / "repo")
    _write(root, "THIRD_PARTY_NOTICES.md", "[x](missing.md)\n`benchmarks/missing.py`\n")
    _write(root, "third_party/geo_optim/UPSTREAM.md", "[x](missing.md)\n")
    relatives = [rel.as_posix() for rel in target_documents(root)]
    assert "THIRD_PARTY_NOTICES.md" not in relatives
    assert all(not rel.startswith("third_party/") for rel in relatives)
    assert check_docs_consistency(root) == []
