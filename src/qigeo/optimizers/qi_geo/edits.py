"""Stage 08 Anchored Local Addition for QI-GEO (issue #10, #15, #16).

For each ranked gap selected by stage 07 (at most ``max_edits`` gaps in rank
order), one LLM call proposes a short localized addition to the gap's anchor
block, following the paper (§IV.E Document Rewriting): edits are localized
additions rather than large-scale rewrites, implemented by appending a short
clause or sentence to the selected anchor while leaving the rest of the
document unchanged::

    {"anchor_id": "b0002", "addition": "...", "grounding": ["..."]}

The anchor block's original text is kept as an exact prefix and the addition
is concatenated after it (a separating ASCII space is inserted only when
neither side has whitespace and both boundary characters are ASCII). Every
other block stays byte-identical. A legacy response carrying
``replacement_text`` is still accepted for backward compatibility and
replaces the anchor block as before. Responses may alternatively carry
``blocks`` (a list) or ``edits`` for multiple anchors; any proposal touching
an anchor other than the target is rejected with ``out_of_scope_blocks`` (or
``multiple_blocks`` when the same target is repeated), which keeps multi-block
rewrites local. If a block already has an accepted edit, later gaps anchored
to the same block are skipped with ``anchor_already_edited`` so edits never
conflict.

Output token budget (issue #15): the edit call uses :func:`edit_max_tokens` =
``max(max_tokens_per_call, ceil(block_chars * 1.0) + 256)`` so a legacy
replacement of a long structural block still fits; append additions are one or
two sentences and always fit the base cap. Stage 01 splits long paragraph
blocks to ``MAX_BLOCK_CHARS`` (800) characters. The claim-check call still uses
``max_tokens_per_call`` because its verdict JSON is short. Failure recording
is unchanged: an empty or truncated response is recorded as
``empty_response`` / ``invalid_json`` and the original block is kept.

Every proposal goes through the guardrails in
:mod:`qigeo.optimizers.qi_geo.guardrails`: append proposals require a
non-empty grounding list (``missing_grounding``), a non-empty addition
(``no_change``), locality, ``preserve_numbers`` / ``preserve_citations`` on
the addition text, protected sections (matching the block, its enclosing
headings, the proposed text, or the gap evidence; always flagged
``review_required`` and not auto-adopted), and the rubric-based
``require_claim_check`` LLM verdict (simple additions are allowed;
contradictions or legal-status changes are rejected). Legacy replacements also
keep the length check. When a deterministic guardrail other than
``protected_section`` fails, the claim check call is skipped and recorded as
``not_run``; protected-section attempts still run the claim check so its
verdict (``passed`` / ``failed`` / ``error``) is recorded in diagnostics even
though the edit is never auto-adopted (issue #38). Discard reason codes are:
``unknown_anchor``, ``anchor_already_edited``, ``llm_error``,
``empty_response``, ``invalid_json``, ``empty_payload``,
``invalid_payload``, ``anchor_mismatch``, ``out_of_scope_blocks``,
``multiple_blocks``, ``missing_grounding``, ``empty_replacement``,
``replacement_too_short``, ``no_change``, ``locality_violation``,
``number_added``, ``citation_added``, ``protected_section``,
``claim_changed``, and ``claim_check_failed``. Failed LLM or claim-check
calls are recoverable and recorded; unexpected internal exceptions propagate
to the runner.

If no edit passes, the caller returns the original ``Document`` unchanged.
When one or more edits apply, the final text is the concatenation of the
resulting blocks and is re-verified so a corrupted document is never returned.
"""

from __future__ import annotations

import difflib
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from qigeo.llm.base import LLMClient
from qigeo.optimizers.base import OptimizationContext
from qigeo.optimizers.qi_geo._common import call_llm_once, parse_json_response
from qigeo.optimizers.qi_geo.blocks import Block
from qigeo.optimizers.qi_geo.config import QiGeoConfig
from qigeo.optimizers.qi_geo.guardrails import (
    GuardrailCheck,
    check_addition_changed,
    check_grounding,
    check_preserve_citations,
    check_preserve_numbers,
    check_replacement_changed,
    check_replacement_length,
    protected_section_keywords,
    run_claim_check,
    verify_locality,
)
from qigeo.optimizers.qi_geo.ranking import RankedGap

