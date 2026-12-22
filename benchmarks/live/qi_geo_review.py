"""Human review queue for protected-section QI-GEO edit proposals (issue #20).

QI-GEO stage 08 (``src/qigeo/optimizers/qi_geo/edits.py``) never auto-adopts an
edit proposal whose anchor block, enclosing headings, proposed addition text,
or gap evidence matches ``PROTECTED_SECTION_KEYWORDS`` (規制・法律・薬機法・
指定薬物・安全性・安全・医療・用量・用法・副作用; ``guardrails.py``, protocol
§9.6). The proposal is kept in
the run diagnostics (``experiments/<run_id>/qi_geo/<source>.json``) with
``review_required=True`` and discard reason ``protected_section``. This script
turns those proposals into a human review queue and applies the approved
additions back onto the document blocks. It calls no LLM and needs no API key.

``export``
    Read the diagnostics of one run, select every non-applied edit attempt that
    is ``review_required`` or discarded with reason ``protected_section``, and
    write a YAML review queue (default
    ``experiments/<run_id>/qi_geo_review.yaml``). Each item records ``id``,
    ``source_id``, ``anchor_id``, the anchor block excerpt (head…tail, truncated
    at :data:`EXCERPT_MAX_CHARS`), the proposed ``addition``, its ``grounding``,
    the gap explanation/rationale, the attempt status and discard reason, the
    ``claim_check`` verdict (``passed`` / ``failed`` / ``error`` / ``not_run``,
    issue #38), and the empty review fields ``decision: pending`` /
    ``reviewer:`` / ``note:``.

``apply``
    Read the edited review queue and concatenate only the ``addition`` of items
    whose ``decision`` is exactly ``approve`` onto their anchor block. The
    candidate text (default
    ``experiments/<run_id>/cbx_candidate_<run_id>.txt``) and a summary with the
    applied, rejected, pending, and guardrail-blocked counts are printed. The
    production article and other repositories are never touched.

Selection rules (``export``):

* only attempts with ``status != "applied"`` that carry ``review_required:
  true`` or ``reason: protected_section`` are candidates;
* only append-style proposals with a non-empty ``addition`` become items; legacy
  ``replacement`` proposals and attempts without an addition are listed in
  ``skipped_attempts`` instead, because this tool only appends and never
  rewrites a block;
* the anchor must exist in ``extraction.blocks``;
* **one item per anchor**: diagnostics are visited one file per source (sorted
  by filename) and attempts in attempt order, and the first proposal for a given
  ``(source_id, anchor_id)`` becomes the review item. Later proposals for the
  same anchor are recorded under the item's ``alternatives`` list and are never
  applied, so a reviewer decides at most once per anchor.

Application rules (``apply``):

* ``decision`` is compared after stripping whitespace and lower-casing;
  anything other than ``approve`` (``reject``, ``pending``, empty, unknown) is
  not applied and is counted with its reason in the summary;
* every item, whatever its decision, is verified against the diagnostics: the
  ``source_id`` must be loaded, ``anchor_id`` must exist in
  ``extraction.blocks``, and both ``block_sha256`` and ``block_excerpt`` must
  match the block text recorded in diagnostics. Any mismatch raises
  :class:`ReviewError` and nothing is written;
* approved items are re-checked with the same guardrails as stage 08: non-empty
  addition (``no_change``), non-empty grounding (``missing_grounding``),
  :func:`check_preserve_citations` (``citation_added``),
  :func:`check_preserve_numbers` (``number_added``), and
  :func:`verify_locality` (``locality_violation``). A guardrail failure skips
  the item even when it was approved and is reported in the summary;
* two approved items for the same anchor raise :class:`ReviewError`, and so does
  an approved item whose anchor already received an auto-applied edit in the
  same diagnostics (its block text changed, so the reviewed addition no longer
  applies to the current block);
* the candidate text is built from ``extraction.blocks`` with the diagnostics'
  auto-applied edits (``status: applied``) first and the approved additions
  appended via :func:`append_addition` afterwards, so the output is the full
  optimized document (QI-GEO auto edits plus human-approved protected-section
  additions). Every other block stays byte-identical;
* approved items of a source other than the candidate's raise
  :class:`ReviewError`; run ``apply`` once per ``--source-id`` with distinct
  ``--output`` paths instead of silently dropping an approval.

Shared application helper (issue #32)
-------------------------------------

:func:`apply_approved_edits` is the single-document form used by the
measurement runners (``benchmarks/live/pool_runner.py`` and
``benchmarks/live/qi_geo_h1.py``): it takes one
:class:`DiagnosticsDocument`, the review queue mapping, and optionally the
expected base and optimized texts, and returns the same :class:`ApplyResult`
with source_id / anchor / ``block_sha256`` / ``block_excerpt`` verification and
the stage 08 guardrail re-check. The CLI ``apply`` command keeps using
:func:`apply_review`, which adds the multi-source selection rules below.

Output policy (both subcommands): every file written here contains article text
or proposals, so the destination must stay under the configured experiments
directory (default ``experiments/``, Git-ignored; protocol §5.1・§5.2・§9.6).
A destination outside it raises :class:`ReviewError` unless ``--force`` is
passed, which prints an explicit warning on stderr. Publishing remains the
content gate's decision in the site repository.
"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Running as a script puts benchmarks/live first on sys.path. Replace it
    # with the repo root (and src/) so ``benchmarks.*`` and ``qigeo`` resolve.
    _SCRIPT_DIR = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if Path(entry).resolve() != _SCRIPT_DIR]
    _REPO_ROOT = _SCRIPT_DIR.parents[1]
    for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "src")):
        if _path not in sys.path:
            sys.path.insert(0, _path)

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from benchmarks.live._common import format_error, sha256_text
from qigeo.optimizers.qi_geo.blocks import Block, BlockKind
from qigeo.optimizers.qi_geo.edits import append_addition
from qigeo.optimizers.qi_geo.guardrails import (
    check_addition_changed,
    check_grounding,
    check_preserve_citations,
    check_preserve_numbers,
    protected_section_keywords,
    verify_locality,
)

REVIEW_QUEUE_VERSION = 1
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_REVIEW_FILENAME = "qi_geo_review.yaml"
CANDIDATE_FILENAME_TEMPLATE = "cbx_candidate_{run_id}.txt"
DECISION_APPROVE = "approve"
DECISION_REJECT = "reject"
DECISION_PENDING = "pending"
PROTECTED_REASON = "protected_section"
EXCERPT_MAX_CHARS = 600
SUMMARY_ADDITION_EXCERPT_CHARS = 80

REASON_REVIEWER_REJECT = "reviewer_reject"
REASON_PENDING = "pending"
REASON_INVALID_DECISION = "invalid_decision"

# Guardrail name -> discard reason code, matching the stage 08 vocabulary.
_GUARDRAIL_REASONS: dict[str, str] = {
    "preserve_numbers": "number_added",
    "preserve_citations": "citation_added",
    "grounding": "missing_grounding",
    "change": "no_change",
    "locality": "locality_violation",
}

_MARKER_RESERVE = 32

REVIEW_INSTRUCTIONS: tuple[str, ...] = (
    "decision に approve / reject / pending のいずれかを記入する（既定は pending）。"
    "approve 以外は適用されない。",
    "approve した項目も適用時にガードレール（数値・引用・URL・出典の追加禁止、grounding 必須、"
    "局所性）を再検査し、違反は適用しない。",
    "同じアンカーへの提案が複数ある場合は先頭の 1 件だけを items に残し、他は alternatives に"
    "記録する（alternatives は適用対象外）。",
    "protected_keywords は保護セクション（規制・法律・薬機法・指定薬物・安全性・安全・医療・用量・"
    "用法・副作用）の一致語。公開の可否は最終的に別リポジトリのコンテンツゲートで判断する"
    "（protocol §5.1・§9.6）。",
    "claim_check は「元の主張を変えず、根拠に基づく不足情報を足すだけか」の判定結果"
    "（passed / failed / error / not_run）。failed や error の提案は記事に無い主張・評価（例: "
    "「限定的である」）や根拠の無い列挙を含む可能性があるので reject を検討する。",
    "anchor_id / block_sha256 / block_excerpt は診断と照合されるので変更しない。",
    "reviewer と note に判定者と判定理由を記録する（2 名のレビュアー、protocol §11.10）。",
)

DATA_HANDLING_NOTE = (
    "本文・提案内容を含むため experiments/ 配下のみに保存し、コミットしない（protocol §5.2）。"
)


class ReviewError(ValueError):
    """Raised when the review queue, diagnostics, or output path is unusable."""


@dataclass(frozen=True)
class DiagnosticsDocument:
    """One loaded diagnostics JSON with its parsed stage 01 blocks."""

    path: Path
    source_id: str
    blocks: tuple[Block, ...]
    data: Mapping[str, Any]


@dataclass(frozen=True)
class AppliedEdit:
    """One human-approved addition that was appended to its anchor block."""

    item_id: str
    source_id: str
    anchor_id: str
    rank: int | None
    addition_chars: int
    addition_excerpt: str
    protected_keywords: tuple[str, ...]
    reviewer: str | None
    note: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "source_id": self.source_id,
            "anchor_id": self.anchor_id,
            "rank": self.rank,
            "addition_chars": self.addition_chars,
            "addition_excerpt": self.addition_excerpt,
            "protected_keywords": list(self.protected_keywords),
            "reviewer": self.reviewer,
            "note": self.note,
        }


@dataclass(frozen=True)
class NotAppliedEdit:
    """One queue item that was not applied, with the reason code."""

    item_id: str
    source_id: str | None
    anchor_id: str | None
    decision: str
    reason: str
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "source_id": self.source_id,
            "anchor_id": self.anchor_id,
            "decision": self.decision,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class AutoAppliedEdit:
    """One stage 08 edit already applied in the diagnostics (kept as-is)."""

    source_id: str
    anchor_id: str
    added_chars: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "anchor_id": self.anchor_id,
            "added_chars": self.added_chars,
        }


@dataclass(frozen=True)
class ApplyResult:
    """Candidate document text plus what was applied and what was not."""

    run_id: str
    source_id: str
    original_text: str
    candidate_text: str
    auto_applied: tuple[AutoAppliedEdit, ...]
    applied: tuple[AppliedEdit, ...]
    not_applied: tuple[NotAppliedEdit, ...]

    def summary(self) -> dict[str, Any]:
        """Return counts and per-item records for the CLI summary."""
        reasons = Counter(entry.reason for entry in self.not_applied)
        decisions = Counter(entry.decision or "(empty)" for entry in self.not_applied)
        guardrail_blocked = sum(
            1 for entry in self.not_applied if entry.reason in _GUARDRAIL_REASONS.values()
        )
        return {
            "run_id": self.run_id,
            "source_id": self.source_id,
            "original_chars": len(self.original_text),
            "candidate_chars": len(self.candidate_text),
            "delta_chars": len(self.candidate_text) - len(self.original_text),
            "auto_applied": [entry.to_dict() for entry in self.auto_applied],
            "approved_applied": [entry.to_dict() for entry in self.applied],
            "not_applied": [entry.to_dict() for entry in self.not_applied],
            "counts": {
                "items_total": len(self.applied) + len(self.not_applied),
                "auto_applied": len(self.auto_applied),
                "approved_applied": len(self.applied),
                "not_applied": len(self.not_applied),
                "guardrail_blocked": guardrail_blocked,
                "protected_section_approved": len(self.applied),
            },
            "not_applied_reason_counts": dict(sorted(reasons.items())),
            "not_applied_decision_counts": dict(sorted(decisions.items())),
        }


# --- diagnostics loading ---------------------------------------------------


def excerpt_text(text: str, *, max_chars: int = EXCERPT_MAX_CHARS) -> str:
    """Return *text* shortened to about *max_chars* keeping head and tail."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars <= _MARKER_RESERVE:
        return text[:max_chars]
    kept = max_chars - _MARKER_RESERVE
    head_chars = kept * 3 // 5
    tail_chars = kept - head_chars
    omitted = len(text) - head_chars - tail_chars
    marker = f"\n…（中略 {omitted} 文字）…\n"
    tail = text[-tail_chars:] if tail_chars else ""
    return text[:head_chars] + marker + tail


