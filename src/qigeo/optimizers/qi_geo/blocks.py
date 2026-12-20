"""Stage 01 Document Extraction for QI-GEO (issue #8).

This stage is deterministic and makes no LLM call. It splits the source text
into Markdown-like blocks (heading, paragraph, list, table, other). The blocks
form an exact partition of the source text: ``block.text`` is
``source[block.start:block.end]`` and concatenating the block texts in order
reproduces the source document. Blank separator lines are attached to the
preceding block (or to the first block for leading blank lines), so offsets
stay usable for later anchored edits.

The paper only says QI-GEO converts the document into a structured semantic
representation before relation mining (§IV.B); no block schema or parser is
given. This schema follows ``docs/live-validation-protocol.md`` §9.2: a list
of blocks with ``anchor_id``, character offsets, and a block kind. When the
parser raises or produces a result that does not exactly partition the source,
the whole document is used as a single ``other`` block and
``extraction_fallback`` is recorded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class BlockKind(StrEnum):
    """Kind of a document block extracted in stage 01."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    OTHER = "other"


@dataclass(frozen=True)
class Block:
    """One contiguous source block.

    Attributes:
        anchor_id: Stable identifier (``b0001``, ``b0002``, ...) used as the
            edit anchor in later stages.
        start: Inclusive character offset in the source text.
        end: Exclusive character offset in the source text.
        kind: Block kind.
        text: Exact source slice ``source[start:end]``.
    """

    anchor_id: str
    start: int
    end: int
    kind: BlockKind
    text: str

    @property
    def start_offset(self) -> int:
        """Alias of :attr:`start`."""
        return self.start

    @property
    def end_offset(self) -> int:
        """Alias of :attr:`end`."""
        return self.end

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_id": self.anchor_id,
            "start": self.start,
            "end": self.end,
            "kind": self.kind.value,
            "text": self.text,
        }


@dataclass(frozen=True)
class DocumentExtraction:
    """Result of stage 01, including the fallback flag for diagnostics."""

    blocks: tuple[Block, ...]
    extraction_fallback: bool = False
    extraction_fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocks": [block.to_dict() for block in self.blocks],
            "extraction_fallback": self.extraction_fallback,
            "extraction_fallback_reason": self.extraction_fallback_reason,
        }


_HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LIST_RE = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])\s+")
_HR_RE = re.compile(r"^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$")
_QUOTE_RE = re.compile(r"^ {0,3}>")
_TABLE_SEPARATOR_CELL_RE = re.compile(r":?-{3,}:?")


def _anchor_id(index: int) -> str:
    return f"b{index + 1:04d}"


def _body(line: str) -> str:
    return line.rstrip("\r\n")


def _looks_like_table_row(body: str) -> bool:
    stripped = body.strip()
    return bool(stripped) and "|" in stripped


def _is_table_separator(body: str) -> bool:
    stripped = body.strip()
    if "|" not in stripped:
        return False
    inner = stripped.strip("|").strip()
    if not inner:
        return False
    cells = [cell.strip() for cell in inner.split("|")]
    return all(_TABLE_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells)


def _starts_table(lines: list[str], index: int) -> bool:
    if not _looks_like_table_row(_body(lines[index])):
        return False
    return index + 1 < len(lines) and _is_table_separator(_body(lines[index + 1]))


def _starts_block(lines: list[str], index: int) -> bool:
    body = _body(lines[index])
    return bool(
        not body.strip()
        or _FENCE_RE.match(body)
        or _HEADING_RE.match(body)
        or _HR_RE.match(body)
        or _QUOTE_RE.match(body)
        or _LIST_RE.match(body)
        or _starts_table(lines, index)
    )