EDIT_SYSTEM_PROMPT = (
    "You propose one short localized addition to a single document block. Return only valid "
    "JSON as requested by the user. Preserve the anchor block's existing text, language, "
    "structure, facts, numbers, citations, conditions, and legal meaning; only add missing "
    "information and do not mention or modify other blocks."
)

# Conservative output-token formula for stage 08 (issue #15): 1 token per
# anchor block character plus fixed JSON/label overhead, never below the
# configured base cap.
EDIT_OUTPUT_TOKENS_PER_CHAR = 1.0
EDIT_OUTPUT_OVERHEAD_TOKENS = 256


def edit_max_tokens(block_chars: int, config: QiGeoConfig) -> int:
    """Return the ``max_tokens`` value for one stage 08 edit call.

    Uses ``max(config.max_tokens_per_call,
    ceil(block_chars * EDIT_OUTPUT_TOKENS_PER_CHAR) + EDIT_OUTPUT_OVERHEAD_TOKENS)``.
    """
    dynamic = (
        math.ceil(max(0, block_chars) * EDIT_OUTPUT_TOKENS_PER_CHAR) + EDIT_OUTPUT_OVERHEAD_TOKENS
    )
    return max(config.max_tokens_per_call, dynamic)


def _diff_text(original: str | None, proposed: str | None) -> str | None:
    if original is None or proposed is None or original == proposed:
        return None
    lines = list(
        difflib.unified_diff(
            original.splitlines(),
            proposed.splitlines(),
            fromfile="original",
            tofile="proposed",
            lineterm="",
        )
    )
    return "\n".join(lines) if lines else None


@dataclass(frozen=True)
class EditProposal:
    """One parsed stage 08 proposal (append addition or legacy replacement)."""

    mode: str
    addition: str | None = None
    replacement_text: str | None = None
    grounding: tuple[str, ...] = ()


@dataclass(frozen=True)
class EditAttempt:
    """One stage 08 edit proposal and its validation outcome."""

    rank: int
    anchor_id: str
    concept: str
    status: str
    reason: str | None
    detail: str | None
    review_required: bool
    original_text: str | None
    proposed_text: str | None
    applied_text: str | None
    checks: tuple[GuardrailCheck, ...]
    mode: str | None = None
    addition: str | None = None
    grounding: tuple[str, ...] = ()

    @property
    def applied(self) -> bool:
        return self.status == "applied"

    @property
    def diff(self) -> str | None:
        return _diff_text(self.original_text, self.proposed_text)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "anchor_id": self.anchor_id,
            "concept": self.concept,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "review_required": self.review_required,
            "mode": self.mode,
            "addition": self.addition,
            "grounding": list(self.grounding),
            "original_text": self.original_text,
            "proposed_text": self.proposed_text,
            "applied_text": self.applied_text,
            "diff": self.diff,
            "checks": [check.to_dict() for check in self.checks],
        }


@dataclass(frozen=True)
class AnchoredEditResult:
    """Result of stage 08: attempts, applied anchors, review flags, final text."""

    attempts: tuple[EditAttempt, ...]
    edited_text: str | None
    edited_anchor_ids: tuple[str, ...] = ()
    review_required_anchor_ids: tuple[str, ...] = ()

    @property
    def has_edits(self) -> bool:
        return bool(self.edited_anchor_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempts": [attempt.to_dict() for attempt in self.attempts],
            "edited_anchor_ids": list(self.edited_anchor_ids),
            "review_required_anchor_ids": list(self.review_required_anchor_ids),
            "has_valid_edits": self.has_edits,
            "edited_text_chars": len(self.edited_text) if self.edited_text is not None else None,
        }


def empty_edit_result() -> AnchoredEditResult:
    """Return an empty stage 08 result (no attempts, no changes)."""
    return AnchoredEditResult(attempts=(), edited_text=None)


def append_addition(original: str, addition: str) -> str:
    """Return *original* as an exact prefix with *addition* appended.

    A single space separates the two only when neither side already starts or
    ends with whitespace and the boundary characters are ASCII; Japanese text
    is concatenated directly. Block text owns the trailing blank lines of the
    source document, so when *original* ends with newline whitespace the
    addition is placed before that trailing whitespace (``original + added +
    trailing``) to keep the following block separated. An empty addition leaves
    *original* unchanged.
    """
    added = addition.strip()
    if not added:
        return original
    if not original:
        return added
    trailing = original[len(original.rstrip()) :]
    if "\n" in trailing:
        return original + added + trailing
    last = original[-1]
    first = added[0]
    if last.isspace() or first.isspace():
        separator = ""
    elif ord(last) > 127 and ord(first) > 127:
        separator = ""
    else:
        separator = " "
    return original + separator + added


