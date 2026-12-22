"""User feedback format for the page evaluation report (issue #40).

The rebuilt validation design (protocol §13.5) adds a user trial: people use
``benchmarks/live/page_report.py`` on a page and fill in a YAML feedback sheet
copied from ``configs/user-feedback-template.yaml`` following
``docs/user-feedback.md``. This module defines the format (schema version 1):
it validates a filled sheet and aggregates several sheets into a Markdown
summary. It calls no LLM and needs no API key or network access.

``validate <path>...``
    Check each feedback sheet against the format and print ``OK: <path>``.

``summarize <path>... [--output <path>]``
    Aggregate the sheets into a Markdown summary: overall usefulness, per-layer
    judgments (§2 intents, §4 gaps, §5 proposals), approve/reject reasons, the
    ``missed_intents`` / ``actual_queries`` free lists, and free comments.

The schema is deliberately strict (unknown keys are rejected) so a typo in a
field name cannot silently drop a judgment. The records contain no personal
data and no page body: the sheet asks for an anonymous tester id, the run id
and short quotes only. The summary is descriptive (small-n qualitative input),
not a pre-registered statistical test.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date as date_type
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1

TARGET_KINDS = frozenset({"own_page", "public_page", "sample", "other"})
FLAGS = frozenset({"optimize", "live", "force_search", "heading_baseline"})
TRI_STATES = frozenset({"yes", "no", "partial", "unsure"})
WOULD_USE_AGAIN = frozenset({"yes", "no", "unsure"})
LAYERS = frozenset({"intents", "gaps", "proposals", "none", "unsure"})
DECISIONS = frozenset({"approve", "reject", "unsure"})
REASONS = frozenset(
    {
        "grounded",
        "rewording",
        "not_in_article",
        "fabricated_number_or_citation",
        "protected_section",
        "off_topic",
        "other",
    }
)

TOP_LEVEL_KEYS = frozenset(
    {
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
)
USAGE_KEYS = frozenset({"target_kind", "flags", "page_public"})
OVERALL_KEYS = frozenset({"usefulness", "would_use_again", "most_useful_layer", "comment"})
INTENT_KEYS = frozenset(
    {"item", "text", "is_intent", "would_search", "already_in_headings", "note"}
)
GAP_KEYS = frozenset({"item", "text", "grounded", "already_present", "is_missing", "note"})
PROPOSAL_KEYS = frozenset({"item", "text", "decision", "reason", "note"})


class FeedbackError(ValueError):
    """Raised when a feedback sheet does not match the format."""


def load_feedback(path: str | Path) -> dict[str, Any]:
    """Read, parse and validate one feedback sheet.

    Args:
        path: Path to a feedback YAML file.

    Returns:
        The validated document as a mapping.

    Raises:
        FeedbackError: If the file is unreadable, invalid YAML, or fails
            :func:`validate_feedback`.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise FeedbackError(f"{path}: could not read: {exc}") from exc
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise FeedbackError(f"{path}: invalid YAML: {exc}") from exc
    validate_feedback(document, source=str(path))
    return document


def validate_feedback(document: Any, *, source: str = "feedback") -> None:
    """Validate a feedback document against schema version 1.

    Args:
        document: Parsed YAML document.
        source: Label used in error messages.

    Raises:
        FeedbackError: On the first structural or value violation.
    """
    if not isinstance(document, Mapping):
        raise FeedbackError(f"{source}: top level must be a mapping")

    keys = {str(key) for key in document}
    missing = TOP_LEVEL_KEYS - keys
    if missing:
        raise FeedbackError(f"{source}: missing key(s): {', '.join(sorted(missing))}")
    unknown = keys - TOP_LEVEL_KEYS
    if unknown:
        raise FeedbackError(f"{source}: unknown key(s): {', '.join(sorted(unknown))}")

    if document["schema_version"] != SCHEMA_VERSION or isinstance(document["schema_version"], bool):
        raise FeedbackError(f"{source}: schema_version must be {SCHEMA_VERSION}")

    for key in ("feedback_id", "tester", "role", "run_id", "tool_commit"):
        _require_text(document[key], where=f"{source}.{key}")

    _require_date(document["date"], where=f"{source}.date")

    _validate_usage(document["usage"], source=source)
    _validate_overall(document["overall"], source=source)
    _validate_intents(document["intents"], source=source)
    _validate_gaps(document["gaps"], source=source)
    _validate_proposals(document["proposals"], source=source)
    _validate_text_list(document["missed_intents"], where=f"{source}.missed_intents")
    _validate_text_list(document["actual_queries"], where=f"{source}.actual_queries")
    if not isinstance(document["other_comments"], str):
        raise FeedbackError(f"{source}.other_comments: must be a string")


