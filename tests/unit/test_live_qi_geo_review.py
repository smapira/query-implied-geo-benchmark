"""Tests for the protected-section human review queue tool (issue #20).

Every test runs offline with synthetic diagnostics built in the test: no LLM
call, no network access, and no real article or proposal text.
"""

from __future__ import annotations

import hashlib
import json
import socket
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live.qi_geo_review import (
    EXCERPT_MAX_CHARS,
    ReviewError,
    apply_approved_edits,
    apply_review,
    build_review_queue,
    build_review_record,
    check_output_path,
    dump_review_queue,
    excerpt_text,
    load_diagnostics_document,
    load_diagnostics_documents,
    load_review_queue,
    main,
    normalize_decision,
    write_review_queue,
)
from qigeo.optimizers.qi_geo.diagnostics import sanitize_source_id
from qigeo.optimizers.qi_geo.edits import append_addition

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_ID = "20261221T000000Z-review01"
SOURCE_ID = "synthetic_target_source_0"
MARKER = "SECRET-REVIEW-MARKER-" + "zzq"

HEADING = "# Synthetic CBX guide\n\n"
SAFETY_HEADING = "## 安全性と医療\n\n"
PLAIN_BLOCK = "Alpha keeps the synthetic sample dry on the shelf.\n\n"
SAFETY_BLOCK = "Beta notes the sample stays cool.\n\n"
OTHER_BLOCK = "Gamma lists storage notes.\n\n"

AUTO_ADDITION = "It stays dry in clean storage."
SAFETY_ADDITION = f"Safety notes stay unchanged. {MARKER}"
DUPLICATE_ADDITION = "A second proposal for the same anchor."


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _blocks() -> list[dict[str, Any]]:
    texts = [
        ("b0001", "heading", HEADING),
        ("b0002", "paragraph", PLAIN_BLOCK),
        ("b0003", "heading", SAFETY_HEADING),
        ("b0004", "paragraph", SAFETY_BLOCK),
        ("b0005", "paragraph", OTHER_BLOCK),
    ]
    blocks: list[dict[str, Any]] = []
    offset = 0
    for anchor_id, kind, text in texts:
        blocks.append(
            {
                "anchor_id": anchor_id,
                "start": offset,
                "end": offset + len(text),
                "kind": kind,
                "text": text,
            }
        )
        offset += len(text)
    return blocks


def _document_text() -> str:
    return "".join(block["text"] for block in _blocks())


def _attempt(**overrides: Any) -> dict[str, Any]:
    attempt: dict[str, Any] = {
        "rank": 1,
        "anchor_id": "b0004",
        "concept": "Safety usage",
        "status": "discarded",
        "reason": "protected_section",
        "detail": "matched protected keyword(s): 安全性, 医療",
        "review_required": True,
        "mode": "addition",
        "addition": SAFETY_ADDITION,
        "grounding": ["safety notes", "storage conditions"],
        "original_text": SAFETY_BLOCK,
        "proposed_text": append_addition(SAFETY_BLOCK, SAFETY_ADDITION),
        "applied_text": None,
        "diff": None,
        "checks": [
            {
                "name": "protected_section",
                "status": "failed",
                "detail": "matched protected keyword(s): 安全性, 医療",
            }
        ],
    }
    attempt.update(overrides)
    return attempt


