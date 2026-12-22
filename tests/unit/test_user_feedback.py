"""Tests for the user feedback format and summarizer (issue #40).

Every test runs offline with sockets blocked. The committed template and example
sheets are read from ``configs/``; synthetic sheets are written to ``tmp_path``.
"""

from __future__ import annotations

import socket
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live.user_feedback import (
    FeedbackError,
    load_feedback,
    main,
    summarize_feedbacks,
    validate_feedback,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_PATH = REPO_ROOT / "configs" / "user-feedback-template.yaml"
EXAMPLE_PATH = REPO_ROOT / "configs" / "user-feedback-example.yaml"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _document() -> dict[str, Any]:
    """Return a minimal valid feedback sheet."""
    return {
        "schema_version": 1,
        "feedback_id": "f-001",
        "date": "2026-12-23",
        "tester": "anonymous-1",
        "role": "content_editor",
        "run_id": "20261223T000000Z-00000000",
        "tool_commit": "abc1234",
        "usage": {"target_kind": "sample", "flags": ["optimize"], "page_public": False},
        "overall": {
            "usefulness": 4,
            "would_use_again": "yes",
            "most_useful_layer": "intents",
            "comment": "役に立った",
        },
        "intents": [
            {
                "item": 1,
                "text": "素材Xの安全性",
                "is_intent": "yes",
                "would_search": "yes",
                "already_in_headings": "no",
                "note": "",
            }
        ],
        "gaps": [
            {
                "item": 1,
                "text": "安全性試験",
                "grounded": "yes",
                "already_present": "no",
                "is_missing": "yes",
                "note": "",
            }
        ],
        "proposals": [
            {
                "item": 1,
                "text": "追記案",
                "decision": "approve",
                "reason": "grounded",
                "note": "",
            }
        ],
        "missed_intents": ["原料の産地"],
        "actual_queries": ["素材X 安全性"],
        "other_comments": "",
    }


def _write(tmp_path: Path, document: Any, name: str = "feedback.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return path


# --- committed files -------------------------------------------------------


def test_template_has_the_schema_top_level_keys() -> None:
    """記入シートのテンプレートが schema のトップレベルキーをすべて持つ。"""
    raw = yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8"))

    assert set(raw) == {
        "schema_version",
        "feedback_id",
        "date",
        "tester",
        "role",
        "run_id",
        "tool_commit",
        "usage",
        "overall",
        "intents",
        "gaps",
        "proposals",
        "missed_intents",
        "actual_queries",
        "other_comments",
    }
    assert raw["schema_version"] == 1
    assert set(raw["usage"]) == {"target_kind", "flags", "page_public"}
    assert set(raw["overall"]) == {"usefulness", "would_use_again", "most_useful_layer", "comment"}


def test_example_feedback_file_is_valid() -> None:
    """configs/user-feedback-example.yaml が形式を満たす。"""
    document = load_feedback(EXAMPLE_PATH)

    assert document["feedback_id"] == "example-001"
    assert document["usage"]["target_kind"] == "sample"
    assert document["overall"]["usefulness"] == 4
    assert len(document["intents"]) == 2
    assert document["proposals"][0]["decision"] == "approve"


# --- validation ------------------------------------------------------------


def test_valid_document_passes() -> None:
    validate_feedback(_document())


@pytest.mark.parametrize("missing_key", ["run_id", "overall", "actual_queries"])
def test_missing_top_level_key_is_rejected(missing_key: str) -> None:
    document = _document()
    del document[missing_key]

    with pytest.raises(FeedbackError, match="missing key"):
        validate_feedback(document)


def test_unknown_top_level_key_is_rejected() -> None:
    document = _document()
    document["page_title"] = "should not be here"

    with pytest.raises(FeedbackError, match="unknown key"):
        validate_feedback(document)


def test_invalid_enum_and_range_values_are_rejected() -> None:
    document = _document()
    document["intents"][0]["would_search"] = "maybe"
    with pytest.raises(FeedbackError, match="would_search"):
        validate_feedback(document)

    document = _document()
    document["overall"]["usefulness"] = 6
    with pytest.raises(FeedbackError, match="usefulness"):
        validate_feedback(document)

    document = _document()
    document["overall"]["usefulness"] = True
    with pytest.raises(FeedbackError, match="usefulness"):
        validate_feedback(document)

    document = _document()
    document["proposals"][0]["reason"] = "made_up"
    with pytest.raises(FeedbackError, match="reason"):
        validate_feedback(document)

    document = _document()
    document["date"] = "2026/12/23"
    with pytest.raises(FeedbackError, match="date"):
        validate_feedback(document)


def test_unknown_flag_is_rejected() -> None:
    document = _document()
    document["usage"]["flags"] = ["optimize", "turbo"]

    with pytest.raises(FeedbackError, match="unknown flag"):
        validate_feedback(document)


def test_duplicate_item_numbers_are_rejected() -> None:
    document = _document()
    duplicate = deepcopy(document["intents"][0])
    document["intents"].append(duplicate)

    with pytest.raises(FeedbackError, match="duplicate item number"):
        validate_feedback(document)


def test_personal_data_is_not_part_of_the_schema() -> None:
    """テンプレートに氏名・連絡先・URL の欄を置かない（スキーマで拒否される）。"""
    raw = yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8"))
    assert "email" not in raw
    assert "url" not in raw
    assert "name" not in raw

    document = _document()
    document["email"] = "someone@example.com"
    with pytest.raises(FeedbackError, match="unknown key"):
        validate_feedback(document)


# --- summarizer ------------------------------------------------------------


def test_summarize_counts_judgments() -> None:
    first = _document()
    second = _document()
    second["feedback_id"] = "f-002"
    second["overall"]["usefulness"] = 2
    second["overall"]["would_use_again"] = "no"
    second["proposals"][0]["decision"] = "reject"
    second["proposals"][0]["reason"] = "rewording"
    second["missed_intents"] = ["原料の産地", "保管方法"]
    second["actual_queries"] = ["素材X 保管"]

    summary = summarize_feedbacks([first, second])

    assert "シート数: 2" in summary
    assert "usefulness（1〜5 の平均） | 3.00" in summary
    assert "`is_intent` | yes: 2" in summary
    assert "approve 率（approve / (approve + reject)） | 50.0%（1/2）" in summary
    assert "`reason`" in summary and "rewording: 1" in summary
    assert "- 原料の産地" in summary
    assert "- 保管方法" in summary
    assert "- 素材X 保管" in summary
    assert "`f-001`: 役に立った" in summary


def test_summarize_handles_empty_lists() -> None:
    document = _document()
    document["intents"] = []
    document["gaps"] = []
    document["proposals"] = []
    document["missed_intents"] = []
    document["actual_queries"] = []
    document["overall"]["comment"] = ""
    document["other_comments"] = ""

    summary = summarize_feedbacks([document])

    assert "§2 推定検索意図" in summary and "回答なし。" in summary
    assert "読み方と限界" in summary


# --- CLI -------------------------------------------------------------------


def test_cli_validate_and_summarize(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = _write(tmp_path, _document(), "good.yaml")
    output = tmp_path / "summary.md"

    assert main(["validate", str(good)]) == 0
    assert f"OK: {good}" in capsys.readouterr().out

    assert main(["summarize", str(good), "--output", str(output)]) == 0
    assert "summary written" in capsys.readouterr().out
    assert "シート数: 1" in output.read_text(encoding="utf-8")

    assert main(["summarize", str(good)]) == 0
    assert "# ユーザーフィードバック集計" in capsys.readouterr().out


def test_cli_returns_1_for_an_invalid_sheet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_document = _document()
    del bad_document["overall"]
    bad = _write(tmp_path, bad_document, "bad.yaml")

    assert main(["validate", str(bad)]) == 1
    assert "error:" in capsys.readouterr().err

    assert main(["summarize", str(bad)]) == 1
    assert "error:" in capsys.readouterr().err