def build_edit_prompt(ranked_gap: RankedGap, block: Block) -> str:
    """Return the stage 08 prompt for one ranked gap and its anchor block."""
    gap = ranked_gap.gap
    lines = [
        "Append one short localized addition (1-2 sentences) to the end of the single anchor "
        "block below to cover the informational gap.",
        "Keep the anchor block's existing text, language, markdown structure, facts, numbers, "
        "citations, URLs, conditions, and legal meaning unchanged.",
        "Do not rewrite or reorder existing text. Do not add numeric values, citations, URLs, "
        "or source labels that are not already in the block. Do not mention or modify any "
        "other block.",
        "",
        f"Gap rank: {ranked_gap.rank}",
        f"Gap concept: {gap.concept}",
        f"Gap explanation: {gap.explanation}",
        f"Gap rationale: {gap.rationale}",
        f"Gap confidence: {gap.confidence}",
        f"Supporting entities: {', '.join(ranked_gap.support_entities) or '(none)'}",
        f"Supporting blocks: {', '.join(ranked_gap.support_blocks) or '(none)'}",
        f"Anchor block: {block.anchor_id} ({block.kind.value})",
        f"--- BEGIN BLOCK {block.anchor_id} ---",
        block.text,
        f"--- END BLOCK {block.anchor_id} ---",
        "",
        "Return only a JSON object with this shape:",
        '{"anchor_id": "' + block.anchor_id + '", "addition": "...", "grounding": ["..."]}',
        "Write only the new sentences in 'addition' (do not repeat the anchor block).",
        "In 'grounding', list the document facts or gap concepts that support the addition "
        "(one short string each). 'grounding' must not be empty.",
    ]
    return "\n".join(lines) + "\n"


def _extract_grounding(
    entry: dict[str, Any],
) -> tuple[tuple[str, ...] | None, str | None, str | None]:
    raw = entry.get("grounding")
    if raw is None:
        return (), None, None
    if isinstance(raw, str):
        value = raw.strip()
        return ((value,) if value else ()), None, None
    if not isinstance(raw, list):
        return None, "invalid_payload", "'grounding' must be an array of strings"
    items: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            return None, "invalid_payload", "'grounding' must contain only strings"
        if value.strip():
            items.append(value.strip())
    return tuple(items), None, None


def _extract_proposal(
    entry: dict[str, Any],
) -> tuple[EditProposal | None, str | None, str | None]:
    if "addition" in entry:
        addition = entry["addition"]
        if not isinstance(addition, str):
            return None, "invalid_payload", "'addition' must be a string"
        grounding, grounding_error, grounding_detail = _extract_grounding(entry)
        if grounding_error is not None or grounding is None:
            return None, grounding_error, grounding_detail
        return (
            EditProposal(mode="addition", addition=addition, grounding=grounding),
            None,
            None,
        )
    for key in ("replacement_text", "edited_text", "replacement", "text"):
        if key in entry:
            value = entry[key]
            if not isinstance(value, str):
                return None, "invalid_payload", f"'{key}' must be a string"
            return EditProposal(mode="replacement", replacement_text=value), None, None
    return None, "empty_payload", "response contained no addition or replacement text"


def _parse_block_entry(
    entry: Any, target_anchor: str
) -> tuple[EditProposal | None, str | None, str | None]:
    if not isinstance(entry, dict):
        return None, "invalid_payload", "block entry must be a JSON object"
    anchor = entry.get("anchor_id", entry.get("anchor"))
    if not isinstance(anchor, str) or not anchor.strip():
        return None, "invalid_payload", "block entry must include anchor_id"
    if anchor.strip() != target_anchor:
        return (
            None,
            "out_of_scope_blocks",
            f"response targeted {anchor.strip()!r}, expected {target_anchor!r}",
        )
    return _extract_proposal(entry)


