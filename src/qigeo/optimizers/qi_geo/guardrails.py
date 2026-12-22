"""Guardrails for anchored local edits in QI-GEO (issue #10, #16, protocol §9.6).

Every guardrail is deterministic except the claim check, which asks the LLM
with a fixed rubric. A failed guardrail discards the proposed edit and keeps
the original block; disabled guardrails are reported as ``disabled`` in
diagnostics.

* ``preserve_numbers``: compares numeric tokens after Unicode NFKC
  normalization (full-width digits/decimal points become ASCII). Tokens are
  maximal ``\\d+(?:\\.\\d+)?`` matches. The proposed text (the appended
  addition or a legacy replacement) must not contain any numeric token absent
  from the original block; added tokens discard the edit.
* ``preserve_citations``: combines the existing
  :func:`benchmarks.evaluators.citation.extract_citations` (also run on the
  NFKC-normalized text so full-width square brackets are recognized) with
  explicit full-width corner brackets (``【1】``), HTTP(S) URLs, and source
  labels (``出典``, ``参考文献``, ``引用元``, ``参考資料``, ``Source N`` /
  ``Reference N``). Any citation number, URL, or source label in the proposed
  text that is not in the original block discards the edit.
* ``grounding``: append-style edits must list at least one grounding item
  (a document fact or gap concept that supports the addition). An empty list
  discards the edit with reason ``missing_grounding``.
* ``change``: an empty addition or a replacement identical to the original
  block is discarded with reason ``no_change``.
* ``length`` (legacy replacement only): an empty replacement or one shorter
  than ``MIN_REPLACEMENT_LENGTH_RATIO`` (0.5) of the original block's stripped
  length (rounded up) is discarded. Additions are not subject to the ratio.
* ``locality``: non-anchor blocks must match the original byte-for-byte
  (UTF-8); only the anchored block may change. Proposals that target another
  anchor or more than one block are rejected before validation with
  ``out_of_scope_blocks`` / ``multiple_blocks`` / ``anchor_mismatch``.
* ``protected_section``: blocks whose own text, any enclosing heading block,
  the proposed addition text, or the gap evidence (concept, explanation,
  rationale) contains any of the keywords ``規制``, ``法律``, ``薬機法``,
  ``薬事法``, ``指定薬物``, ``安全性``, ``安全``, ``医療``, ``用量``, ``用法``,
  ``副作用`` (``PROTECTED_SECTION_KEYWORDS``) are not auto-adopted by default.
  The attempt is discarded with reason ``protected_section`` and flagged
  ``review_required=True``; the proposed text is kept in diagnostics for human
  review and the original block is restored. The current config schema has no
  toggle for this guardrail. Heading context is the heading stack that encloses
  the block (a subheading under a protected section inherits its keywords), and
  a matched keyword that is part of a longer matched keyword is reported once
  under the longer one (e.g. ``安全性`` rather than ``安全`` + ``安全性``).
  Issue #38 tightened this check in the stricter direction only: ``安全`` was
  added, enclosing headings replaced the nearest-preceding-heading-only rule,
  and the proposed addition and gap evidence are matched so a safety topic
  cannot slip through on neutral wording (the recorded top-page run applied a
  「安全基準の具体内容」 addition on a block that only contained 「安全」).
* ``claim_check``: when ``require_claim_check`` is true, a rubric-based LLM
  judgment checks whether the proposed block keeps every original claim and
  only adds grounded supplementary information (simple additions are
  acceptable; contradictions, negation flips, removed claims, or changed
  legal/regulatory status are not). A negative verdict discards with reason
  ``claim_changed``; a failed or invalid judgment (``llm_error``,
  ``empty_response``, ``invalid_json``, ``invalid_payload``) discards with
  reason ``claim_check_failed`` and keeps the original block. Status is
  ``passed``, ``failed``, or ``error``. When a deterministic guardrail other
  than ``protected_section`` has already failed, the claim check is recorded as
  ``not_run`` and no LLM call is made; protected-section attempts still run the
  claim check (issue #38) and keep its verdict, while auto-adoption remains
  impossible because ``protected_section`` already failed.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchmarks.evaluators.citation import extract_citations
from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import call_llm_once, parse_json_response
from qigeo.optimizers.qi_geo.blocks import Block, BlockKind
from qigeo.optimizers.qi_geo.config import QiGeoConfig

MIN_REPLACEMENT_LENGTH_RATIO = 0.5

PROTECTED_SECTION_KEYWORDS: tuple[str, ...] = (
    "規制",
    "法律",
    "薬機法",
    "薬事法",
    "指定薬物",
    "安全性",
    "安全",
    "医療",
    "用量",
    "用法",
    "副作用",
)

_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?")
_CORNER_CITATION_RE = re.compile(r"【\s*(\d+(?:\s*,\s*\d+)*)\s*】")
_DIGITS_RE = re.compile(r"\d+")
_URL_RE = re.compile(r"https?://[^\s<>\"'）)】]+", re.IGNORECASE)
_SOURCE_MARKER_RE = re.compile(
    r"(?:出典|参考文献|引用元|参考資料)(?:\s*[:：#]\s*[^\n、。]*)?"
    r"|(?:source|sources|reference|references)\s*[:#]?\s*\d+",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")

CLAIM_CHECK_SYSTEM_PROMPT = (
    "You check whether a local document edit preserves the original claims and only adds "
    "grounded supplementary information. Return only valid JSON as requested by the user. "
    "Do not add commentary or facts outside the two blocks."
)


def _normalize_width(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


@dataclass(frozen=True)
class GuardrailCheck:
    """Outcome of one guardrail (or the disabled/not-run state)."""

    name: str
    status: str
    detail: str | None = None

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "detail": self.detail}


def extract_numeric_tokens(text: str) -> frozenset[str]:
    """Return numeric tokens after full-width/half-width normalization."""
    return frozenset(match.group(0) for match in _NUMBER_TOKEN_RE.finditer(_normalize_width(text)))


def check_preserve_numbers(original: str, replacement: str) -> GuardrailCheck:
    """Reject numeric tokens added in *replacement* relative to *original*."""
    input_tokens = extract_numeric_tokens(original)
    output_tokens = extract_numeric_tokens(replacement)
    added = sorted(output_tokens - input_tokens)
    if added:
        return GuardrailCheck(
            "preserve_numbers",
            "failed",
            "added numeric token(s): " + ", ".join(added),
        )
    return GuardrailCheck("preserve_numbers", "passed")


def extract_citation_numbers(text: str) -> frozenset[int]:
    """Return citation numbers from square and corner bracket groups."""
    normalized = _normalize_width(text)
    numbers: set[int] = set()
    for sentence in extract_citations(normalized):
        numbers.update(sentence.citations)
        numbers.update(sentence.invalid_citations)
    for match in _CORNER_CITATION_RE.finditer(normalized):
        numbers.update(int(digits) for digits in _DIGITS_RE.findall(match.group(1)))
    return frozenset(numbers)


def extract_urls(text: str) -> frozenset[str]:
    """Return URLs in *text* with trailing sentence punctuation stripped."""
    normalized = _normalize_width(text)
    return frozenset(
        match.group(0).rstrip(".,;:!?。、）)") for match in _URL_RE.finditer(normalized)
    )


def extract_source_markers(text: str) -> frozenset[str]:
    """Return normalized source-label markers such as ``出典: ...`` or ``Source 2``."""
    normalized = _normalize_width(text).casefold()
    return frozenset(
        _WHITESPACE_RE.sub(" ", match.group(0)).strip()
        for match in _SOURCE_MARKER_RE.finditer(normalized)
    )


def check_preserve_citations(original: str, replacement: str) -> GuardrailCheck:
    """Reject added citation numbers, URLs, or source labels."""
    details: list[str] = []
    added_numbers = sorted(
        extract_citation_numbers(replacement) - extract_citation_numbers(original)
    )
    if added_numbers:
        details.append("added citation number(s): " + ", ".join(map(str, added_numbers)))
    added_urls = sorted(extract_urls(replacement) - extract_urls(original))
    if added_urls:
        details.append("added URL(s): " + ", ".join(added_urls))
    added_markers = sorted(extract_source_markers(replacement) - extract_source_markers(original))
    if added_markers:
        details.append("added source marker(s): " + ", ".join(added_markers))
    if details:
        return GuardrailCheck("preserve_citations", "failed", "; ".join(details))
    return GuardrailCheck("preserve_citations", "passed")


def check_replacement_length(original: str, replacement: str) -> GuardrailCheck:
    """Reject empty or extremely short replacements."""
    stripped = replacement.strip()
    if not stripped:
        return GuardrailCheck("length", "failed", "empty replacement")
    original_length = len(original.strip())
    minimum = math.ceil(original_length * MIN_REPLACEMENT_LENGTH_RATIO)
    if original_length > 0 and len(stripped) < minimum:
        return GuardrailCheck(
            "length",
            "failed",
            f"replacement length {len(stripped)} < minimum {minimum} "
            f"({MIN_REPLACEMENT_LENGTH_RATIO:.0%} of original)",
        )
    return GuardrailCheck("length", "passed")


def check_replacement_changed(original: str, replacement: str) -> GuardrailCheck:
    """Reject a replacement identical to the original block."""
    if replacement == original:
        return GuardrailCheck("change", "failed", "replacement identical to original block")
    return GuardrailCheck("change", "passed")


def check_addition_changed(addition: str) -> GuardrailCheck:
    """Reject an append-style edit whose addition is empty."""
    if not addition.strip():
        return GuardrailCheck("change", "failed", "addition is empty")
    return GuardrailCheck("change", "passed")


def check_grounding(grounding: Sequence[str]) -> GuardrailCheck:
    """Require at least one non-empty grounding item for an addition."""
    if not any(item.strip() for item in grounding):
        return GuardrailCheck("grounding", "failed", "grounding list is empty")
    return GuardrailCheck("grounding", "passed")


def verify_locality(
    original_blocks: Sequence[Block],
    new_blocks: Sequence[Block],
    anchor_id: str,
) -> GuardrailCheck:
    """Verify only *anchor_id* changed and other blocks match byte-for-byte."""
    if len(original_blocks) != len(new_blocks):
        return GuardrailCheck(
            "locality",
            "failed",
            f"block count changed from {len(original_blocks)} to {len(new_blocks)}",
        )
    for original, new in zip(original_blocks, new_blocks, strict=True):
        if original.anchor_id != new.anchor_id:
            return GuardrailCheck(
                "locality",
                "failed",
                f"anchor order changed: {original.anchor_id} != {new.anchor_id}",
            )
        if original.anchor_id == anchor_id:
            continue
        if original.text.encode("utf-8") != new.text.encode("utf-8"):
            return GuardrailCheck(
                "locality",
                "failed",
                f"non-target block {original.anchor_id} was modified",
            )
    return GuardrailCheck("locality", "passed")


def matched_protected_keywords(text: str) -> tuple[str, ...]:
    """Return protected keywords found in *text* in constant order.

    A keyword that is part of a longer matched keyword (``安全`` inside
    ``安全性``) is not reported twice; the longer keyword is kept.
    """
    normalized = _normalize_width(text).casefold()
    found = [keyword for keyword in PROTECTED_SECTION_KEYWORDS if keyword.casefold() in normalized]
    return tuple(
        keyword
        for keyword in found
        if not any(keyword != other and keyword in other for other in found)
    )


def _heading_level(text: str) -> int:
    """Return the Markdown heading level of *text* (1-6, default 1)."""
    stripped = text.lstrip()
    hashes = len(stripped) - len(stripped.lstrip("#"))
    return hashes if 1 <= hashes <= 6 else 1


def _enclosing_heading_keywords(block: Block, blocks: Sequence[Block]) -> list[str]:
    """Return protected keywords of every heading section that encloses *block*."""
    block_index: int | None = None
    for index, candidate in enumerate(blocks):
        if candidate.anchor_id == block.anchor_id:
            block_index = index
            break
    if block_index is None:
        return []
    stack: list[tuple[int, tuple[str, ...]]] = []
    for previous in blocks[:block_index]:
        if previous.kind is not BlockKind.HEADING:
            continue
        level = _heading_level(previous.text)
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, matched_protected_keywords(previous.text)))
    matched: list[str] = []
    for _, keywords in stack:
        matched.extend(keywords)
    return matched


def protected_section_keywords(
    block: Block,
    blocks: Sequence[Block],
    *,
    proposed_text: str | None = None,
    gap_text: str | None = None,
) -> tuple[str, ...]:
    """Return protected keywords matched by a block and its edit context.

    Sources, all combined in the stricter direction only (issue #38): the block
    text itself, every enclosing heading (heading stack up to the block), the
    *proposed_text* to be appended or substituted, and the gap evidence text
    (*gap_text*, i.e. concept, explanation, and rationale) that motivates the
    edit.
    """
    matched: list[str] = list(matched_protected_keywords(block.text))
    matched.extend(_enclosing_heading_keywords(block, blocks))
    if proposed_text:
        matched.extend(matched_protected_keywords(proposed_text))
    if gap_text:
        matched.extend(matched_protected_keywords(gap_text))
    deduped: list[str] = []
    for keyword in matched:
        if keyword not in deduped:
            deduped.append(keyword)
    return tuple(deduped)


def check_protected_section(block: Block, blocks: Sequence[Block]) -> GuardrailCheck:
    """Flag edits to regulated/medical/safety sections for human review."""
    keywords = protected_section_keywords(block, blocks)
    if keywords:
        return GuardrailCheck(
            "protected_section",
            "failed",
            "matched protected keyword(s): " + ", ".join(keywords),
        )
    return GuardrailCheck("protected_section", "passed")


def build_claim_check_prompt(original: str, proposed: str) -> str:
    """Return the rubric-based claim preservation prompt for two block versions."""
    lines = [
        "Decide whether the proposed block keeps the original claims unchanged and only adds "
        "missing information grounded in the document.",
        "Apply this rubric to the two blocks:",
        "- Original claims: entities, actions, quantities, conditions, and cause/effect in the "
        "original remain the same.",
        "- Additions allowed: appending a supplementary clause or sentence is acceptable when "
        "it does not contradict the original and keeps the same legal, regulatory, medical, "
        "dosage, and safety meaning.",
        "- Contradiction: the proposal contradicts the original or flips affirmation vs negation.",
        "- Legal status: legal, regulatory, medical, dosage, and safety statements keep the "
        "same force.",
        "- Removal or strengthening: an added restriction, exception, or stronger certainty "
        "that the original does not state is not preserved.",
        "A simple addition that leaves every original claim intact is preserved. A proposal "
        "that contradicts, removes, weakens, or strengthens a claim, or changes legal status, "
        "is not preserved.",
        "",
        "--- BEGIN ORIGINAL BLOCK ---",
        original,
        "--- END ORIGINAL BLOCK ---",
        "--- BEGIN PROPOSED BLOCK ---",
        proposed,
        "--- END PROPOSED BLOCK ---",
        "",
        "Return only a JSON object with this shape:",
        '{"claims_preserved": true, "differences": ["..."], "rationale": "..."}',
    ]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class ClaimCheckResult:
    """Result of the rubric-based claim preservation check."""

    status: str
    reason: str | None = None
    detail: str | None = None
    differences: tuple[str, ...] = ()
    rationale: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "differences": list(self.differences),
            "rationale": self.rationale,
        }


def _parse_claim_check_payload(
    payload: Any,
) -> tuple[tuple[bool, tuple[str, ...], str | None] | None, str | None, str | None]:
    if not isinstance(payload, dict):
        return None, "invalid_payload", "claim check response must be a JSON object"
    verdict: Any = None
    for key in ("claims_preserved", "preserved", "same_claims", "equivalent", "ok"):
        if key in payload:
            verdict = payload[key]
            break
    if not isinstance(verdict, bool):
        return None, "invalid_payload", "claims_preserved must be a boolean"
    raw_differences = payload.get("differences", [])
    if raw_differences is None:
        raw_differences = []
    if not isinstance(raw_differences, list):
        return None, "invalid_payload", "differences must be an array"
    differences = tuple(
        value.strip() for value in raw_differences if isinstance(value, str) and value.strip()
    )
    rationale = payload.get("rationale", payload.get("reason"))
    rationale_text = rationale.strip() if isinstance(rationale, str) and rationale.strip() else None
    return (verdict, differences, rationale_text), None, None


def run_claim_check(
    original: str,
    proposed: str,
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> ClaimCheckResult:
    """Ask the LLM whether *proposed* preserves the claims in *original*."""
    raw_text, call_error = call_llm_once(
        llm,
        prompt=build_claim_check_prompt(original, proposed),
        system=CLAIM_CHECK_SYSTEM_PROMPT,
        context=context,
        max_tokens=config.max_tokens_per_call,
    )
    if call_error is not None:
        return ClaimCheckResult(status="error", reason="llm_error", detail=call_error)
    payload, error_code, detail = parse_json_response(raw_text)
    if error_code is not None:
        return ClaimCheckResult(status="error", reason=error_code, detail=detail)
    parsed, payload_error, payload_detail = _parse_claim_check_payload(payload)
    if payload_error is not None or parsed is None:
        return ClaimCheckResult(
            status="error",
            reason=payload_error or "invalid_payload",
            detail=payload_detail,
        )
    preserved, differences, rationale = parsed
    if preserved:
        return ClaimCheckResult(
            status="passed",
            differences=differences,
            rationale=rationale,
        )
    return ClaimCheckResult(
        status="failed",
        reason="claim_changed",
        detail=rationale,
        differences=differences,
        rationale=rationale,
    )


__all__ = [
    "CLAIM_CHECK_SYSTEM_PROMPT",
    "MIN_REPLACEMENT_LENGTH_RATIO",
    "PROTECTED_SECTION_KEYWORDS",
    "ClaimCheckResult",
    "GuardrailCheck",
    "build_claim_check_prompt",
    "check_addition_changed",
    "check_grounding",
    "check_preserve_citations",
    "check_preserve_numbers",
    "check_protected_section",
    "check_replacement_changed",
    "check_replacement_length",
    "extract_citation_numbers",
    "extract_numeric_tokens",
    "extract_source_markers",
    "extract_urls",
    "matched_protected_keywords",
    "protected_section_keywords",
    "run_claim_check",
    "verify_locality",
]