def summarize_feedbacks(documents: Sequence[Mapping[str, Any]]) -> str:
    """Aggregate validated feedback documents into a Markdown summary."""
    count = len(documents)
    lines = [
        "# ユーザーフィードバック集計",
        "",
        f"- シート数: {count}",
        "",
    ]
    if count == 0:
        lines.append("シートがありません。")
        return "\n".join(lines)

    target_kinds = Counter(doc["usage"]["target_kind"] for doc in documents)
    flags = Counter(flag for doc in documents for flag in doc["usage"]["flags"])
    lines += [
        "## 全体の印象",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| 対象種別 | {_format_counts(target_kinds, sorted(TARGET_KINDS))} |",
        f"| 付けたフラグ | {_format_counts(flags, sorted(FLAGS))} |",
    ]

    usefulness = [doc["overall"]["usefulness"] for doc in documents]
    lines.append(
        f"| usefulness（1〜5 の平均） | {sum(usefulness) / len(usefulness):.2f} "
        f"（n={len(usefulness)}） |"
    )
    lines.append(
        "| usefulness の分布 | "
        + _format_counts(Counter(str(value) for value in usefulness), ["1", "2", "3", "4", "5"])
        + " |"
    )
    would_use_again = Counter(doc["overall"]["would_use_again"] for doc in documents)
    most_useful_layer = Counter(doc["overall"]["most_useful_layer"] for doc in documents)
    lines.append(f"| また使うか | {_format_counts(would_use_again, sorted(WOULD_USE_AGAIN))} |")
    lines.append(f"| 一番役立った層 | {_format_counts(most_useful_layer, sorted(LAYERS))} |")

    lines += ["", "## 層ごとの評価", "", "### §2 推定検索意図（`intents`）", ""]
    intents = [item for doc in documents for item in doc["intents"]]
    if intents:
        lines += [
            "| 判定項目 | 値 |",
            "|---|---|",
            f"| 評価した意図 | {len(intents)} 件 |",
        ]
        for key in ("is_intent", "would_search", "already_in_headings"):
            counts = Counter(item[key] for item in intents)
            lines.append(f"| `{key}` | {_format_counts(counts, sorted(TRI_STATES))} |")
        lines += [
            "",
            "- `is_intent`: その文書が答えるべき意図か / "
            "`would_search`: 実際に利用者が検索しそうか / "
            "`already_in_headings`: 見出し・FAQ に既にあるか。",
        ]
    else:
        lines.append("回答なし。")

    gaps = [item for doc in documents for item in doc["gaps"]]
    lines += ["", "### §4 推定された不足（`gaps`）", ""]
    if gaps:
        lines += ["| 判定項目 | 値 |", "|---|---|", f"| 評価した不足 | {len(gaps)} 件 |"]
        for key in ("grounded", "already_present", "is_missing"):
            counts = Counter(item[key] for item in gaps)
            lines.append(f"| `{key}` | {_format_counts(counts, sorted(TRI_STATES))} |")
        lines += [
            "",
            "- `grounded`: 文書に根拠があるか / `already_present`: 既に書かれているか / "
            "`is_missing`: 足りない情報か。",
        ]
    else:
        lines.append("回答なし。")

    proposals = [item for doc in documents for item in doc["proposals"]]
    lines += ["", "### §5 追記案（`proposals`）", ""]
    if proposals:
        decisions = Counter(item["decision"] for item in proposals)
        approve = decisions.get("approve", 0)
        reject = decisions.get("reject", 0)
        rated = approve + reject
        rate = f"{approve / rated:.1%}" if rated else "—"
        reasons = Counter(item["reason"] for item in proposals)
        lines += [
            "| 判定項目 | 値 |",
            "|---|---|",
            f"| 評価した追記案 | {len(proposals)} 件 |",
            f"| `decision` | {_format_counts(decisions, sorted(DECISIONS))} |",
            f"| approve 率（approve / (approve + reject)） | {rate}（{approve}/{rated}） |",
            f"| 理由（`reason`） | {_format_counts(reasons, sorted(REASONS))} |",
        ]
    else:
        lines.append("回答なし。")

    missed = _collect_texts(documents, "missed_intents")
    queries = _collect_texts(documents, "actual_queries")
    lines += ["", "## ツールが出さなかった意図・実際に使いそうな検索語", ""]
    if missed:
        lines += ["### 出さなかった意図（`missed_intents`）", ""]
        lines += [f"- {text}" for text in missed]
        lines.append("")
    if queries:
        lines += ["### 実際に使いそうな検索語（`actual_queries`）", ""]
        lines += [f"- {text}" for text in queries]
        lines.append("")

    comments = [
        (doc["feedback_id"], str(doc["overall"]["comment"]).strip())
        for doc in documents
        if str(doc["overall"]["comment"]).strip()
    ] + [
        (doc["feedback_id"], str(doc["other_comments"]).strip())
        for doc in documents
        if str(doc["other_comments"]).strip()
    ]
    lines += ["## 自由記述", ""]
    if comments:
        lines += [f"- `{feedback_id}`: {text}" for feedback_id, text in comments]
    else:
        lines.append("なし。")

    lines += [
        "",
        "## 読み方と限界",
        "",
        "- 少人数の定性的なフィードバックであり、事前登録された統計的検証ではない"
        "（protocol §13.5）。件数が少ないときは割合を断定しない。"
        "探索的な材料として扱い、事後の確認には別のデータを使う。",
        "- 集計はシートに書かれた判定の単純集計で、重み付け・検定はしていない。",
        "- 個人情報と公開したくない URL はシートに書かない運用"
        "（`docs/user-feedback.md` のルール）。",
    ]
    return "\n".join(lines)