def _int_or_zero(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def _parse_blocks(data: Mapping[str, Any], display: Path) -> tuple[Block, ...]:
    extraction = data.get("extraction")
    if not isinstance(extraction, Mapping):
        raise ReviewError(f"{display}: diagnostics has no extraction section")
    raw_blocks = extraction.get("blocks")
    if not isinstance(raw_blocks, list) or not raw_blocks:
        raise ReviewError(f"{display}: diagnostics has no extraction.blocks")
    blocks: list[Block] = []
    for entry in raw_blocks:
        if not isinstance(entry, Mapping):
            raise ReviewError(f"{display}: extraction.blocks entries must be mappings")
        anchor_id = entry.get("anchor_id")
        text = entry.get("text")
        if not isinstance(anchor_id, str) or not anchor_id:
            raise ReviewError(f"{display}: extraction block without anchor_id")
        if not isinstance(text, str):
            raise ReviewError(f"{display}: extraction block {anchor_id!r} has no text")
        try:
            kind = BlockKind(str(entry.get("kind") or BlockKind.OTHER.value))
        except ValueError as exc:
            raise ReviewError(
                f"{display}: extraction block {anchor_id!r} has unknown kind {entry.get('kind')!r}"
            ) from exc
        blocks.append(
            Block(
                anchor_id=anchor_id,
                start=_int_or_zero(entry.get("start")),
                end=_int_or_zero(entry.get("end")),
                kind=kind,
                text=text,
            )
        )
    if len({block.anchor_id for block in blocks}) != len(blocks):
        raise ReviewError(f"{display}: duplicate anchor_id in extraction.blocks")
    return tuple(blocks)


def load_diagnostics_document(
    path: Path, *, display_path: Path | None = None
) -> DiagnosticsDocument:
    """Load one diagnostics JSON file and parse its blocks."""
    display = display_path if display_path is not None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReviewError(f"cannot read diagnostics {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReviewError(f"{display}: invalid JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ReviewError(f"{display}: diagnostics must be a JSON object")
    source_id = data.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise ReviewError(f"{display}: diagnostics has no source_id")
    blocks = _parse_blocks(data, display)
    return DiagnosticsDocument(path=display, source_id=source_id, blocks=blocks, data=data)


def _display_path(path: Path, run_dir: Path | None) -> Path:
    if run_dir is not None:
        try:
            return path.resolve().relative_to(run_dir.resolve())
        except ValueError:
            pass
    return path


def load_diagnostics_documents(
    paths: Sequence[Path], *, run_dir: Path | None = None
) -> tuple[DiagnosticsDocument, ...]:
    """Load several diagnostics files, keeping their paths relative to *run_dir*."""
    return tuple(
        load_diagnostics_document(path, display_path=_display_path(path, run_dir)) for path in paths
    )


def resolve_diagnostics(
    run_id: str | None, diagnostics: str | None, experiments_dir: Path
) -> tuple[Path, tuple[Path, ...]]:
    """Return ``(run_dir, diagnostics paths)`` for ``--run-id`` or ``--diagnostics``."""
    if run_id is not None:
        if Path(run_id).name != run_id or run_id in {".", ".."}:
            raise ReviewError(f"--run-id must be a single path component: {run_id!r}")
        run_dir = experiments_dir / run_id
        qi_dir = run_dir / "qi_geo"
        paths = tuple(sorted(qi_dir.glob("*.json"))) if qi_dir.is_dir() else ()
        if not paths:
            raise ReviewError(f"no diagnostics JSON found under {qi_dir}")
        return run_dir, paths
    if diagnostics is None:
        raise ReviewError("either --run-id or --diagnostics is required")
    raw = Path(diagnostics).expanduser()
    if raw.is_dir():
        if (raw / "qi_geo").is_dir():
            run_dir, qi_dir = raw, raw / "qi_geo"
        elif raw.name == "qi_geo":
            run_dir, qi_dir = raw.parent, raw
        else:
            run_dir, qi_dir = raw, raw
        paths = tuple(sorted(qi_dir.glob("*.json")))
        if not paths:
            raise ReviewError(f"no diagnostics JSON found under {qi_dir}")
        return run_dir, paths
    if raw.is_file():
        run_dir = raw.parent.parent if raw.parent.name == "qi_geo" else raw.parent
        return run_dir, (raw,)
    raise ReviewError(f"diagnostics path not found: {raw}")


# --- review queue export ---------------------------------------------------


def _attempts(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    edits = data.get("edits")
    if not isinstance(edits, Mapping):
        return []
    raw = edits.get("attempts")
    if not isinstance(raw, list):
        return []
    return [attempt for attempt in raw if isinstance(attempt, Mapping)]


def _gap_evidence(data: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """Index stage 07 ranked gaps by ``(anchor_id, concept)``."""
    ranking = data.get("ranking")
    evidence: dict[tuple[str, str], Mapping[str, Any]] = {}
    if not isinstance(ranking, Mapping):
        return evidence
    ranked = ranking.get("ranked_gaps")
    if not isinstance(ranked, list):
        return evidence
    for entry in ranked:
        if not isinstance(entry, Mapping):
            continue
        gap = entry.get("gap")
        if not isinstance(gap, Mapping):
            continue
        anchor_id = str(gap.get("anchor_id") or "")
        concept = str(gap.get("concept") or "")
        if anchor_id and concept:
            evidence[(anchor_id, concept)] = entry
    return evidence


def _gap_summary(entry: Mapping[str, Any] | None, *, concept: str, rank: Any) -> dict[str, Any]:
    gap = entry.get("gap") if isinstance(entry, Mapping) else None
    gap = gap if isinstance(gap, Mapping) else {}
    confidence = entry.get("confidence") if isinstance(entry, Mapping) else None
    return {
        "concept": concept,
        "explanation": gap.get("explanation"),
        "rationale": gap.get("rationale"),
        "confidence": confidence if confidence is not None else gap.get("confidence"),
        "score": entry.get("score") if isinstance(entry, Mapping) else None,
        "rank": entry.get("rank") if isinstance(entry, Mapping) else rank,
    }


def _checks_summary(attempt: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = attempt.get("checks")
    if not isinstance(raw, list):
        return []
    checks: list[dict[str, Any]] = []
    for check in raw:
        if not isinstance(check, Mapping):
            continue
        checks.append(
            {
                "name": check.get("name"),
                "status": check.get("status"),
                "detail": check.get("detail"),
            }
        )
    return checks


def _claim_check_summary(attempt: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the claim-preservation verdict of *attempt* when it was recorded."""
    for check in _checks_summary(attempt):
        if check["name"] == "claim_check":
            return {"status": check["status"], "detail": check["detail"]}
    return None


def collect_review_items(
    documents: Sequence[DiagnosticsDocument],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select review-required proposals and skipped attempts from *documents*."""
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    items_by_anchor: dict[tuple[str, str], dict[str, Any]] = {}
    for document in documents:
        evidence = _gap_evidence(document.data)
        blocks_by_anchor = {block.anchor_id: block for block in document.blocks}
        for attempt in _attempts(document.data):
            if attempt.get("status") == "applied":
                continue
            reason = str(attempt.get("reason") or "")
            if attempt.get("review_required") is not True and reason != PROTECTED_REASON:
                continue
            anchor_id = str(attempt.get("anchor_id") or "")
            concept = str(attempt.get("concept") or "")
            base = {
                "source_id": document.source_id,
                "anchor_id": anchor_id,
                "concept": concept,
                "rank": attempt.get("rank"),
                "mode": attempt.get("mode"),
                "status": attempt.get("status"),
                "reason": reason,
            }
            block = blocks_by_anchor.get(anchor_id)
            if block is None:
                skipped.append(
                    {
                        **base,
                        "skip_reason": "unknown_anchor",
                        "note": "anchor_id is not in extraction.blocks",
                    }
                )
                continue
            addition = attempt.get("addition")
            if not isinstance(addition, str) or not addition.strip():
                skipped.append(
                    {
                        **base,
                        "skip_reason": "no_addition",
                        "note": (
                            "only append-style proposals with a non-empty addition can be "
                            "reviewed and applied"
                        ),
                    }
                )
                continue
            key = (document.source_id, anchor_id)
            existing = items_by_anchor.get(key)
            if existing is not None:
                existing["alternatives"].append(
                    {
                        "rank": attempt.get("rank"),
                        "concept": concept,
                        "addition": addition.strip(),
                        "grounding": [str(item) for item in attempt.get("grounding") or []],
                        "status": attempt.get("status"),
                        "reason": reason,
                        "detail": attempt.get("detail"),
                        "note": "same anchor as this item; not applied",
                    }
                )
                continue
            grounding = [str(item) for item in attempt.get("grounding") or []]
            item: dict[str, Any] = {
                "id": f"r{len(items) + 1:03d}",
                "source_id": document.source_id,
                "anchor_id": anchor_id,
                "anchor_kind": block.kind.value,
                "rank": attempt.get("rank"),
                "concept": concept,
                "status": attempt.get("status"),
                "reason": reason,
                "detail": attempt.get("detail"),
                "review_required": bool(attempt.get("review_required")),
                "protected_keywords": list(protected_section_keywords(block, document.blocks)),
                "block_chars": len(block.text),
                "block_sha256": sha256_text(block.text),
                "block_excerpt": excerpt_text(block.text),
                "addition": addition.strip(),
                "grounding": grounding,
                "gap": _gap_summary(
                    evidence.get((anchor_id, concept)), concept=concept, rank=attempt.get("rank")
                ),
                "claim_check": _claim_check_summary(attempt),
                "checks": _checks_summary(attempt),
                "decision": DECISION_PENDING,
                "reviewer": None,
                "note": None,
                "alternatives": [],
            }
            items_by_anchor[key] = item
            items.append(item)
    return items, skipped


def build_review_queue(documents: Sequence[DiagnosticsDocument], *, run_id: str) -> dict[str, Any]:
    """Build the review-queue document for *documents* (one run)."""
    items, skipped = collect_review_items(documents)
    return {
        "version": REVIEW_QUEUE_VERSION,
        "run_id": run_id,
        "generated_from": {
            "diagnostics": [document.path.as_posix() for document in documents],
        },
        "counts": {
            "diagnostics_files": len(documents),
            "review_items": len(items),
            "skipped_attempts": len(skipped),
        },
        "review_instructions": list(REVIEW_INSTRUCTIONS),
        "data_handling": DATA_HANDLING_NOTE,
        "items": items,
        "skipped_attempts": skipped,
    }


class _ReviewDumper(yaml.SafeDumper):
    """YAML dumper that writes multi-line strings as literal blocks."""


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    # PyYAML falls back to a quoted scalar when a literal block cannot hold the
    # text (tabs, trailing spaces), so every string still round-trips exactly.
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_ReviewDumper.add_representer(str, _represent_str)


def dump_review_queue(queue: Mapping[str, Any]) -> str:
    """Serialize *queue* as review-friendly YAML (literal blocks, key order kept)."""
    return yaml.dump(
        queue,
        Dumper=_ReviewDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=1_000_000,
    )


def write_review_queue(queue: Mapping[str, Any], path: Path) -> Path:
    """Write *queue* as YAML to *path* and return the resolved path."""
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(dump_review_queue(queue), encoding="utf-8", newline="\n")
    return resolved


def load_review_queue(path: Path) -> dict[str, Any]:
    """Load a review-queue YAML file, rejecting a malformed structure."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReviewError(f"cannot read review queue {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ReviewError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ReviewError(f"{path}: review queue must be a YAML mapping")
    items = data.get("items")
    if not isinstance(items, list):
        raise ReviewError(f"{path}: review queue must contain an items list")
    queue = dict(data)
    queue["items"] = items
    return queue


# --- decision application --------------------------------------------------


def normalize_decision(value: Any) -> str:
    """Return the normalized decision value (``""`` when missing)."""
    if not isinstance(value, str):
        return ""
    return value.strip().lower()


def _index_documents(
    documents: Sequence[DiagnosticsDocument],
) -> dict[str, DiagnosticsDocument]:
    indexed: dict[str, DiagnosticsDocument] = {}
    for document in documents:
        existing = indexed.get(document.source_id)
        if existing is not None:
            raise ReviewError(
                f"diagnostics for source_id {document.source_id!r} loaded twice "
                f"({existing.path} and {document.path})"
            )
        indexed[document.source_id] = document
    return indexed


def _verify_item_anchor(item: Mapping[str, Any], document: DiagnosticsDocument) -> Block:
    """Verify the item's anchor and block text against *document*."""
    item_id = str(item.get("id") or "?")
    anchor_id = item.get("anchor_id")
    if not isinstance(anchor_id, str) or not anchor_id:
        raise ReviewError(f"review item {item_id!r}: anchor_id is required")
    block = next((block for block in document.blocks if block.anchor_id == anchor_id), None)
    if block is None:
        raise ReviewError(
            f"review item {item_id!r}: anchor_id {anchor_id!r} is not in the diagnostics blocks "
            f"for source_id {document.source_id!r} ({document.path})"
        )
    expected_sha = item.get("block_sha256")
    if not isinstance(expected_sha, str) or not expected_sha:
        raise ReviewError(
            f"review item {item_id!r}: block_sha256 is required to verify the anchor block"
        )
    actual_sha = sha256_text(block.text)
    if expected_sha != actual_sha:
        raise ReviewError(
            f"review item {item_id!r}: block_sha256 {expected_sha[:12]} does not match the "
            f"diagnostics block {anchor_id!r} ({actual_sha[:12]})"
        )
    expected_excerpt = item.get("block_excerpt")
    if not isinstance(expected_excerpt, str):
        raise ReviewError(
            f"review item {item_id!r}: block_excerpt is required to verify the anchor block"
        )
    actual_excerpt = excerpt_text(block.text)
    if expected_excerpt != actual_excerpt:
        raise ReviewError(
            f"review item {item_id!r}: block_excerpt does not match the diagnostics block "
            f"{anchor_id!r}"
        )
    return block


def _validate_items(
    queue: Mapping[str, Any], documents: dict[str, DiagnosticsDocument]
) -> list[tuple[dict[str, Any], DiagnosticsDocument, Block]]:
    items = queue.get("items")
    if not isinstance(items, list):
        raise ReviewError("review queue must contain an items list")
    validated: list[tuple[dict[str, Any], DiagnosticsDocument, Block]] = []
    seen_ids: set[str] = set()
    for raw_item in items:
        if not isinstance(raw_item, Mapping):
            raise ReviewError("review queue items must be mappings")
        item = dict(raw_item)
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id.strip():
            raise ReviewError("review item without id")
        if item_id in seen_ids:
            raise ReviewError(f"duplicate review item id {item_id!r}")
        seen_ids.add(item_id)
        source_id = item.get("source_id")
        if not isinstance(source_id, str) or not source_id:
            raise ReviewError(f"review item {item_id!r}: source_id is required")
        document = documents.get(source_id)
        if document is None:
            raise ReviewError(
                f"review item {item_id!r}: no diagnostics loaded for source_id {source_id!r} "
                f"(loaded: {', '.join(sorted(documents)) or 'none'})"
            )
        block = _verify_item_anchor(item, document)
        validated.append((item, document, block))
    return validated


def _select_document(
    documents: Sequence[DiagnosticsDocument],
    indexed: Mapping[str, DiagnosticsDocument],
    approved: Sequence[tuple[dict[str, Any], DiagnosticsDocument, Block]],
    source_id: str | None,
) -> DiagnosticsDocument:
    if source_id is not None:
        document = indexed.get(source_id)
        if document is None:
            raise ReviewError(f"no diagnostics loaded for source_id {source_id!r}")
        return document
    if len(documents) == 1:
        return documents[0]
    approved_sources = {document.source_id for _, document, _ in approved}
    if len(approved_sources) == 1:
        return indexed[next(iter(approved_sources))]
    if not approved_sources:
        raise ReviewError(
            f"diagnostics contain {len(documents)} source_ids and no item is approved; "
            "pass --source-id to choose the candidate document"
        )
    raise ReviewError(
        "approved items span several source_ids ("
        + ", ".join(sorted(approved_sources))
        + "); run apply once per source_id with distinct --output paths"
    )


@dataclass(frozen=True)
class _CandidateBuild:
    """Intermediate texts and edit records for one candidate document."""

    original_text: str
    candidate_text: str
    auto_applied: tuple[AutoAppliedEdit, ...]
    applied: tuple[AppliedEdit, ...]
    not_applied: tuple[NotAppliedEdit, ...]


def _candidate_blocks(
    document: DiagnosticsDocument, approved: Sequence[tuple[dict[str, Any], Block]]
) -> _CandidateBuild:
    """Build the candidate text for *document* from auto and approved edits."""
    block_texts = {block.anchor_id: block.text for block in document.blocks}
    auto_applied: list[AutoAppliedEdit] = []
    auto_applied_anchors: set[str] = set()
    for attempt in _attempts(document.data):
        if attempt.get("status") != "applied":
            continue
        anchor_id = str(attempt.get("anchor_id") or "")
        applied_text = attempt.get("applied_text")
        if not isinstance(applied_text, str) or not applied_text:
            proposed = attempt.get("proposed_text")
            applied_text = proposed if isinstance(proposed, str) and proposed else None
        if anchor_id not in block_texts or applied_text is None:
            raise ReviewError(
                f"diagnostics for source_id {document.source_id!r} record an applied edit for "
                f"anchor {anchor_id!r} without a usable applied_text"
            )
        original_text = attempt.get("original_text")
        if isinstance(original_text, str) and original_text != block_texts[anchor_id]:
            raise ReviewError(
                f"diagnostics for source_id {document.source_id!r} record original_text for "
                f"anchor {anchor_id!r} that differs from extraction.blocks"
            )
        if anchor_id in auto_applied_anchors:
            raise ReviewError(
                f"diagnostics for source_id {document.source_id!r} apply two edits to anchor "
                f"{anchor_id!r}"
            )
        added = len(applied_text) - len(block_texts[anchor_id])
        block_texts[anchor_id] = applied_text
        auto_applied_anchors.add(anchor_id)
        auto_applied.append(
            AutoAppliedEdit(source_id=document.source_id, anchor_id=anchor_id, added_chars=added)
        )

    applied: list[AppliedEdit] = []
    not_applied: list[NotAppliedEdit] = []
    for item, block in approved:
        item_id = str(item["id"])
        addition = item.get("addition")
        if not isinstance(addition, str) or not addition.strip():
            not_applied.append(
                NotAppliedEdit(
                    item_id=item_id,
                    source_id=document.source_id,
                    anchor_id=block.anchor_id,
                    decision=DECISION_APPROVE,
                    reason="no_change",
                    detail="addition is empty",
                )
            )
            continue
        if block.anchor_id in auto_applied_anchors:
            raise ReviewError(
                f"review item {item_id!r} approves anchor {block.anchor_id!r}, which already "
                "received an auto-applied edit in the diagnostics; review that block again"
            )
        raw_grounding = item.get("grounding")
        grounding = (
            [str(value) for value in raw_grounding] if isinstance(raw_grounding, list) else []
        )
        original_text = block.text
        new_text = append_addition(original_text, addition)
        candidate_blocks = tuple(
            replace(candidate, text=new_text)
            if candidate.anchor_id == block.anchor_id
            else candidate
            for candidate in document.blocks
        )
        checks = (
            check_addition_changed(addition),
            check_grounding(grounding),
            check_preserve_citations(original_text, addition),
            check_preserve_numbers(original_text, addition),
            verify_locality(document.blocks, candidate_blocks, block.anchor_id),
        )
        failed = next((check for check in checks if not check.passed), None)
        if failed is not None:
            not_applied.append(
                NotAppliedEdit(
                    item_id=item_id,
                    source_id=document.source_id,
                    anchor_id=block.anchor_id,
                    decision=DECISION_APPROVE,
                    reason=_GUARDRAIL_REASONS.get(failed.name, failed.name),
                    detail=failed.detail,
                )
            )
            continue
        block_texts[block.anchor_id] = new_text
        added = new_text[len(original_text) :]
        applied.append(
            AppliedEdit(
                item_id=item_id,
                source_id=document.source_id,
                anchor_id=block.anchor_id,
                rank=item.get("rank") if isinstance(item.get("rank"), int) else None,
                addition_chars=len(added),
                addition_excerpt=excerpt_text(
                    addition.strip(), max_chars=SUMMARY_ADDITION_EXCERPT_CHARS
                ),
                protected_keywords=protected_section_keywords(block, document.blocks),
                reviewer=item.get("reviewer") if isinstance(item.get("reviewer"), str) else None,
                note=item.get("note") if isinstance(item.get("note"), str) else None,
            )
        )

    original_text_all = "".join(block.text for block in document.blocks)
    candidate_text = "".join(block_texts[block.anchor_id] for block in document.blocks)
    return _CandidateBuild(
        original_text=original_text_all,
        candidate_text=candidate_text,
        auto_applied=tuple(auto_applied),
        applied=tuple(applied),
        not_applied=tuple(not_applied),
    )


def _split_decisions(
    validated: Sequence[tuple[dict[str, Any], DiagnosticsDocument, Block]],
) -> tuple[
    list[tuple[dict[str, Any], DiagnosticsDocument, Block]],
    list[NotAppliedEdit],
]:
    """Split validated items into approved pairs and not-applied records."""
    approved: list[tuple[dict[str, Any], DiagnosticsDocument, Block]] = []
    not_applied: list[NotAppliedEdit] = []
    for item, document, block in validated:
        decision = normalize_decision(item.get("decision"))
        if decision == DECISION_APPROVE:
            approved.append((item, document, block))
            continue
        if decision == DECISION_REJECT:
            reason = REASON_REVIEWER_REJECT
        elif decision in ("", DECISION_PENDING):
            reason = REASON_PENDING
        else:
            reason = REASON_INVALID_DECISION
        note = item.get("note")
        detail = note.strip() if isinstance(note, str) and note.strip() else None
        if reason == REASON_INVALID_DECISION:
            detail = f"decision={decision!r}" + (f"; {detail}" if detail else "")
        not_applied.append(
            NotAppliedEdit(
                item_id=str(item["id"]),
                source_id=document.source_id,
                anchor_id=block.anchor_id,
                decision=decision,
                reason=reason,
                detail=detail,
            )
        )
    return approved, not_applied


def _reject_duplicate_anchors(
    approved: Sequence[tuple[dict[str, Any], DiagnosticsDocument, Block]],
) -> None:
    """Raise when two approved items target the same anchor of one source."""
    seen_anchors: dict[tuple[str, str], str] = {}
    for item, document, block in approved:
        key = (document.source_id, block.anchor_id)
        previous = seen_anchors.get(key)
        if previous is not None:
            raise ReviewError(
                f"review items {previous!r} and {item['id']!r} both approve anchor "
                f"{block.anchor_id!r} of source_id {document.source_id!r}; at most one addition "
                "per anchor may be applied"
            )
        seen_anchors[key] = str(item["id"])


def _ordered_not_applied(
    validated: Sequence[tuple[dict[str, Any], DiagnosticsDocument, Block]],
    not_applied: Sequence[NotAppliedEdit],
    build_not_applied: Sequence[NotAppliedEdit],
) -> tuple[NotAppliedEdit, ...]:
    """Return not-applied entries in the original review-queue item order."""
    combined = tuple(not_applied) + tuple(build_not_applied)
    order = {str(item["id"]): index for index, (item, _, _) in enumerate(validated)}
    return tuple(sorted(combined, key=lambda entry: order.get(entry.item_id, 0)))


def _result_for_document(
    document: DiagnosticsDocument,
    validated: Sequence[tuple[dict[str, Any], DiagnosticsDocument, Block]],
    document_approved: Sequence[tuple[dict[str, Any], Block]],
    not_applied: Sequence[NotAppliedEdit],
    *,
    run_id: str,
) -> ApplyResult:
    """Build the candidate text and result for one document."""
    build = _candidate_blocks(document, document_approved)
    combined = _ordered_not_applied(validated, not_applied, build.not_applied)
    return ApplyResult(
        run_id=run_id,
        source_id=document.source_id,
        original_text=build.original_text,
        candidate_text=build.candidate_text,
        auto_applied=build.auto_applied,
        applied=build.applied,
        not_applied=combined,
    )


def apply_review(
    documents: Sequence[DiagnosticsDocument],
    queue: Mapping[str, Any],
    *,
    run_id: str,
    source_id: str | None = None,
) -> ApplyResult:
    """Apply approved review items and return the candidate document result."""
    indexed = _index_documents(documents)
    validated = _validate_items(queue, indexed)
    approved, not_applied = _split_decisions(validated)
    _reject_duplicate_anchors(approved)

    document = _select_document(documents, indexed, approved, source_id)
    other_sources = sorted(
        {
            (item["id"], other.source_id)
            for item, other, _ in approved
            if other.source_id != document.source_id
        }
    )
    if other_sources:
        listed = ", ".join(f"{item_id} ({sid})" for item_id, sid in other_sources)
        raise ReviewError(
            f"approved items target another source than the candidate document "
            f"({document.source_id!r}): {listed}; run apply once per source_id with distinct "
            "--output paths"
        )

    document_approved = [
        (item, block) for item, other, block in approved if other.source_id == document.source_id
    ]
    return _result_for_document(document, validated, document_approved, not_applied, run_id=run_id)


def apply_approved_edits(
    document: DiagnosticsDocument,
    queue: Mapping[str, Any],
    *,
    run_id: str,
    base_text: str | None = None,
    optimized_text: str | None = None,
) -> ApplyResult:
    """Apply the approved review items of *queue* to a single diagnostics document.

    This is the shared single-document entry point for the measurement runners
    (``benchmarks/live/pool_runner.py`` and ``benchmarks/live/qi_geo_h1.py``).
    It applies only the ``approve`` items of *queue* to ``extraction.blocks`` of
    *document* and returns the rebuilt text plus what was applied and skipped,
    using the same checks as the CLI ``apply`` command (issue #32):

    * every queue item's ``source_id`` must equal ``document.source_id``;
    * ``anchor_id`` must exist in ``extraction.blocks`` and both
      ``block_sha256`` and ``block_excerpt`` must match that block;
    * at most one approved item may target an anchor, and an anchor that
      already received an auto-applied edit (``status: applied``) cannot be
      approved again;
    * approved items are re-checked with the stage 08 guardrails. A guardrail
      violation is **skipped and recorded** in ``not_applied`` with its reason
      (it does not raise), matching the CLI ``apply`` behaviour; callers record
      the skip count and continue with the accepted edits.

    Optional consistency checks raise :class:`ReviewError` when the diagnostics
    do not belong to the text the runner is about to measure:

    * *base_text*: the pre-optimization document text that ``extraction.blocks``
      must reproduce (the ``pool.max_chars``-truncated target document in
      ``pool_runner.py``, the full article in ``qi_geo_h1.py``);
    * *optimized_text*: the optimizer output that the blocks plus the
      diagnostics' auto-applied edits must reproduce before review additions.

    Structural mismatches (source_id, anchor, block hash/excerpt, base or
    optimized text) raise :class:`ReviewError`; callers let that abort the run.
    """
    items = queue.get("items")
    if not isinstance(items, list):
        raise ReviewError("review queue must contain an items list")
    for raw_item in items:
        if not isinstance(raw_item, Mapping):
            continue
        item_source_id = raw_item.get("source_id")
        if (
            isinstance(item_source_id, str)
            and item_source_id
            and item_source_id != document.source_id
        ):
            raise ReviewError(
                f"review item {raw_item.get('id')!r}: source_id {item_source_id!r} does not "
                f"match the target document source_id {document.source_id!r}"
            )
    indexed = {document.source_id: document}
    validated = _validate_items(queue, indexed)
    approved, not_applied = _split_decisions(validated)
    _reject_duplicate_anchors(approved)

    auto_only = _candidate_blocks(document, ())
    if base_text is not None and auto_only.original_text != base_text:
        raise ReviewError(
            f"diagnostics for source_id {document.source_id!r} do not match the target "
            "document: extraction.blocks do not reproduce the document text "
            f"(blocks={len(auto_only.original_text)} chars "
            f"sha256={sha256_text(auto_only.original_text)[:12]}, "
            f"target={len(base_text)} chars sha256={sha256_text(base_text)[:12]})"
        )
    if optimized_text is not None and auto_only.candidate_text != optimized_text:
        raise ReviewError(
            f"diagnostics for source_id {document.source_id!r} do not match the optimized "
            "document: extraction.blocks plus auto-applied edits differ from the optimizer "
            f"output (diagnostics={len(auto_only.candidate_text)} chars "
            f"sha256={sha256_text(auto_only.candidate_text)[:12]}, "
            f"optimized={len(optimized_text)} chars sha256={sha256_text(optimized_text)[:12]})"
        )
    document_approved = [(item, block) for item, _, block in approved]
    return _result_for_document(document, validated, document_approved, not_applied, run_id=run_id)


def build_review_record(
    result: ApplyResult,
    *,
    review_file: str,
    review_file_sha256: str,
) -> dict[str, Any]:
    """Return the manifest/results record for an applied review file.

    ``counts`` mirrors :meth:`ApplyResult.summary`; ``decision_counts``
    groups the review decisions (``approve`` includes both applied and
    guardrail-blocked approvals, which are also split out explicitly).
    """
    summary = result.summary()
    counts = dict(summary["counts"])
    reason_counts = summary["not_applied_reason_counts"]
    decision_counts = {
        "approve": counts["approved_applied"] + counts["guardrail_blocked"],
        "approve_applied": counts["approved_applied"],
        "approve_guardrail_blocked": counts["guardrail_blocked"],
        "reject": reason_counts.get(REASON_REVIEWER_REJECT, 0),
        "pending": reason_counts.get(REASON_PENDING, 0),
        "invalid_decision": reason_counts.get(REASON_INVALID_DECISION, 0),
    }
    return {
        "applied": True,
        "review_file": review_file,
        "review_file_sha256": review_file_sha256,
        "run_id": summary["run_id"],
        "source_id": summary["source_id"],
        "original_chars": summary["original_chars"],
        "candidate_chars": summary["candidate_chars"],
        "delta_chars": summary["delta_chars"],
        "counts": counts,
        "decision_counts": decision_counts,
        "not_applied_reason_counts": summary["not_applied_reason_counts"],
        "not_applied_decision_counts": summary["not_applied_decision_counts"],
        "auto_applied": summary["auto_applied"],
        "approved_applied": summary["approved_applied"],
        "not_applied": summary["not_applied"],
    }


# --- output handling and summary -------------------------------------------


def is_within(path: Path, base: Path) -> bool:
    """Return whether *path* resolves inside *base*."""
    try:
        path.expanduser().resolve().relative_to(base.expanduser().resolve())
    except ValueError:
        return False
    return True


def check_output_path(path: Path, experiments_dir: Path, *, force: bool = False) -> str | None:
    """Allow writes under *experiments_dir*; otherwise require *force*.

    Returns a warning message when *force* overrides the check, ``None`` when
    the path is inside *experiments_dir*, and raises :class:`ReviewError` when
    the path is outside and *force* is false.
    """
    if is_within(path, experiments_dir):
        return None
    if not force:
        raise ReviewError(
            f"refusing to write {path} outside {experiments_dir}: the output contains article "
            "text or proposals, which must stay under experiments/ (protocol §5.1・§5.2). "
            "Pass --force to override."
        )
    return (
        f"warning: writing {path} outside {experiments_dir} (--force); "
        "do not commit article text or proposals (protocol §5.2)"
    )


def write_candidate_text(path: Path, text: str) -> Path:
    """Write the candidate document text to *path* and return the resolved path."""
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(text, encoding="utf-8", newline="\n")
    return resolved


def format_summary(result: ApplyResult, *, output: Path | None, dry_run: bool) -> str:
    """Render the apply summary: applied, not applied, and the content-gate notice."""
    summary = result.summary()
    counts = summary["counts"]
    reason_counts = summary["not_applied_reason_counts"]
    decision_counts = summary["not_applied_decision_counts"]
    lines = [
        f"qi_geo review apply run_id={result.run_id} source_id={result.source_id}",
        f"original_chars={summary['original_chars']} candidate_chars={summary['candidate_chars']} "
        f"delta_chars={summary['delta_chars']:+d}",
        f"auto_applied={counts['auto_applied']} approved_applied={counts['approved_applied']} "
        f"not_applied={counts['not_applied']} guardrail_blocked={counts['guardrail_blocked']}",
        "not_applied_reasons="
        + (", ".join(f"{key}:{value}" for key, value in reason_counts.items()) or "none"),
        "not_applied_decisions="
        + (", ".join(f"{key}:{value}" for key, value in decision_counts.items()) or "none"),
    ]
    for entry in result.auto_applied:
        lines.append(f"auto_applied_edit: anchor={entry.anchor_id} added_chars={entry.added_chars}")
    for entry in result.applied:
        keywords = ",".join(entry.protected_keywords) or "none"
        lines.append(
            f"applied_edit: item={entry.item_id} anchor={entry.anchor_id} "
            f"added_chars={entry.addition_chars} protected_keywords={keywords} "
            f"reviewer={entry.reviewer or '(none)'}"
        )
    for entry in result.not_applied:
        lines.append(
            f"not_applied_edit: item={entry.item_id} anchor={entry.anchor_id or '(none)'} "
            f"decision={entry.decision or '(empty)'} reason={entry.reason}"
            + (f" detail={entry.detail}" if entry.detail else "")
        )
    if result.applied:
        keywords: list[str] = []
        for entry in result.applied:
            for keyword in entry.protected_keywords:
                if keyword not in keywords:
                    keywords.append(keyword)
        lines.append(
            f"protected_section_notice: 保護セクション（{', '.join(keywords) or '一致語なし'}）の"
            f"提案を {len(result.applied)} 件適用した。最終判断はコンテンツゲート（別リポジトリ）で"
            "行う（protocol §5.1・§9.6・§11.10）。"
        )
    else:
        lines.append(
            "protected_section_notice: 保護セクション提案の適用は 0 件。最終判断はコンテンツゲート"
            "（別リポジトリ）で行う（protocol §5.1・§9.6・§11.10）。"
        )
    if output is not None:
        lines.append(f"output={output}")
    lines.append(f"dry_run={str(dry_run).lower()}")
    return "\n".join(lines)


# --- CLI -------------------------------------------------------------------


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", default=None, help="run id under the experiments directory")
    source.add_argument(
        "--diagnostics",
        default=None,
        help="diagnostics JSON file, qi_geo directory, or run directory",
    )
    parser.add_argument(
        "--experiments-dir",
        default=DEFAULT_EXPERIMENTS_DIR,
        help=f"experiments directory (default: {DEFAULT_EXPERIMENTS_DIR})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be written without writing any file",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow writing outside the experiments directory (warns explicitly)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Export and apply the human review queue for protected-section QI-GEO "
            "edit proposals (issue #20)."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser(
        "export", help="write the review queue YAML from run diagnostics"
    )
    _add_common_arguments(export_parser)
    export_parser.add_argument(
        "--output",
        default=None,
        help=f"review queue path (default: <run dir>/{DEFAULT_REVIEW_FILENAME})",
    )

    apply_parser = subparsers.add_parser(
        "apply", help="apply approved additions and write the candidate document text"
    )
    _add_common_arguments(apply_parser)
    apply_parser.add_argument(
        "--review",
        default=None,
        help=f"review queue YAML (default: <run dir>/{DEFAULT_REVIEW_FILENAME})",
    )
    apply_parser.add_argument(
        "--output",
        default=None,
        help=(
            "candidate text path (default: <run dir>/"
            f"{CANDIDATE_FILENAME_TEMPLATE.format(run_id='<run_id>')})"
        ),
    )
    apply_parser.add_argument(
        "--source-id",
        default=None,
        help="source_id of the candidate document (required when diagnostics hold several)",
    )
    return parser


def _run_export(args: argparse.Namespace) -> int:
    experiments_dir = Path(args.experiments_dir).expanduser().resolve()
    run_dir, diagnostics_paths = resolve_diagnostics(args.run_id, args.diagnostics, experiments_dir)
    run_id = run_dir.name
    documents = load_diagnostics_documents(diagnostics_paths, run_dir=run_dir)
    queue = build_review_queue(documents, run_id=run_id)
    output = Path(args.output) if args.output else run_dir / DEFAULT_REVIEW_FILENAME
    warning = check_output_path(output, experiments_dir, force=args.force)
    if warning:
        print(warning, file=sys.stderr)
    counts = queue["counts"]
    if args.dry_run:
        print(
            f"dry_run=true run_id={run_id} diagnostics={counts['diagnostics_files']} "
            f"review_items={counts['review_items']} "
            f"skipped_attempts={counts['skipped_attempts']} output={output}"
        )
        return 0
    written = write_review_queue(queue, output)
    print(
        f"run_id={run_id} diagnostics={counts['diagnostics_files']} "
        f"review_items={counts['review_items']} "
        f"skipped_attempts={counts['skipped_attempts']} output={written}"
    )
    return 0


def _run_apply(args: argparse.Namespace) -> int:
    experiments_dir = Path(args.experiments_dir).expanduser().resolve()
    run_dir, diagnostics_paths = resolve_diagnostics(args.run_id, args.diagnostics, experiments_dir)
    run_id = run_dir.name
    documents = load_diagnostics_documents(diagnostics_paths, run_dir=run_dir)
    review_path = Path(args.review) if args.review else run_dir / DEFAULT_REVIEW_FILENAME
    queue = load_review_queue(review_path)
    result = apply_review(documents, queue, run_id=run_id, source_id=args.source_id)
    output = (
        Path(args.output)
        if args.output
        else run_dir / CANDIDATE_FILENAME_TEMPLATE.format(run_id=run_id)
    )
    warning = check_output_path(output, experiments_dir, force=args.force)
    if warning:
        print(warning, file=sys.stderr)
    written: Path | None = None
    if not args.dry_run:
        written = write_candidate_text(output, result.candidate_text)
    print(format_summary(result, output=written or output, dry_run=args.dry_run))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/qi_geo_review.py ...``."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "export":
            return _run_export(args)
        return _run_apply(args)
    except Exception as exc:  # noqa: BLE001 - CLI boundary reports any failure
        print(f"qi_geo review error: {format_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CANDIDATE_FILENAME_TEMPLATE",
    "DATA_HANDLING_NOTE",
    "DEFAULT_EXPERIMENTS_DIR",
    "DEFAULT_REVIEW_FILENAME",
    "EXCERPT_MAX_CHARS",
    "REVIEW_INSTRUCTIONS",
    "REVIEW_QUEUE_VERSION",
    "AppliedEdit",
    "ApplyResult",
    "AutoAppliedEdit",
    "DiagnosticsDocument",
    "NotAppliedEdit",
    "ReviewError",
    "apply_review",
    "build_parser",
    "build_review_queue",
    "check_output_path",
    "collect_review_items",
    "dump_review_queue",
    "excerpt_text",
    "format_summary",
    "is_within",
    "load_diagnostics_document",
    "load_diagnostics_documents",
    "load_review_queue",
    "main",
    "normalize_decision",
    "resolve_diagnostics",
    "write_candidate_text",
    "write_review_queue",
]