def _parse_blocks(text: str) -> list[Block]:
    """Parse *text* into blocks without fallback handling."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return []

    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    segments: list[tuple[str, int, int]] = []
    index = 0
    line_count = len(lines)
    while index < line_count:
        body = _body(lines[index])
        if not body.strip():
            end = index + 1
            while end < line_count and not _body(lines[end]).strip():
                end += 1
            segments.append(("blank", index, end))
            index = end
            continue

        fence_match = _FENCE_RE.match(body)
        if fence_match:
            fence = fence_match.group(1)
            closing_re = re.compile(
                r"^ {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}"
            )
            end = index + 1
            while end < line_count:
                if closing_re.match(_body(lines[end])):
                    end += 1
                    break
                end += 1
            segments.append(("other", index, end))
            index = end
            continue

        if _HEADING_RE.match(body):
            segments.append(("heading", index, index + 1))
            index += 1
            continue

        if _HR_RE.match(body):
            segments.append(("other", index, index + 1))
            index += 1
            continue

        if _QUOTE_RE.match(body):
            end = index + 1
            while end < line_count and _QUOTE_RE.match(_body(lines[end])):
                end += 1
            segments.append(("other", index, end))
            index = end
            continue

        if _starts_table(lines, index):
            end = index + 2
            while end < line_count and _looks_like_table_row(_body(lines[end])):
                end += 1
            segments.append(("table", index, end))
            index = end
            continue

        if _LIST_RE.match(body):
            end = index + 1
            while end < line_count:
                next_body = _body(lines[end])
                if not next_body.strip():
                    break
                if _LIST_RE.match(next_body):
                    end += 1
                    continue
                if next_body.startswith((" ", "\t")) and not _starts_block(lines, end):
                    end += 1
                    continue
                break
            segments.append(("list", index, end))
            index = end
            continue

        end = index + 1
        while end < line_count and not _starts_block(lines, end):
            end += 1
        segments.append(("paragraph", index, end))
        index = end

    merged: list[list[Any]] = []
    leading_blank = False
    for kind, start, end in segments:
        if kind == "blank":
            if merged:
                merged[-1][2] = end
            else:
                leading_blank = True
            continue
        if not merged and leading_blank:
            start = 0
        merged.append([kind, start, end])

    if not merged:
        if not text:
            return []
        return [
            Block(
                anchor_id=_anchor_id(0),
                start=0,
                end=len(text),
                kind=BlockKind.OTHER,
                text=text,
            )
        ]

    blocks: list[Block] = []
    for block_index, (kind, start_line, end_line) in enumerate(merged):
        start_offset = offsets[start_line]
        end_offset = offsets[end_line]
        blocks.append(
            Block(
                anchor_id=_anchor_id(block_index),
                start=start_offset,
                end=end_offset,
                kind=BlockKind(kind),
                text=text[start_offset:end_offset],
            )
        )
    return blocks


def _validate_blocks(text: str, blocks: list[Block]) -> str | None:
    if not blocks:
        return "block parser returned no blocks"
    cursor = 0
    seen_ids: set[str] = set()
    for block in blocks:
        if block.anchor_id in seen_ids:
            return f"duplicate anchor_id {block.anchor_id!r}"
        seen_ids.add(block.anchor_id)
        if not 0 <= block.start < block.end <= len(text):
            return (
                f"invalid offsets for {block.anchor_id}: "
                f"start={block.start}, end={block.end}, length={len(text)}"
            )
        if block.start != cursor:
            return (
                f"non-contiguous block {block.anchor_id}: "
                f"expected start {cursor}, got {block.start}"
            )
        if block.text != text[block.start : block.end]:
            return f"block {block.anchor_id} text does not match its source slice"
        cursor = block.end
    if cursor != len(text):
        return f"blocks cover {cursor} of {len(text)} characters"
    return None


def _fallback_extraction(text: str, reason: str) -> DocumentExtraction:
    block = Block(
        anchor_id=_anchor_id(0),
        start=0,
        end=len(text),
        kind=BlockKind.OTHER,
        text=text,
    )
    return DocumentExtraction(
        blocks=(block,),
        extraction_fallback=True,
        extraction_fallback_reason=reason,
    )


def extract_blocks(text: str) -> DocumentExtraction:
    """Extract partitioned Markdown-like blocks from *text* (stage 01).

    An empty string yields no blocks. Any parser error or partition mismatch
    falls back to one ``other`` block covering the whole document and sets
    :attr:`DocumentExtraction.extraction_fallback`.
    """
    if text == "":
        return DocumentExtraction(blocks=(), extraction_fallback=False)
    try:
        blocks = _parse_blocks(text)
    except Exception as exc:  # noqa: BLE001 - stage failure must fall back safely
        return _fallback_extraction(text, f"parser error: {type(exc).__name__}: {exc}")
    problem = _validate_blocks(text, blocks)
    if problem is not None:
        return _fallback_extraction(text, problem)
    return DocumentExtraction(blocks=tuple(blocks), extraction_fallback=False)


__all__ = [
    "Block",
    "BlockKind",
    "DocumentExtraction",
    "extract_blocks",
]