def _validate_usage(value: Any, *, source: str) -> None:
    if not isinstance(value, Mapping):
        raise FeedbackError(f"{source}.usage: must be a mapping")
    _exact_keys(value, USAGE_KEYS, where=f"{source}.usage")
    if value["target_kind"] not in TARGET_KINDS:
        raise FeedbackError(
            f"{source}.usage.target_kind: must be one of {', '.join(sorted(TARGET_KINDS))}"
        )
    flags = value["flags"]
    if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
        raise FeedbackError(f"{source}.usage.flags: must be a list of strings")
    unknown = sorted(set(flags) - FLAGS)
    if unknown:
        raise FeedbackError(
            f"{source}.usage.flags: unknown flag(s) {', '.join(unknown)}"
            f" (allowed: {', '.join(sorted(FLAGS))})"
        )
    if not isinstance(value["page_public"], bool):
        raise FeedbackError(f"{source}.usage.page_public: must be true or false")


def _validate_overall(value: Any, *, source: str) -> None:
    if not isinstance(value, Mapping):
        raise FeedbackError(f"{source}.overall: must be a mapping")
    _exact_keys(value, OVERALL_KEYS, where=f"{source}.overall")
    usefulness = value["usefulness"]
    if not isinstance(usefulness, int) or isinstance(usefulness, bool) or not 1 <= usefulness <= 5:
        raise FeedbackError(f"{source}.overall.usefulness: must be an integer from 1 to 5")
    if value["would_use_again"] not in WOULD_USE_AGAIN:
        raise FeedbackError(
            f"{source}.overall.would_use_again: must be one of {', '.join(sorted(WOULD_USE_AGAIN))}"
        )
    if value["most_useful_layer"] not in LAYERS:
        raise FeedbackError(
            f"{source}.overall.most_useful_layer: must be one of {', '.join(sorted(LAYERS))}"
        )
    if not isinstance(value["comment"], str):
        raise FeedbackError(f"{source}.overall.comment: must be a string")


def _validate_intents(value: Any, *, source: str) -> None:
    items = _item_list(value, where=f"{source}.intents")
    seen: set[int] = set()
    for index, item in enumerate(items):
        where = f"{source}.intents[{index}]"
        _exact_keys(item, INTENT_KEYS, where=where)
        _validate_item_number(item["item"], seen, where=where)
        _require_str(item["text"], where=f"{where}.text")
        _require_str(item["note"], where=f"{where}.note")
        for key in ("is_intent", "would_search", "already_in_headings"):
            if item[key] not in TRI_STATES:
                raise FeedbackError(
                    f"{where}.{key}: must be one of {', '.join(sorted(TRI_STATES))}"
                )