def parse_edit_payload(
    payload: Any, target_anchor: str
) -> tuple[EditProposal | None, str | None, str | None]:
    """Parse one stage 08 response into ``(proposal, error_code, detail)``."""
    if not isinstance(payload, dict):
        return None, "invalid_payload", "edit response must be a JSON object"

    for list_key in ("blocks", "edits"):
        entries = payload.get(list_key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            return None, "invalid_payload", f"'{list_key}' must be an array"
        if not entries:
            continue
        anchors: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                return None, "invalid_payload", "block entry must be a JSON object"
            anchor = entry.get("anchor_id", entry.get("anchor"))
            if not isinstance(anchor, str) or not anchor.strip():
                return None, "invalid_payload", "block entry must include anchor_id"
            anchors.append(anchor.strip())
        outsiders = sorted({anchor for anchor in anchors if anchor != target_anchor})
        if outsiders:
            return (
                None,
                "out_of_scope_blocks",
                "proposed changes to non-target anchor(s): " + ", ".join(outsiders),
            )
        if len(anchors) > 1:
            return (
                None,
                "multiple_blocks",
                f"proposal contained {len(anchors)} entries for {target_anchor}",
            )
        return _parse_block_entry(entries[0], target_anchor)

    anchor_field = payload.get("anchor_id", payload.get("anchor"))
    if anchor_field is not None:
        if not isinstance(anchor_field, str) or not anchor_field.strip():
            return None, "invalid_payload", "anchor_id must be a non-empty string"
        if anchor_field.strip() != target_anchor:
            return (
                None,
                "anchor_mismatch",
                f"response targeted {anchor_field.strip()!r}, expected {target_anchor!r}",
            )
    return _extract_proposal(payload)


def _replace_block_text(
    blocks: Sequence[Block], anchor_id: str, replacement_text: str
) -> tuple[Block, ...]:
    return tuple(
        replace(block, text=replacement_text) if block.anchor_id == anchor_id else block
        for block in blocks
    )


def _build_final_text(
    original_blocks: Sequence[Block],
    edited_blocks: Sequence[Block],
    edited_anchor_ids: Sequence[str],
) -> str:
    """Verify the edited partition and return its concatenated text."""
    if len(original_blocks) != len(edited_blocks):
        raise RuntimeError("internal error: edited block count changed")
    edited_set = set(edited_anchor_ids)
    for original, edited in zip(original_blocks, edited_blocks, strict=True):
        if original.anchor_id != edited.anchor_id:
            raise RuntimeError("internal error: edited block anchors changed order")
        if original.anchor_id in edited_set:
            continue
        if original.text.encode("utf-8") != edited.text.encode("utf-8"):
            raise RuntimeError(
                f"internal error: non-target block {original.anchor_id} differs from source"
            )
    return "".join(block.text for block in edited_blocks)


def _attempt(
    ranked_gap: RankedGap,
    *,
    status: str,
    reason: str | None,
    detail: str | None,
    review_required: bool,
    original_text: str | None,
    proposed_text: str | None,
    applied_text: str | None,
    checks: Sequence[GuardrailCheck],
    mode: str | None = None,
    addition: str | None = None,
    grounding: Sequence[str] = (),
) -> EditAttempt:
    return EditAttempt(
        rank=ranked_gap.rank,
        anchor_id=ranked_gap.gap.anchor_id,
        concept=ranked_gap.gap.concept,
        status=status,
        reason=reason,
        detail=detail,
        review_required=review_required,
        original_text=original_text,
        proposed_text=proposed_text,
        applied_text=applied_text,
        checks=tuple(checks),
        mode=mode,
        addition=addition,
        grounding=tuple(grounding),
    )


def _first_failed(checks: Sequence[GuardrailCheck]) -> GuardrailCheck | None:
    """Return the first check that failed or errored."""
    return next((check for check in checks if check.status in {"failed", "error"}), None)


def _gap_evidence_text(ranked_gap: RankedGap) -> str:
    """Return the gap evidence text used for the protected-section check."""
    gap = ranked_gap.gap
    return " ".join((gap.concept, gap.explanation, gap.rationale))


def _reason_for_check(check: GuardrailCheck, proposed: str) -> str:
    if check.name == "length":
        return "empty_replacement" if not proposed.strip() else "replacement_too_short"
    if check.name == "change":
        return "no_change"
    if check.name == "grounding":
        return "missing_grounding"
    if check.name == "locality":
        return "locality_violation"
    if check.name == "preserve_numbers":
        return "number_added"
    if check.name == "preserve_citations":
        return "citation_added"
    if check.name == "protected_section":
        return "protected_section"
    return check.name


def perform_anchored_edits(
    ranked_gaps: Sequence[RankedGap],
    blocks: Sequence[Block],
    *,
    llm: LLMClient,
    config: QiGeoConfig,
    context: OptimizationContext,
) -> AnchoredEditResult:
    """Run stage 08 local edits for selected gaps in rank order."""
    original_blocks = list(blocks)
    selected = list(ranked_gaps)[: config.max_edits]
    if not original_blocks or not selected:
        return empty_edit_result()

    block_by_anchor = {block.anchor_id: block for block in original_blocks}
    current_blocks = list(original_blocks)
    accepted_anchors: list[str] = []
    review_anchors: list[str] = []
    attempts: list[EditAttempt] = []
    accepted_set: set[str] = set()

    for ranked_gap in selected:
        anchor_id = ranked_gap.gap.anchor_id
        block = block_by_anchor.get(anchor_id)
        if block is None:
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason="unknown_anchor",
                    detail=f"anchor {anchor_id!r} is not an extracted block",
                    review_required=False,
                    original_text=None,
                    proposed_text=None,
                    applied_text=None,
                    checks=(GuardrailCheck("scope", "failed", "unknown anchor"),),
                )
            )
            continue
        protected_keywords = protected_section_keywords(block, original_blocks)
        if anchor_id in accepted_set:
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason="anchor_already_edited",
                    detail="another accepted edit already replaced this anchor block",
                    review_required=bool(protected_keywords),
                    original_text=block.text,
                    proposed_text=None,
                    applied_text=None,
                    checks=(GuardrailCheck("scope", "failed", "anchor already edited"),),
                )
            )
            continue

        prompt = build_edit_prompt(ranked_gap, block)
        raw_text, call_error = call_llm_once(
            llm,
            prompt=prompt,
            system=EDIT_SYSTEM_PROMPT,
            context=context,
            max_tokens=edit_max_tokens(len(block.text), config),
        )
        if call_error is not None:
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason="llm_error",
                    detail=call_error,
                    review_required=bool(protected_keywords),
                    original_text=block.text,
                    proposed_text=None,
                    applied_text=None,
                    checks=(GuardrailCheck("edit_response", "failed", "llm_error"),),
                )
            )
            continue

        payload, error_code, parse_detail = parse_json_response(raw_text)
        if error_code is not None:
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason=error_code,
                    detail=parse_detail,
                    review_required=bool(protected_keywords),
                    original_text=block.text,
                    proposed_text=None,
                    applied_text=None,
                    checks=(GuardrailCheck("edit_response", "failed", error_code),),
                )
            )
            continue

        proposal, payload_error, payload_detail = parse_edit_payload(payload, anchor_id)
        if payload_error is not None or proposal is None:
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason=payload_error or "invalid_payload",
                    detail=payload_detail,
                    review_required=bool(protected_keywords),
                    original_text=block.text,
                    proposed_text=None,
                    applied_text=None,
                    checks=(GuardrailCheck("replacement_scope", "failed", payload_error),),
                )
            )
            continue

        if proposal.mode == "addition":
            addition = proposal.addition or ""
            proposed_text = append_addition(block.text, addition)
            new_blocks = _replace_block_text(current_blocks, anchor_id, proposed_text)
            checks: list[GuardrailCheck] = [
                check_grounding(proposal.grounding),
                check_addition_changed(addition),
                verify_locality(current_blocks, new_blocks, anchor_id),
            ]
            check_text = addition
            addition_value: str | None = addition.strip() or None
            grounding_value: tuple[str, ...] = proposal.grounding
        else:
            replacement = proposal.replacement_text or ""
            proposed_text = replacement
            new_blocks = _replace_block_text(current_blocks, anchor_id, replacement)
            checks = [
                check_replacement_length(block.text, replacement),
                check_replacement_changed(block.text, replacement),
                verify_locality(current_blocks, new_blocks, anchor_id),
            ]
            check_text = replacement
            addition_value = None
            grounding_value = ()
        if config.preserve_citations:
            checks.append(check_preserve_citations(block.text, check_text))
        else:
            checks.append(GuardrailCheck("preserve_citations", "disabled", "disabled by config"))
        if config.preserve_numbers:
            checks.append(check_preserve_numbers(block.text, check_text))
        else:
            checks.append(GuardrailCheck("preserve_numbers", "disabled", "disabled by config"))
        # Issue #38: also match the proposed text and the gap evidence, not only the block.
        proposal_protected_keywords = protected_section_keywords(
            block,
            original_blocks,
            proposed_text=check_text,
            gap_text=_gap_evidence_text(ranked_gap),
        )
        if proposal_protected_keywords:
            checks.append(
                GuardrailCheck(
                    "protected_section",
                    "failed",
                    "matched protected keyword(s): " + ", ".join(proposal_protected_keywords),
                )
            )
        else:
            checks.append(GuardrailCheck("protected_section", "passed"))

        blocking_failures = [
            check
            for check in checks
            if check.status in {"failed", "error"} and check.name != "protected_section"
        ]
        claim_check_reason: str | None = None
        if blocking_failures:
            checks.append(
                GuardrailCheck(
                    "claim_check",
                    "not_run",
                    "skipped because a deterministic guardrail failed",
                )
            )
        elif not config.require_claim_check:
            checks.append(GuardrailCheck("claim_check", "disabled", "disabled by config"))
        else:
            claim_result = run_claim_check(
                block.text,
                proposed_text,
                llm=llm,
                config=config,
                context=context,
            )
            if claim_result.status == "passed":
                checks.append(GuardrailCheck("claim_check", "passed", claim_result.rationale))
            elif claim_result.status == "failed":
                claim_check_reason = "claim_changed"
                detail_parts = ["claims changed"]
                if claim_result.rationale:
                    detail_parts.append(claim_result.rationale)
                if claim_result.differences:
                    detail_parts.append("differences: " + "; ".join(claim_result.differences))
                checks.append(GuardrailCheck("claim_check", "failed", "; ".join(detail_parts)))
            else:
                claim_check_reason = "claim_check_failed"
                checks.append(
                    GuardrailCheck(
                        "claim_check",
                        "error",
                        f"{claim_result.reason}: {claim_result.detail}",
                    )
                )

        failed_check = _first_failed(checks)
        review_required = bool(proposal_protected_keywords)
        if review_required:
            review_anchors.append(anchor_id)
        if failed_check is not None:
            if failed_check.name == "claim_check":
                reason = claim_check_reason or "claim_check_failed"
            else:
                reason = _reason_for_check(failed_check, check_text)
            attempts.append(
                _attempt(
                    ranked_gap,
                    status="discarded",
                    reason=reason,
                    detail=failed_check.detail,
                    review_required=review_required,
                    original_text=block.text,
                    proposed_text=proposed_text,
                    applied_text=None,
                    checks=checks,
                    mode=proposal.mode,
                    addition=addition_value,
                    grounding=grounding_value,
                )
            )
            continue

        current_blocks = list(new_blocks)
        accepted_anchors.append(anchor_id)
        accepted_set.add(anchor_id)
        attempts.append(
            _attempt(
                ranked_gap,
                status="applied",
                reason=None,
                detail=None,
                review_required=review_required,
                original_text=block.text,
                proposed_text=proposed_text,
                applied_text=proposed_text,
                checks=checks,
                mode=proposal.mode,
                addition=addition_value,
                grounding=grounding_value,
            )
        )

    edited_text = None
    if accepted_anchors:
        edited_text = _build_final_text(original_blocks, current_blocks, accepted_anchors)
    return AnchoredEditResult(
        attempts=tuple(attempts),
        edited_text=edited_text,
        edited_anchor_ids=tuple(accepted_anchors),
        review_required_anchor_ids=tuple(dict.fromkeys(review_anchors)),
    )


__all__ = [
    "EDIT_OUTPUT_OVERHEAD_TOKENS",
    "EDIT_OUTPUT_TOKENS_PER_CHAR",
    "EDIT_SYSTEM_PROMPT",
    "AnchoredEditResult",
    "EditAttempt",
    "EditProposal",
    "append_addition",
    "build_edit_prompt",
    "edit_max_tokens",
    "empty_edit_result",
    "parse_edit_payload",
    "perform_anchored_edits",
]
