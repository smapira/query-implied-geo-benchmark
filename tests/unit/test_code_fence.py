"""Tests for LLM response fence extraction (T5-4).

Every test runs offline with sockets blocked.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from qigeo.adapters.code_fence import extract_code_fence


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def test_extracts_fenced_block_and_strips_whitespace() -> None:
    """フェンスで囲まれたブロックの中身を strip して返す。"""
    assert extract_code_fence("```\nUpdated text\n```") == "Updated text"
    assert extract_code_fence("Here is the update:\n```\nline 1\nline 2\n```\nDone.") == (
        "line 1\nline 2"
    )


def test_returns_unfenced_text_unchanged() -> None:
    """フェンスが無ければ入力をそのまま返す（前後の空白も保持）。"""
    assert extract_code_fence("Optimized body.") == "Optimized body."
    assert extract_code_fence("  spaced body  ") == "  spaced body  "


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Updated\nOptimized body.", "Optimized body."),
        ("updated output\nOptimized body.", "Optimized body."),
        ("```\nUpdated\nOptimized body.\n```", "Optimized body."),
    ],
)
def test_removes_first_line_when_extracted_text_starts_with_updated(
    text: str, expected: str
) -> None:
    """抽出結果が Updated で始まる場合は 1 行目を除去する（上流挙動）。"""
    assert extract_code_fence(text) == expected


def test_keeps_single_updated_line_when_removal_would_empty_it() -> None:
    """1 行目除去で空になる場合はそのまま残す。"""
    assert extract_code_fence("```\nUpdated text\n```") == "Updated text"
    assert extract_code_fence("Updated text") == "Updated text"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "```\n```",
        "```\n   \n```",
        "```",
    ],
)
def test_empty_input_or_empty_block_returns_empty_string(text: str) -> None:
    """空入力・抽出結果が空になる場合は空文字列を返す。"""
    assert extract_code_fence(text) == ""


def test_uses_last_fenced_block_when_multiple_blocks_exist() -> None:
    """複数のフェンスブロックがある場合は上流と同様に最後のブロックを使う。"""
    text = "```\nfirst\n```\nExplanation.\n```\nsecond\n```"
    assert extract_code_fence(text) == "second"


def test_single_unclosed_fence_treats_remainder_as_content() -> None:
    """閉じフェンスが無い場合はフェンス以降のテキストを中身として扱う。"""
    assert extract_code_fence("```\nBody text") == "Body text"