def _validate_gaps(value: Any, *, source: str) -> None:
    items = _item_list(value, where=f"{source}.gaps")
    seen: set[int] = set()
    for index, item in enumerate(items):
        where = f"{source}.gaps[{index}]"
        _exact_keys(item, GAP_KEYS, where=where)
        _validate_item_number(item["item"], seen, where=where)
        _require_str(item["text"], where=f"{where}.text")
        _require_str(item["note"], where=f"{where}.note")
        for key in ("grounded", "already_present", "is_missing"):
            if item[key] not in TRI_STATES:
                raise FeedbackError(
                    f"{where}.{key}: must be one of {', '.join(sorted(TRI_STATES))}"
                )


def _validate_proposals(value: Any, *, source: str) -> None:
    items = _item_list(value, where=f"{source}.proposals")
    seen: set[int] = set()
    for index, item in enumerate(items):
        where = f"{source}.proposals[{index}]"
        _exact_keys(item, PROPOSAL_KEYS, where=where)
        _validate_item_number(item["item"], seen, where=where)
        _require_str(item["text"], where=f"{where}.text")
        _require_str(item["note"], where=f"{where}.note")
        if item["decision"] not in DECISIONS:
            raise FeedbackError(f"{where}.decision: must be one of {', '.join(sorted(DECISIONS))}")
        if item["reason"] not in REASONS:
            raise FeedbackError(f"{where}.reason: must be one of {', '.join(sorted(REASONS))}")


def _item_list(value: Any, *, where: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        raise FeedbackError(f"{where}: must be a list")
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise FeedbackError(f"{where}[{index}]: must be a mapping")
    return value


def _validate_item_number(value: Any, seen: set[int], *, where: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise FeedbackError(f"{where}.item: must be a positive integer")
    if value in seen:
        raise FeedbackError(f"{where}.item: duplicate item number {value}")
    seen.add(value)


def _exact_keys(mapping: Mapping[str, Any], expected: frozenset[str], *, where: str) -> None:
    keys = {str(key) for key in mapping}
    missing = expected - keys
    if missing:
        raise FeedbackError(f"{where}: missing key(s): {', '.join(sorted(missing))}")
    unknown = keys - expected
    if unknown:
        raise FeedbackError(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")


def _require_text(value: Any, *, where: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise FeedbackError(f"{where}: must be a non-empty string")


def _require_str(value: Any, *, where: str) -> None:
    if not isinstance(value, str):
        raise FeedbackError(f"{where}: must be a string")


def _require_date(value: Any, *, where: str) -> None:
    if not isinstance(value, str):
        raise FeedbackError(f"{where}: must be a YYYY-MM-DD string")
    try:
        date_type.fromisoformat(value)
    except ValueError as exc:
        raise FeedbackError(f"{where}: must be a YYYY-MM-DD date: {exc}") from exc


def _validate_text_list(value: Any, *, where: str) -> None:
    if not isinstance(value, list):
        raise FeedbackError(f"{where}: must be a list of strings")
    for index, item in enumerate(value):
        _require_text(item, where=f"{where}[{index}]")


def _collect_texts(documents: Sequence[Mapping[str, Any]], key: str) -> list[str]:
    texts: list[str] = []
    seen: set[str] = set()
    for doc in documents:
        for text in doc[key]:
            normalized = str(text).strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                texts.append(normalized)
    return texts


def _format_counts(counter: Counter[Any], keys: Sequence[Any]) -> str:
    parts = [f"{key}: {counter[key]}" for key in keys if counter[key]]
    return ", ".join(parts) if parts else "—"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and summarize QI-GEO user feedback sheets (no LLM, no API key)."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    validate = subcommands.add_parser("validate", help="check feedback sheets against the format")
    validate.add_argument("paths", nargs="+", type=Path, help="feedback YAML file(s)")

    summarize = subcommands.add_parser("summarize", help="aggregate feedback sheets into Markdown")
    summarize.add_argument("paths", nargs="+", type=Path, help="feedback YAML file(s)")
    summarize.add_argument("--output", type=Path, default=None, help="write the summary here")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``validate`` or ``summarize`` subcommand."""
    args = build_parser().parse_args(argv)
    if args.command == "validate":
        try:
            for path in args.paths:
                load_feedback(path)
                print(f"OK: {path}")
        except FeedbackError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    try:
        documents = [load_feedback(path) for path in args.paths]
    except FeedbackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    summary = summarize_feedbacks(documents)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(summary + "\n", encoding="utf-8")
        print(f"summary written: {args.output}")
    else:
        print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