def _diagnostics(**overrides: Any) -> dict[str, Any]:
    blocks = _blocks()
    applied_text = append_addition(PLAIN_BLOCK, AUTO_ADDITION)
    attempts = [
        _attempt(
            rank=1,
            anchor_id="b0002",
            concept="Storage dryness",
            status="applied",
            reason=None,
            detail=None,
            review_required=False,
            addition=AUTO_ADDITION,
            grounding=["clean storage"],
            original_text=PLAIN_BLOCK,
            proposed_text=applied_text,
            applied_text=applied_text,
            checks=[{"name": "preserve_numbers", "status": "passed", "detail": None}],
        ),
        _attempt(rank=2),
        _attempt(
            rank=3,
            concept="Safety usage",
            addition=DUPLICATE_ADDITION,
        ),
        _attempt(
            rank=4,
            anchor_id="b0005",
            concept="Storage notes",
            reason="number_added",
            review_required=False,
            detail="added numeric token(s): 7",
        ),
        _attempt(
            rank=5,
            anchor_id="b0005",
            concept="Replacement proposal",
            mode="replacement",
            addition=None,
            grounding=[],
        ),
        _attempt(rank=6, anchor_id="b0099", concept="Unknown anchor"),
        _attempt(
            rank=7,
            anchor_id="b0002",
            concept="Already edited anchor",
            reason="anchor_already_edited",
            addition=None,
            grounding=[],
        ),
    ]
    data: dict[str, Any] = {
        "source_id": SOURCE_ID,
        "text_chars": len(_document_text()),
        "extraction_fallback": False,
        "extraction": {"blocks": blocks, "extraction_fallback": False},
        "ranking": {
            "ranked_gaps": [
                {
                    "rank": 2,
                    "score": 4.25,
                    "selected": True,
                    "gap": {
                        "concept": "Safety usage",
                        "explanation": "The block does not say how the sample is used.",
                        "rationale": "The safety heading mentions the sample.",
                        "confidence": 0.8,
                        "anchor_id": "b0004",
                    },
                    "confidence": 0.8,
                }
            ],
            "max_gaps": 5,
            "total_candidates": 1,
        },
        "edits": {
            "attempts": attempts,
            "edited_anchor_ids": ["b0002"],
            "review_required_anchor_ids": ["b0004"],
            "has_valid_edits": True,
        },
    }
    data.update(overrides)
    return data


def _write_run(tmp_path: Path, data: dict[str, Any] | None = None) -> Path:
    run_dir = tmp_path / "experiments" / RUN_ID
    qi_dir = run_dir / "qi_geo"
    qi_dir.mkdir(parents=True, exist_ok=True)
    path = qi_dir / f"{sanitize_source_id(SOURCE_ID)}.json"
    payload = data if data is not None else _diagnostics()
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _export_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "export",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        *extra,
    ]


def _apply_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "apply",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        *extra,
    ]


def _queue_path(tmp_path: Path) -> Path:
    return tmp_path / "experiments" / RUN_ID / "qi_geo_review.yaml"


def _candidate_path(tmp_path: Path) -> Path:
    return tmp_path / "experiments" / RUN_ID / f"cbx_candidate_{RUN_ID}.txt"


