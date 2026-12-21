"""Tests for stage 01 block extraction and chunking (issue #8)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from qigeo.optimizers.qi_geo import (
    BlockKind,
    chunk_text,
    extract_blocks,
    slice_spans_to_chunks,
)
from qigeo.optimizers.qi_geo import blocks as blocks_module


def _assert_exact_partition(text: str, blocks: tuple[Any, ...]) -> None:
    cursor = 0
    for block in blocks:
        assert block.start == cursor
        assert block.text == text[block.start : block.end]
        cursor = block.end
        assert block.end > block.start
    assert cursor == len(text)
    assert "".join(block.text for block in blocks) == text
    assert len({block.anchor_id for block in blocks}) == len(blocks)


def test_extracts_heading_paragraph_list_and_table_blocks() -> None:
    """見出し・段落・リスト・表を種別付きで抽出し、原文を完全に分割する。"""
    text = (
        "# Synthetic Heading\n"
        "\n"
        "First synthetic paragraph line.\n"
        "Second synthetic line.\n"
        "\n"
        "- first item\n"
        "- second item\n"
        "\n"
        "| Col A | Col B |\n"
        "| --- | --- |\n"
        "| A1 | B1 |\n"
    )

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is False
    assert extraction.extraction_fallback_reason is None
    assert [block.kind for block in extraction.blocks] == [
        BlockKind.HEADING,
        BlockKind.PARAGRAPH,
        BlockKind.LIST,
        BlockKind.TABLE,
    ]
    assert [block.anchor_id for block in extraction.blocks] == [
        "b0001",
        "b0002",
        "b0003",
        "b0004",
    ]
    assert "# Synthetic Heading" in extraction.blocks[0].text
    assert "First synthetic paragraph line." in extraction.blocks[1].text
    assert "- first item" in extraction.blocks[2].text
    assert "| A1 | B1 |" in extraction.blocks[3].text
    _assert_exact_partition(text, extraction.blocks)
    assert extraction.to_dict()["extraction_fallback"] is False


def test_extracts_other_blocks_for_code_quote_and_hr() -> None:
    """コードブロック・引用・水平線は other ブロックになる。"""
    text = "Intro paragraph.\n\n> quoted synthetic line\n\n---\n\n```\ncode line\n```\n"

    extraction = extract_blocks(text)

    assert [block.kind for block in extraction.blocks] == [
        BlockKind.PARAGRAPH,
        BlockKind.OTHER,
        BlockKind.OTHER,
        BlockKind.OTHER,
    ]
    assert extraction.extraction_fallback is False
    _assert_exact_partition(text, extraction.blocks)


def test_plain_paragraph_and_leading_blank_lines_partition_source() -> None:
    """先頭空行や改行コードも含めて原文と完全一致する。"""
    text = "\n  \nSynthetic line one.\r\nSynthetic line two.\r\n"

    extraction = extract_blocks(text)

    assert [block.kind for block in extraction.blocks] == [BlockKind.PARAGRAPH]
    assert extraction.extraction_fallback is False
    _assert_exact_partition(text, extraction.blocks)


def test_empty_document_returns_no_blocks() -> None:
    """空文書はブロックなしで fallback フラグも立たない。"""
    extraction = extract_blocks("")

    assert extraction.blocks == ()
    assert extraction.extraction_fallback is False


def test_whitespace_only_document_is_one_other_block() -> None:
    """空白のみの文書も 1 個の other ブロックとして原文を保持する。"""
    text = "\n  \n"

    extraction = extract_blocks(text)

    assert len(extraction.blocks) == 1
    assert extraction.blocks[0].kind == BlockKind.OTHER
    assert extraction.extraction_fallback is False
    _assert_exact_partition(text, extraction.blocks)


def test_parser_exception_falls_back_to_single_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """パーサが例外を送出すると全体 1 ブロックのフォールバックになる。"""
    text = "# Heading\n\nSynthetic body.\n"

    def _boom(_: str) -> list[Any]:
        raise RuntimeError("synthetic parser failure")

    monkeypatch.setattr(blocks_module, "_parse_blocks", _boom)

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is True
    assert "synthetic parser failure" in (extraction.extraction_fallback_reason or "")
    assert len(extraction.blocks) == 1
    assert extraction.blocks[0].kind == BlockKind.OTHER
    assert extraction.blocks[0].start == 0
    assert extraction.blocks[0].end == len(text)
    assert extraction.blocks[0].text == text


def test_invalid_partition_falls_back_to_single_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """パーサ結果が原文を覆っていなければフォールバックする。"""
    text = "Synthetic body.\n"

    monkeypatch.setattr(
        blocks_module,
        "_parse_blocks",
        lambda _: [
            blocks_module.Block(
                anchor_id="b0001",
                start=0,
                end=5,
                kind=BlockKind.PARAGRAPH,
                text="Synth",
            )
        ],
    )

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is True
    assert "cover" in (extraction.extraction_fallback_reason or "")
    assert extraction.blocks[0].text == text


def test_long_single_line_paragraph_splits_at_sentence_boundaries() -> None:
    """単一行の長文段落は文境界で最大 MAX_BLOCK_CHARS 以下のブロックに分割される。"""
    sentence = "これは合成の日本語文です。短い文も含みます。"
    text = sentence * 200
    assert len(text) > blocks_module.MAX_BLOCK_CHARS * 3

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is False
    assert len(extraction.blocks) > 1
    assert all(block.kind == BlockKind.PARAGRAPH for block in extraction.blocks)
    assert all(len(block.text) <= blocks_module.MAX_BLOCK_CHARS for block in extraction.blocks)
    assert [block.anchor_id for block in extraction.blocks] == [
        f"b{index + 1:04d}" for index in range(len(extraction.blocks))
    ]
    for block in extraction.blocks[:-1]:
        assert block.text.endswith("。")
    _assert_exact_partition(text, extraction.blocks)


def test_english_sentence_period_splits_only_when_followed_by_space() -> None:
    """英語のピリオドは空白/末尾のときだけ文境界になり、小数や URL を割らない。"""
    sentence = "The sample is 3.6 percent and see example.com for details. "
    text = sentence * 40

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is False
    assert len(extraction.blocks) > 1
    assert all(len(block.text) <= blocks_module.MAX_BLOCK_CHARS for block in extraction.blocks)
    for block in extraction.blocks:
        assert "3.6" in block.text
        assert "example.com" in block.text
    _assert_exact_partition(text, extraction.blocks)


def test_overlong_sentence_is_hard_split_at_max_block_chars() -> None:
    """文境界のない長文は MAX_BLOCK_CHARS で強制分割され、完全分割を維持する。"""
    text = "あ" * (blocks_module.MAX_BLOCK_CHARS * 2 + 37)

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is False
    assert len(extraction.blocks) == 3
    assert all(len(block.text) <= blocks_module.MAX_BLOCK_CHARS for block in extraction.blocks)
    assert [len(block.text) for block in extraction.blocks] == [
        blocks_module.MAX_BLOCK_CHARS,
        blocks_module.MAX_BLOCK_CHARS,
        37,
    ]
    _assert_exact_partition(text, extraction.blocks)


def test_structural_blocks_longer_than_limit_are_not_split() -> None:
    """見出し・リスト・表などの構造ブロックは長くても従来どおり分割しない。"""
    long_item = "- " + "あ" * (blocks_module.MAX_BLOCK_CHARS + 50) + "\n"
    long_table = (
        "| Col A | Col B |\n| --- | --- |\n| "
        + "x" * (blocks_module.MAX_BLOCK_CHARS + 50)
        + " | B1 |\n"
    )
    text = long_item + "\n" + long_table

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is False
    assert [block.kind for block in extraction.blocks] == [BlockKind.LIST, BlockKind.TABLE]
    assert all(len(block.text) > blocks_module.MAX_BLOCK_CHARS for block in extraction.blocks)
    _assert_exact_partition(text, extraction.blocks)


def test_fallback_keeps_single_other_block_without_splitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """extraction_fallback の意味は不変で、フォールバック時は分割もされない。"""
    text = "これは長い合成文です。" * 200

    def _boom(_: str) -> list[Any]:
        raise RuntimeError("synthetic parser failure")

    monkeypatch.setattr(blocks_module, "_parse_blocks", _boom)

    extraction = extract_blocks(text)

    assert extraction.extraction_fallback is True
    assert len(extraction.blocks) == 1
    assert extraction.blocks[0].kind == BlockKind.OTHER
    assert extraction.blocks[0].text == text


def test_chunk_text_splits_long_document_with_overlap_and_offsets() -> None:
    """長文は複数チャンクに分割され、重複とオフセットが記録される。"""
    text = "A" * 20181

    chunks = chunk_text(text, chunk_chars=8000, chunk_overlap_chars=500)

    assert len(chunks) == 3
    assert [chunk.start for chunk in chunks] == [0, 7500, 15000]
    assert [chunk.end for chunk in chunks] == [8000, 15500, 20181]
    assert [chunk.overlap_chars for chunk in chunks] == [0, 500, 500]
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.start == previous.end - current.overlap_chars
        assert text[current.start : current.end] == current.text
        assert current.text[: current.overlap_chars] == previous.text[-current.overlap_chars :]
    assert chunks[0].text == text[:8000]
    assert chunks[-1].text == text[15000:]


def test_chunk_text_returns_single_chunk_for_short_text() -> None:
    """短い文書は 1 チャンクで重複 0。"""
    chunks = chunk_text("Synthetic short text.", chunk_chars=8000, chunk_overlap_chars=500)

    assert len(chunks) == 1
    assert chunks[0].start == 0
    assert chunks[0].end == len("Synthetic short text.")
    assert chunks[0].overlap_chars == 0
    assert chunks[0].text == "Synthetic short text."


def test_chunk_text_empty_document_returns_no_chunks() -> None:
    """空文書は 0 チャンクになる。"""
    assert chunk_text("", chunk_chars=10, chunk_overlap_chars=2) == ()


def test_slice_spans_to_chunks_partitions_without_repeating_overlap() -> None:
    """span はチャンク所有範囲で重複なく分割され、連結で原文に戻る。"""
    text = "abcdefghij"
    chunks = chunk_text(text, chunk_chars=4, chunk_overlap_chars=1)

    slices = slice_spans_to_chunks(chunks, [("b0001", 0, len(text), text)])

    assert [len(chunk_slices) for chunk_slices in slices] == [1, 1, 1]
    texts = [chunk_slices[0].text for chunk_slices in slices]
    assert texts == ["abcd", "efg", "hij"]
    assert "".join(texts) == text
    assert [chunk_slices[0].start for chunk_slices in slices] == [0, 4, 7]
    assert [chunk_slices[0].end for chunk_slices in slices] == [4, 7, 10]
    json.dumps(slices[0][0].to_dict())


@pytest.mark.parametrize(
    "chunk_chars, overlap",
    [(0, 0), (-1, 0), (10, -1), (10, 10), (10, 11)],
)
def test_chunk_text_rejects_invalid_limits(chunk_chars: int, overlap: int) -> None:
    """不正なチャンク設定は ValueError になる。"""
    with pytest.raises(ValueError):
        chunk_text("Synthetic text.", chunk_chars=chunk_chars, chunk_overlap_chars=overlap)