def _edit_queue(tmp_path: Path, **decisions: Any) -> dict[str, Any]:
    path = _queue_path(tmp_path)
    queue = yaml.safe_load(path.read_text(encoding="utf-8"))
    for item in queue["items"]:
        item["decision"] = decisions.get(item["id"], "pending")
    path.write_text(yaml.safe_dump(queue, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return queue


# --- export ----------------------------------------------------------------


def test_export_selects_review_required_and_protected_attempts(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))

    assert queue["version"] == 1
    assert queue["run_id"] == RUN_ID
    assert queue["generated_from"]["diagnostics"] == [
        f"qi_geo/{sanitize_source_id(SOURCE_ID)}.json"
    ]
    assert queue["counts"] == {
        "diagnostics_files": 1,
        "review_items": 1,
        "skipped_attempts": 3,
    }
    item = queue["items"][0]
    assert item["id"] == "r001"
    assert item["source_id"] == SOURCE_ID
    assert item["anchor_id"] == "b0004"
    assert item["anchor_kind"] == "paragraph"
    assert item["status"] == "discarded"
    assert item["reason"] == "protected_section"
    assert item["review_required"] is True
    assert item["protected_keywords"] == ["安全性", "医療"]
    assert item["addition"] == SAFETY_ADDITION
    assert item["grounding"] == ["safety notes", "storage conditions"]
    assert item["block_excerpt"] == SAFETY_BLOCK
    assert item["block_chars"] == len(SAFETY_BLOCK)
    assert len(item["block_sha256"]) == 64
    assert item["gap"]["explanation"] == "The block does not say how the sample is used."
    assert item["gap"]["rationale"] == "The safety heading mentions the sample."
    assert item["gap"]["score"] == 4.25
    assert item["decision"] == "pending"
    assert item["reviewer"] is None
    assert item["note"] is None
    assert [alt["addition"] for alt in item["alternatives"]] == [DUPLICATE_ADDITION]
    assert queue["review_instructions"]
    assert "experiments/" in queue["data_handling"]


def test_export_surfaces_claim_check_verdict_in_items(tmp_path: Path) -> None:
    """#38: 保護セクション項目に主張保持判定の結果を表示し、指示文でも確認を促す。"""
    data = _diagnostics()
    for attempt in data["edits"]["attempts"]:
        if attempt["anchor_id"] == "b0004":
            attempt["checks"] = [
                {
                    "name": "protected_section",
                    "status": "failed",
                    "detail": "matched protected keyword(s): 安全性, 医療",
                },
                {
                    "name": "claim_check",
                    "status": "failed",
                    "detail": "claims changed; added assessment",
                },
            ]
    _write_run(tmp_path, data)

    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))

    item = queue["items"][0]
    assert item["claim_check"] == {
        "status": "failed",
        "detail": "claims changed; added assessment",
    }
    assert any("claim_check" in line for line in queue["review_instructions"])


def test_export_records_skipped_attempts_with_reasons(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    skipped = {(entry["anchor_id"], entry["skip_reason"]) for entry in queue["skipped_attempts"]}
    assert skipped == {
        ("b0005", "no_addition"),
        ("b0099", "unknown_anchor"),
        ("b0002", "no_addition"),
    }
    # The non-review discard (number_added) never reaches the queue.
    assert all(entry["reason"] != "number_added" for entry in queue["skipped_attempts"])


def test_export_truncates_long_block_excerpt(tmp_path: Path) -> None:
    long_block = "α" * (EXCERPT_MAX_CHARS * 2) + "\n\n"
    blocks = [
        {
            "anchor_id": "b0001",
            "start": 0,
            "end": len(long_block),
            "kind": "paragraph",
            "text": long_block,
        }
    ]
    data = _diagnostics(
        extraction={"blocks": blocks, "extraction_fallback": False},
        edits={
            "attempts": [
                _attempt(
                    rank=1,
                    anchor_id="b0001",
                    original_text=long_block,
                    proposed_text=long_block + SAFETY_ADDITION,
                )
            ],
            "edited_anchor_ids": [],
            "review_required_anchor_ids": ["b0001"],
            "has_valid_edits": False,
        },
    )
    _write_run(tmp_path, data)
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    item = queue["items"][0]
    assert "中略" in item["block_excerpt"]
    assert len(item["block_excerpt"]) < len(long_block)
    assert item["block_excerpt"].startswith("α" * 10)
    assert item["block_chars"] == len(long_block)
    assert excerpt_text(long_block) == item["block_excerpt"]


def test_export_dry_run_writes_no_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--dry-run")) == 0
    assert not _queue_path(tmp_path).exists()
    stdout = capsys.readouterr().out
    assert "dry_run=true" in stdout
    assert "review_items=1" in stdout


def test_review_queue_yaml_uses_literal_blocks_and_round_trips(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    raw = _queue_path(tmp_path).read_text(encoding="utf-8")
    assert "block_excerpt: |" in raw
    assert "addition: " in raw
    multi_line = dump_review_queue({"items": [{"addition": "line one\nline two\n"}]})
    assert "addition: |" in multi_line
    queue = load_review_queue(_queue_path(tmp_path))
    assert queue["items"][0]["addition"] == SAFETY_ADDITION
    assert queue["items"][0]["block_excerpt"] == SAFETY_BLOCK


def test_export_rejects_output_outside_experiments(tmp_path: Path) -> None:
    _write_run(tmp_path)
    outside = tmp_path / "outside" / "queue.yaml"
    assert main(_export_args(tmp_path, "--output", str(outside))) == 1
    assert not outside.exists()
    assert main(_export_args(tmp_path, "--output", str(outside), "--force")) == 0
    assert outside.exists()


# --- apply -----------------------------------------------------------------


def test_apply_appends_only_approved_addition(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    _edit_queue(tmp_path, r001="approve")
    assert main(_apply_args(tmp_path)) == 0

    candidate = _candidate_path(tmp_path).read_text(encoding="utf-8")
    expected = (
        _document_text()
        .replace(SAFETY_BLOCK, append_addition(SAFETY_BLOCK, SAFETY_ADDITION))
        .replace(PLAIN_BLOCK, append_addition(PLAIN_BLOCK, AUTO_ADDITION))
    )
    assert candidate == expected
    # Every non-anchor block stays byte-identical.
    for block_text in (HEADING, SAFETY_HEADING, OTHER_BLOCK):
        assert block_text in candidate
    assert SAFETY_ADDITION in candidate
    assert AUTO_ADDITION in candidate


def test_apply_summary_reports_counts_and_protected_notice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    _edit_queue(tmp_path, r001="approve")
    assert main(_apply_args(tmp_path)) == 0
    stdout = capsys.readouterr().out
    assert "auto_applied=1 approved_applied=1 not_applied=0 guardrail_blocked=0" in stdout
    assert "applied_edit: item=r001 anchor=b0004" in stdout
    assert "protected_keywords=安全性,医療" in stdout
    assert "protected_section_notice: 保護セクション（安全性, 医療）" in stdout
    assert "コンテンツゲート" in stdout
    assert "dry_run=false" in stdout


def test_apply_skips_reject_pending_and_unknown_decisions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = _edit_queue(tmp_path, r001="reject")
    assert main(_apply_args(tmp_path)) == 0
    stdout = capsys.readouterr().out
    assert "approved_applied=0 not_applied=1" in stdout
    assert "not_applied_reasons=reviewer_reject:1" in stdout
    assert _candidate_path(tmp_path).read_text(encoding="utf-8") == _document_text().replace(
        PLAIN_BLOCK, append_addition(PLAIN_BLOCK, AUTO_ADDITION)
    )

    # pending, empty, and unknown decisions are never applied either.
    for decision, reason in (
        ("pending", "pending"),
        ("", "pending"),
        (None, "pending"),
        ("approve-ish", "invalid_decision"),
    ):
        queue["items"][0]["decision"] = decision
        result = apply_review(
            load_diagnostics_documents([_write_run(tmp_path)]),
            queue,
            run_id=RUN_ID,
        )
        assert result.applied == ()
        assert [entry.reason for entry in result.not_applied] == [reason]


def test_apply_accepts_decision_case_and_whitespace(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = _edit_queue(tmp_path, r001="  APPROVE ")
    result = apply_review(load_diagnostics_documents([_write_run(tmp_path)]), queue, run_id=RUN_ID)
    assert [entry.item_id for entry in result.applied] == ["r001"]
    assert normalize_decision(" Approve\n") == "approve"


def test_apply_rejects_added_number_even_when_approved(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = _edit_queue(tmp_path, r001="approve")
    queue["items"][0]["addition"] = "Safety notes: use 7 ml per day."
    result = apply_review(load_diagnostics_documents([_write_run(tmp_path)]), queue, run_id=RUN_ID)
    assert result.applied == ()
    assert [entry.reason for entry in result.not_applied] == ["number_added"]
    assert MARKER not in result.candidate_text
    assert result.candidate_text == _document_text().replace(
        PLAIN_BLOCK, append_addition(PLAIN_BLOCK, AUTO_ADDITION)
    )


def test_apply_rejects_added_citation_url_and_source_marker(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    for addition in (
        "Safety notes cite 【1】 as before.",
        "Safety notes follow https://example.com/guide today.",
        "Safety notes follow 出典: 一次資料 today.",
    ):
        queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
        queue["items"][0]["decision"] = "approve"
        queue["items"][0]["addition"] = addition
        result = apply_review(documents, queue, run_id=RUN_ID)
        assert result.applied == ()
        assert [entry.reason for entry in result.not_applied] == ["citation_added"]


def test_apply_rejects_empty_addition_and_empty_grounding(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    queue["items"][0]["decision"] = "approve"
    queue["items"][0]["addition"] = "   "
    result = apply_review(documents, queue, run_id=RUN_ID)
    assert [entry.reason for entry in result.not_applied] == ["no_change"]

    queue["items"][0]["addition"] = SAFETY_ADDITION
    queue["items"][0]["grounding"] = []
    result = apply_review(documents, queue, run_id=RUN_ID)
    assert [entry.reason for entry in result.not_applied] == ["missing_grounding"]


def test_apply_rejects_duplicate_approved_anchor(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    duplicate = dict(queue["items"][0])
    duplicate["id"] = "r002"
    duplicate["addition"] = DUPLICATE_ADDITION
    queue["items"][0]["decision"] = "approve"
    duplicate["decision"] = "approve"
    queue["items"].append(duplicate)
    with pytest.raises(ReviewError, match="both approve anchor"):
        apply_review(documents, queue, run_id=RUN_ID)


def test_apply_rejects_anchor_mismatch(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    queue["items"][0]["anchor_id"] = "b0404"
    queue["items"][0]["decision"] = "approve"
    with pytest.raises(ReviewError, match="is not in the diagnostics blocks"):
        apply_review(documents, queue, run_id=RUN_ID)


def test_apply_rejects_block_text_mismatch(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    original_sha = queue["items"][0]["block_sha256"]
    queue["items"][0]["decision"] = "approve"
    queue["items"][0]["block_sha256"] = "0" * 64
    with pytest.raises(ReviewError, match="block_sha256"):
        apply_review(documents, queue, run_id=RUN_ID)

    queue["items"][0]["block_sha256"] = original_sha
    queue["items"][0]["block_excerpt"] = SAFETY_BLOCK + "tampered"
    with pytest.raises(ReviewError, match="block_excerpt"):
        apply_review(documents, queue, run_id=RUN_ID)


def test_apply_review_rejects_anchor_with_auto_applied_edit(tmp_path: Path) -> None:
    _write_run(tmp_path)
    documents = load_diagnostics_documents([_write_run(tmp_path)])
    assert main(_export_args(tmp_path)) == 0
    queue = yaml.safe_load(_queue_path(tmp_path).read_text(encoding="utf-8"))
    # Point the approved item at the auto-edited anchor b0002 while keeping the
    # anchor's real block hash and excerpt, so only the conflict check can fail.
    item = queue["items"][0]
    item["anchor_id"] = "b0002"
    item["block_sha256"] = hashlib.sha256(PLAIN_BLOCK.encode("utf-8")).hexdigest()
    item["block_excerpt"] = PLAIN_BLOCK
    item["decision"] = "approve"
    with pytest.raises(ReviewError, match="already received an auto-applied edit"):
        apply_review(documents, queue, run_id=RUN_ID)


# --- shared single-document application (issue #32) ------------------------


def _auto_only_text() -> str:
    return _document_text().replace(PLAIN_BLOCK, append_addition(PLAIN_BLOCK, AUTO_ADDITION))


def test_apply_approved_edits_applies_only_approve_and_checks_texts(tmp_path: Path) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["decision"] = "approve"
    base_text = _document_text()
    optimized_text = _auto_only_text()

    result = apply_approved_edits(
        document,
        queue,
        run_id=RUN_ID,
        base_text=base_text,
        optimized_text=optimized_text,
    )

    assert [entry.item_id for entry in result.applied] == ["r001"]
    assert result.source_id == SOURCE_ID
    assert result.original_text == base_text
    assert result.candidate_text == optimized_text.replace(
        SAFETY_BLOCK, append_addition(SAFETY_BLOCK, SAFETY_ADDITION)
    )


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        ("reject", "reviewer_reject"),
        ("pending", "pending"),
        ("", "pending"),
        ("approve-ish", "invalid_decision"),
    ],
)
def test_apply_approved_edits_ignores_non_approve(
    tmp_path: Path, decision: str, reason: str
) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["decision"] = decision

    result = apply_approved_edits(document, queue, run_id=RUN_ID)

    assert result.applied == ()
    assert [entry.reason for entry in result.not_applied] == [reason]
    assert result.candidate_text == _auto_only_text()


def test_apply_approved_edits_rejects_other_source_id(tmp_path: Path) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["source_id"] = "other_source"
    queue["items"][0]["decision"] = "approve"

    with pytest.raises(ReviewError, match="does not match the target document source_id"):
        apply_approved_edits(document, queue, run_id=RUN_ID)


def test_apply_approved_edits_rejects_anchor_and_block_mismatch(tmp_path: Path) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["anchor_id"] = "b9999"
    with pytest.raises(ReviewError, match="is not in the diagnostics blocks"):
        apply_approved_edits(document, queue, run_id=RUN_ID)

    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["decision"] = "approve"
    queue["items"][0]["block_sha256"] = "0" * 64
    with pytest.raises(ReviewError, match="block_sha256"):
        apply_approved_edits(document, queue, run_id=RUN_ID)


def test_apply_approved_edits_rejects_base_and_optimized_text_mismatch(tmp_path: Path) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    with pytest.raises(ReviewError, match="do not match the target document"):
        apply_approved_edits(document, queue, run_id=RUN_ID, base_text=_document_text() + "x")

    with pytest.raises(ReviewError, match="do not match the optimized document"):
        apply_approved_edits(
            document,
            queue,
            run_id=RUN_ID,
            base_text=_document_text(),
            optimized_text=_auto_only_text() + "x",
        )


def test_apply_approved_edits_skips_guardrail_violation_and_records(tmp_path: Path) -> None:
    _write_run(tmp_path)
    document = load_diagnostics_document(_write_run(tmp_path))
    queue = build_review_queue([document], run_id=RUN_ID)
    queue["items"][0]["decision"] = "approve"
    queue["items"][0]["addition"] = "Safety notes: use 7 ml per day."

    result = apply_approved_edits(document, queue, run_id=RUN_ID)

    assert result.applied == ()
    assert [entry.reason for entry in result.not_applied] == ["number_added"]
    record = build_review_record(
        result,
        review_file="experiments/run/qi_geo_review.yaml",
        review_file_sha256="a" * 64,
    )
    assert record["applied"] is True
    assert record["review_file"] == "experiments/run/qi_geo_review.yaml"
    assert record["review_file_sha256"] == "a" * 64
    assert record["counts"]["approved_applied"] == 0
    assert record["counts"]["guardrail_blocked"] == 1
    assert record["decision_counts"] == {
        "approve": 1,
        "approve_applied": 0,
        "approve_guardrail_blocked": 1,
        "reject": 0,
        "pending": 0,
        "invalid_decision": 0,
    }
    assert record["not_applied_reason_counts"] == {"number_added": 1}


def test_apply_requires_force_outside_experiments(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    _edit_queue(tmp_path, r001="approve")
    outside = tmp_path / "outside" / "candidate.txt"
    assert main(_apply_args(tmp_path, "--output", str(outside))) == 1
    assert not outside.exists()
    assert main(_apply_args(tmp_path, "--output", str(outside), "--force")) == 0
    assert outside.exists()
    assert SAFETY_ADDITION in outside.read_text(encoding="utf-8")


def test_apply_dry_run_writes_no_candidate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    _edit_queue(tmp_path, r001="approve")
    assert main(_apply_args(tmp_path, "--dry-run")) == 0
    assert not _candidate_path(tmp_path).exists()
    assert "dry_run=true" in capsys.readouterr().out


def test_apply_cli_reports_error_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    queue = _edit_queue(tmp_path, r001="approve")
    queue["items"][0]["anchor_id"] = "b9999"
    _queue_path(tmp_path).write_text(
        yaml.safe_dump(queue, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    assert main(_apply_args(tmp_path)) == 1
    assert not _candidate_path(tmp_path).exists()
    assert "qi_geo review error:" in capsys.readouterr().err


# --- multi-source and diagnostics loading ----------------------------------


def test_multiple_sources_need_source_id(tmp_path: Path) -> None:
    first = _write_run(tmp_path)
    second = tmp_path / "experiments" / RUN_ID / "qi_geo" / "other_source.json"
    data = _diagnostics(source_id="other_source")
    second.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    documents = load_diagnostics_documents([first, second])
    queue = build_review_queue(documents, run_id=RUN_ID)
    assert [item["id"] for item in queue["items"]] == ["r001", "r002"]

    queue["items"][0]["decision"] = "approve"
    result = apply_review(documents, queue, run_id=RUN_ID)
    assert result.source_id == SOURCE_ID

    queue["items"][1]["decision"] = "approve"
    with pytest.raises(ReviewError, match="span several source_ids"):
        apply_review(documents, queue, run_id=RUN_ID)
    with pytest.raises(ReviewError, match="another source"):
        apply_review(documents, queue, run_id=RUN_ID, source_id="other_source")

    queue["items"][0]["decision"] = "pending"
    selected = apply_review(documents, queue, run_id=RUN_ID, source_id="other_source")
    assert selected.source_id == "other_source"

    queue["items"][1]["decision"] = "pending"
    with pytest.raises(ReviewError, match="pass --source-id"):
        apply_review(documents, queue, run_id=RUN_ID)


def test_load_diagnostics_rejects_malformed_files(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(ReviewError, match="invalid JSON"):
        load_diagnostics_document(broken)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"source_id": "s"}), encoding="utf-8")
    with pytest.raises(ReviewError, match="no extraction section"):
        load_diagnostics_document(empty)
    no_blocks = tmp_path / "no_blocks.json"
    no_blocks.write_text(
        json.dumps({"source_id": "s", "extraction": {"blocks": []}}), encoding="utf-8"
    )
    with pytest.raises(ReviewError, match="no extraction.blocks"):
        load_diagnostics_document(no_blocks)


def test_check_output_path_requires_force_outside_experiments(tmp_path: Path) -> None:
    experiments = tmp_path / "experiments"
    inside = experiments / "run" / "out.yaml"
    outside = tmp_path / "out.yaml"
    assert check_output_path(inside, experiments) is None
    with pytest.raises(ReviewError, match="refusing to write"):
        check_output_path(outside, experiments)
    warning = check_output_path(outside, experiments, force=True)
    assert warning is not None and "warning:" in warning


def test_review_outputs_never_reach_tracked_files(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path)) == 0
    _edit_queue(tmp_path, r001="approve")
    assert main(_apply_args(tmp_path)) == 0
    assert MARKER in _candidate_path(tmp_path).read_text(encoding="utf-8")
    assert MARKER in _queue_path(tmp_path).read_text(encoding="utf-8")

    skipped_dirs = {".git", ".venv", "experiments", "__pycache__", ".pytest_cache", ".ruff_cache"}
    marker = MARKER.encode("utf-8")
    leaked: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or any(part in skipped_dirs for part in path.parts):
            continue
        try:
            if marker in path.read_bytes():
                leaked.append(str(path.relative_to(REPO_ROOT)))
        except OSError:
            continue
    assert leaked == []


def test_write_review_queue_and_candidate_use_newline_ending(tmp_path: Path) -> None:
    queue = build_review_queue((), run_id=RUN_ID)
    path = write_review_queue(queue, tmp_path / "experiments" / "queue.yaml")
    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
