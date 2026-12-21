"""Blind human H1 evaluation kit: sheet export and kappa aggregation (issue #21).

``docs/live-validation-protocol.md`` §9.5.1 requires two human raters who judge,
independently and without seeing where a query came from (``gsc`` / ``article`` /
``paraphrase``), the H1 hypothesis, or the provisional LLM judgments, whether
each query's intent is covered by the top five QI-GEO gaps / expansion terms.
This script produces the blind sheets, reads the filled sheets back, and
reports coverage and inter-rater agreement (Cohen's kappa). It calls no LLM and
needs no API key or network access.

``export``
    Read the diagnostics of one run (``--run-id`` or ``--diagnostics``), take
the selected top gaps (``benchmarks.live.qi_geo_h1.selected_gap_candidates``,
pre-registered as the top :data:`MAX_CANDIDATE_GAPS` = 5), load the query set
(``--queries``, default ``configs/live-cbx-queries.yaml``) and write two files
under ``experiments/<run_id>/``:

    * ``qi_geo_h1_human_r<reviewer>.csv`` (one sheet per ``--reviewer`` id)
      with the columns ``query_id``, ``query``, ``covered``,
      ``matched_gap_index`` and ``note``. ``covered`` / ``matched_gap_index`` /
      ``note`` are empty for the rater to fill in;
    * ``qi_geo_h1_human_candidates.md`` with the short rubric, the entry rules
      and the candidate list (``gap_index`` 1..N and each gap's concept,
      explanation and rationale). ``matched_gap_index`` in the sheet refers to
      this ``gap_index``.

    The sheets are blind: they never contain the query source, the condition
    name (QI-GEO), LLM judgments, the H1 hypothesis, run metadata or the
    query-set path. Query order is a **deterministic shuffle** of the query set
    with an explicit seed (``--seed``, default :data:`DEFAULT_SHUFFLE_SEED`):
    ``random.Random(seed).shuffle`` over the query indices, after which the
    shuffled rows get sequential ids ``q01``..``qNN``. The shuffle prevents
    order bias and hides the original (grouped-by-source) order; the seed is
    printed on the operator's stdout and recorded in the score output, but is
    deliberately *not* written into any reviewer-facing file, because the query
    set is in the repository and the seed would let a reviewer undo the shuffle
    and recover the source grouping.

``score``
    Read two filled sheets (``--reviewer1-file`` / ``--reviewer2-file``, or the
    defaults of ``--run-id``), join them with the query set to break coverage
    down by ``source``, and report per-rater coverage, both-raters coverage,
    observed agreement, Cohen's kappa with its interpretation band, the list of
disagreements, the by-source breakdown, how the human coverage stands against
    the pre-registered §9.5.1 threshold (reference only -- the LLM judgment of
    §11.3/§11.5 is recorded separately and the threshold is never changed after
    seeing results), and optionally the agreement with the LLM judgments of a
    run's ``results.jsonl`` (``--llm-judgments``). Output: JSON
    (``--json-output``, default ``<run dir>/qi_geo_h1_human_score.json``) and a
    short Markdown summary (``--report``, default
    ``<run dir>/qi_geo_h1_human_report.md``; also printed to stdout). Without
    ``--run-id`` both sheets must be given explicitly, and the default output
    directory is the reviewer 1 sheet's directory (the run id recorded in the
    result is then that directory's name).

Kappa is computed from the 2x2 agreement table without any statistics
library: ``kappa = (p_o - p_e) / (1 - p_e)`` where ``p_o`` is the observed
agreement and ``p_e`` the agreement expected from the two raters' marginals.
When both raters give one constant label (``p_e = 1``) kappa is undefined and
reported as ``null`` rather than as 0 or 1.

Input validation (``score``): short/overlong rows, missing or unknown columns,
blank or non-binary ``covered`` (accepted: 0/1/true/false/yes/no,
case-insensitive), duplicate ``query_id``, a different ``query_id`` set or row
count between the two sheets, a query string that is not in the query set, and
sheets that disagree on the query text of an id all raise
:class:`HumanH1Error` with the file and line number.

Output policy: every file written here contains query strings, gap
descriptions, or judgments, so destinations must stay under the configured
experiments directory (default ``experiments/``, Git-ignored; protocol
§5.1・§5.2). A destination outside it raises :class:`HumanH1Error` unless
``--force`` is passed (explicit warning on stderr). ``--dry-run`` writes
nothing. Reviewer sheets and score files are never committed.
"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from dataclasses import dataclass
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
import csv
import io
import json
import math
import random
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmarks.live._common import format_error, format_rate, resolve_repo_path
from benchmarks.live.qi_geo_h1 import CONDITION_QI_GEO, selected_gap_candidates
from benchmarks.live.qi_geo_review import is_within, resolve_diagnostics
from benchmarks.live.queries import (
    SOURCE_ARTICLE,
    SOURCE_GSC,
    SOURCE_PARAPHRASE,
    QuerySpec,
    load_queries,
)

DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_QUERIES_PATH = "configs/live-cbx-queries.yaml"
SHEET_FILENAME_TEMPLATE = "qi_geo_h1_human_r{reviewer}.csv"
CANDIDATES_FILENAME = "qi_geo_h1_human_candidates.md"
SCORE_JSON_FILENAME = "qi_geo_h1_human_score.json"
REPORT_FILENAME = "qi_geo_h1_human_report.md"

# Pre-registered candidate set (§9.5.1): the top five gaps of the run.
MAX_CANDIDATE_GAPS = 5
# Deterministic shuffle seed for the sheet order (recorded in the export summary).
DEFAULT_SHUFFLE_SEED = 0

SHEET_COLUMNS: tuple[str, ...] = ("query_id", "query", "covered", "matched_gap_index", "note")
REQUIRED_COLUMNS: tuple[str, ...] = ("query_id", "query", "covered")

# §9.5.1 H1 criterion used for the reference check in ``score``.
H1_MIN_COVERAGE = 0.5
H1_CRITERION_NOTE = (
    "§9.5.1 の判定基準は、実クエリのカバレッジ ≥ 50% かつ見出しベースラインより 20pt 以上"
    "高い、ギャップの妥当性 ≥ 70% の 3 つをすべて満たすこと。人手シートで測れるのはカバレッジ"
    "だけなので、ここでは参考値としてカバレッジ基準だけを表示し、ベースラインとの差とギャップの"
    "妥当性は LLM 判定側（protocol §11.3）の記録を使う。判定基準は結果を見た後に変更しない。"
)
MANUAL_JUDGMENT_NOTE = (
    "人手判定は protocol §9.5.1 の事前登録基準に照らした参考値であり、暫定の LLM 判定"
    "（protocol §11.3・§11.5）とは別に記録する。"
)

RUBRIC_TEXT = (
    "あるクエリの意図（ユーザーが知りたいこと・不安）が、下の候補一覧のいずれかに含まれて"
    "いれば covered = 1、そうでなければ covered = 0。"
    "キーワードが一致するだけでは「含まれる」としない。候補がクエリと同じ言い回しを使って"
    "いる必要もない。クエリの意図に答えるには候補に無い情報が必要なら 0。"
)

ENTRY_RULES: tuple[str, ...] = (
    "すべての行の `covered` 列に `1`（候補のいずれかに含まれる）または `0`（含まれない）を"
    "記入する。",
    "`covered` が `1` のとき、該当する候補の `gap_index` を `matched_gap_index` に記入する"
    "（任意）。",
    "判断の理由や迷った点を `note` に記入する（任意）。",
    "`query_id` と `query` は変更しない。行の追加・削除、列の追加・改名もしない。",
    "2 名の評価者は互いの記入や元のクエリ情報を見ずに、独立に判定する。",
    "空欄のままの行は集計できない（すべての行に記入する）。",
)

_TRUE_VALUES = frozenset({"1", "true", "yes"})
_FALSE_VALUES = frozenset({"0", "false", "no"})

# Interpretation bands for Cohen's kappa (the convention quoted in issue #21).
KAPPA_INTERPRETATION_NOTE = (
    "解釈の目安: <0 poor, 0–0.20 slight, 0.21–0.40 fair, 0.41–0.60 moderate, "
    "0.61–0.80 substantial, 0.81–1 almost perfect"
)

SOURCE_ORDER: tuple[str, ...] = (SOURCE_GSC, SOURCE_ARTICLE, SOURCE_PARAPHRASE)

_REVIEWER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_WHITESPACE_RE = re.compile(r"\s+")


class HumanH1Error(ValueError):
    """Raised when the query set, diagnostics, sheets, or output path is unusable."""


@dataclass(frozen=True)
class DiagnosticsFile:
    """One loaded diagnostics JSON of a run."""

    path: Path
    source_id: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class CandidateGap:
    """One candidate gap as shown to the raters (its ``gap_index`` is 1-based)."""

    gap_index: int
    concept: str
    explanation: str
    rationale: str


@dataclass(frozen=True)
class SheetEntry:
    """One row of a blind sheet before the rater fills it in."""

    query_id: str
    query: str


@dataclass(frozen=True)
class JudgedRow:
    """One filled-in sheet row."""

    query_id: str
    query: str
    covered: bool
    matched_gap_index: int | None = None
    note: str = ""


# --- diagnostics and candidates --------------------------------------------


def load_diagnostics_file(path: Path, *, display_path: Path | None = None) -> DiagnosticsFile:
    """Load one diagnostics JSON file and require its ``source_id``."""
    display = display_path if display_path is not None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HumanH1Error(f"cannot read diagnostics {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HumanH1Error(f"{display}: invalid JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise HumanH1Error(f"{display}: diagnostics must be a JSON object")
    source_id = data.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise HumanH1Error(f"{display}: diagnostics has no source_id")
    return DiagnosticsFile(path=display, source_id=source_id, data=data)


def load_diagnostics_files(
    paths: Sequence[Path], *, run_dir: Path | None = None
) -> tuple[DiagnosticsFile, ...]:
    """Load several diagnostics files, keeping their paths relative to *run_dir*."""
    documents: list[DiagnosticsFile] = []
    for path in paths:
        display: Path = path
        if run_dir is not None:
            try:
                display = path.resolve().relative_to(run_dir.resolve())
            except ValueError:
                display = path
        documents.append(load_diagnostics_file(path, display_path=display))
    return tuple(documents)


def select_diagnostics(
    documents: Sequence[DiagnosticsFile], source_id: str | None
) -> DiagnosticsFile:
    """Return the diagnostics of *source_id*, or the only one when unambiguous."""
    if source_id is not None:
        for document in documents:
            if document.source_id == source_id:
                return document
        known = ", ".join(sorted(document.source_id for document in documents))
        raise HumanH1Error(f"source_id {source_id!r} not found in diagnostics (have: {known})")
    if len(documents) == 1:
        return documents[0]
    known = ", ".join(sorted(document.source_id for document in documents))
    raise HumanH1Error(
        f"diagnostics hold {len(documents)} sources ({known}); pass --source-id to choose one"
    )


def candidate_gaps_from_diagnostics(
    diagnostics: Mapping[str, Any], *, display: str = "diagnostics"
) -> tuple[CandidateGap, ...]:
    """Return the selected top gaps (max :data:`MAX_CANDIDATE_GAPS`) with 1-based indices."""
    gaps = selected_gap_candidates(diagnostics)
    if not gaps:
        raise HumanH1Error(
            f"{display}: no selected gaps in diagnostics "
            "(ranking.ranked_gaps with selected=true is empty)"
        )
    ordered = sorted(gaps, key=lambda gap: gap.rank)[:MAX_CANDIDATE_GAPS]
    return tuple(
        CandidateGap(
            gap_index=index,
            concept=gap.concept,
            explanation=gap.explanation,
            rationale=gap.rationale,
        )
        for index, gap in enumerate(ordered, start=1)
    )


# --- blind sheet -----------------------------------------------------------


def validate_reviewer_id(reviewer: str) -> str:
    """Return *reviewer* if it is usable as a file-name component."""
    candidate = reviewer.strip()
    if not _REVIEWER_ID_RE.match(candidate):
        raise HumanH1Error(
            f"reviewer id must be 1-32 characters of ASCII letters, digits, '_' or '-': "
            f"{reviewer!r}"
        )
    return candidate


def shuffled_entries(specs: Sequence[QuerySpec], *, seed: int) -> tuple[SheetEntry, ...]:
    """Shuffle the query set deterministically and label rows ``q01``..``qNN``.

    The query set is grouped by source, so the shuffle hides both the original
    order and that grouping. The same seed always yields the same sheet.
    """
    order = list(range(len(specs)))
    random.Random(seed).shuffle(order)
    return tuple(
        SheetEntry(query_id=f"q{index:02d}", query=specs[position].query)
        for index, position in enumerate(order, start=1)
    )


def render_sheet_csv(entries: Sequence[SheetEntry]) -> str:
    """Render a blind sheet CSV: only id and query text, answer columns empty."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(SHEET_COLUMNS)
    for entry in entries:
        writer.writerow([entry.query_id, entry.query, "", "", ""])
    return buffer.getvalue()


def _md_cell(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip().replace("|", "\\|")


def render_candidates_markdown(gaps: Sequence[CandidateGap]) -> str:
    """Render the rubric, entry rules and candidate list shared by both sheets."""
    lines = [
        "# 判定対象の候補一覧",
        "",
        "検索クエリの意図が、下の候補のいずれかに含まれるかを判定するための資料です。",
        "判定は 1 名ずつ独立に行ってください（他の評価者・元の情報と相談しない）。",
        "",
        "## 判定ルーブリック",
        "",
        RUBRIC_TEXT,
        "",
        "## 記入方法",
        "",
    ]
    lines.extend(f"- {rule}" for rule in ENTRY_RULES)
    lines.extend(
        [
            "",
            f"## 候補一覧（{len(gaps)} 件）",
            "",
            "| gap_index | 概念 | 説明 | 根拠 |",
            "|---|---|---|---|",
        ]
    )
    for gap in gaps:
        lines.append(
            f"| {gap.gap_index} | {_md_cell(gap.concept)} | {_md_cell(gap.explanation)} "
            f"| {_md_cell(gap.rationale)} |"
        )
    return "\n".join(lines) + "\n"


# --- output handling -------------------------------------------------------


def check_output_path(path: Path, experiments_dir: Path, *, force: bool = False) -> str | None:
    """Allow writes under *experiments_dir*; otherwise require *force*."""
    if is_within(path, experiments_dir):
        return None
    if not force:
        raise HumanH1Error(
            f"refusing to write {path} outside {experiments_dir}: the output contains query "
            "strings, gap descriptions, or judgments, which must stay under experiments/ "
            "(protocol §5.1・§5.2). Pass --force to override."
        )
    return (
        f"warning: writing {path} outside {experiments_dir} (--force); "
        "do not commit query strings, gap descriptions, or judgments (protocol §5.2)"
    )


def write_text_file(path: Path, text: str) -> Path:
    """Write *text* to *path* (UTF-8, LF) and return the resolved path."""
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(text, encoding="utf-8", newline="\n")
    return resolved


# --- reading filled sheets -------------------------------------------------


def parse_covered(value: str, *, where: str) -> bool:
    """Parse a binary verdict (0/1/true/false/yes/no, case-insensitive)."""
    normalized = value.strip().casefold()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise HumanH1Error(
        f"{where}: covered must be one of 0/1/true/false/yes/no, got {value.strip()!r}"
    )


def parse_sheet_rows(path: Path, *, label: str) -> tuple[JudgedRow, ...]:
    """Read and validate one filled sheet CSV.

    Every structural problem (missing file, short or overlong row, missing or
    unknown column, empty ``query_id`` / ``query`` / ``covered``, invalid
    ``covered`` or ``matched_gap_index``, duplicate ``query_id``, no data rows)
    is reported as :class:`HumanH1Error` with the file and CSV line number.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise HumanH1Error(f"cannot read {label} sheet {path}: {exc}") from exc
    reader = csv.reader(io.StringIO(text))
    try:
        header = [column.strip() for column in next(reader)]
    except StopIteration:
        raise HumanH1Error(f"{label} sheet {path}: empty file (no header row)") from None
    missing = [column for column in REQUIRED_COLUMNS if column not in header]
    if missing:
        raise HumanH1Error(
            f"{label} sheet {path}: missing required column(s): {', '.join(missing)}"
        )
    unknown = [column for column in header if column not in SHEET_COLUMNS]
    if unknown:
        raise HumanH1Error(f"{label} sheet {path}: unknown column(s): {', '.join(unknown)}")
    if len(set(header)) != len(header):
        raise HumanH1Error(f"{label} sheet {path}: duplicate column name in header")

    rows: list[JudgedRow] = []
    seen: dict[str, int] = {}
    for line_number, raw in enumerate(reader, start=2):
        if not raw or (len(raw) == 1 and not raw[0].strip()):
            continue
        where = f"{label} sheet {path} line {line_number}"
        if len(raw) != len(header):
            raise HumanH1Error(
                f"{where}: expected {len(header)} field(s) for the header, got {len(raw)}"
            )
        record = dict(zip(header, raw, strict=True))
        query_id = record["query_id"].strip()
        if not query_id:
            raise HumanH1Error(f"{where}: empty query_id")
        if query_id in seen:
            raise HumanH1Error(
                f"{where}: duplicate query_id {query_id!r} (first seen on line {seen[query_id]})"
            )
        seen[query_id] = line_number
        query = _WHITESPACE_RE.sub(" ", record["query"]).strip()
        if not query:
            raise HumanH1Error(f"{where} ({query_id}): empty query")
        if not record["covered"].strip():
            raise HumanH1Error(f"{where} ({query_id}): empty covered (fill in 0 or 1)")
        covered = parse_covered(record["covered"], where=f"{where} ({query_id})")
        matched_raw = record.get("matched_gap_index", "").strip()
        matched: int | None = None
        if matched_raw:
            try:
                matched = int(matched_raw)
            except ValueError:
                raise HumanH1Error(
                    f"{where} ({query_id}): matched_gap_index must be an integer, "
                    f"got {matched_raw!r}"
                ) from None
            if matched < 1:
                raise HumanH1Error(
                    f"{where} ({query_id}): matched_gap_index must be >= 1, got {matched}"
                )
        rows.append(
            JudgedRow(
                query_id=query_id,
                query=query,
                covered=covered,
                matched_gap_index=matched,
                note=record.get("note", "").strip(),
            )
        )
    if not rows:
        raise HumanH1Error(f"{label} sheet {path}: no data rows")
    return tuple(rows)


def _query_key(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip().casefold()


def validate_sheet_pair(rows1: Sequence[JudgedRow], rows2: Sequence[JudgedRow]) -> None:
    """Require the two sheets to hold the same ids with the same query texts."""
    ids1 = {row.query_id: row for row in rows1}
    ids2 = {row.query_id: row for row in rows2}
    only1 = sorted(set(ids1) - set(ids2))
    only2 = sorted(set(ids2) - set(ids1))
    if only1 or only2:
        raise HumanH1Error(
            "reviewer sheets disagree on query_id set: "
            f"only in reviewer1={only1 or '(none)'}, only in reviewer2={only2 or '(none)'} "
            f"(reviewer1 rows={len(rows1)}, reviewer2 rows={len(rows2)})"
        )
    for query_id in sorted(ids1):
        if _query_key(ids1[query_id].query) != _query_key(ids2[query_id].query):
            raise HumanH1Error(
                f"reviewer sheets disagree on the query text of {query_id!r}: "
                f"reviewer1={ids1[query_id].query!r}, reviewer2={ids2[query_id].query!r}"
            )


# --- LLM judgments (optional comparison) -----------------------------------


def load_llm_judgments(path: Path, *, condition: str = CONDITION_QI_GEO) -> dict[str, bool | None]:
    """Read the coverage judgments of one H1 run (``results.jsonl``).

    Returns a mapping from normalized query text to the LLM verdict for
    *condition*; judge failures are kept as ``None`` so they count as not judged.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HumanH1Error(f"cannot read LLM judgments {path}: {exc}") from exc
    judgments: dict[str, bool | None] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise HumanH1Error(f"{path} line {line_number}: invalid JSON: {exc}") from exc
        if not isinstance(record, Mapping):
            raise HumanH1Error(f"{path} line {line_number}: record must be a JSON object")
        if record.get("type") != "coverage" or record.get("condition") != condition:
            continue
        query = record.get("query")
        if not isinstance(query, str) or not query.strip():
            raise HumanH1Error(f"{path} line {line_number}: coverage record has no query")
        verdict = record.get("covered")
        if verdict is not None and not isinstance(verdict, bool):
            raise HumanH1Error(
                f"{path} line {line_number}: covered must be a boolean or null, got {verdict!r}"
            )
        judgments[_query_key(query)] = verdict
    if not judgments:
        raise HumanH1Error(f"{path}: no coverage records for condition {condition!r}")
    return judgments


def compare_with_llm(
    pairs: Sequence[tuple[str, JudgedRow, JudgedRow]],
    judgments: Mapping[str, bool | None],
    *,
    condition: str,
) -> dict[str, Any]:
    """Compare the human verdicts with the LLM verdicts of the same queries."""
    compared: list[dict[str, Any]] = []
    for query_id, row1, row2 in pairs:
        verdict = judgments.get(_query_key(row1.query))
        if verdict is None:
            continue
        compared.append(
            {
                "query_id": query_id,
                "query": row1.query,
                "reviewer1": int(row1.covered),
                "reviewer2": int(row2.covered),
                "llm": int(verdict),
            }
        )
    total = len(compared)

    def _agreement(reviewer: str) -> dict[str, Any]:
        agree = sum(1 for entry in compared if entry[reviewer] == entry["llm"])
        return {"agree": agree, "total": total, "rate": _rate(agree, total)}

    unanimous = sum(
        1
        for entry in compared
        if entry["reviewer1"] == entry["llm"] and entry["reviewer2"] == entry["llm"]
    )
    disagreements = [
        entry
        for entry in compared
        if entry["reviewer1"] != entry["llm"] or entry["reviewer2"] != entry["llm"]
    ]
    llm_covered = sum(1 for entry in compared if entry["llm"])
    return {
        "condition": condition,
        "compared": total,
        "llm_covered": llm_covered,
        "llm_coverage": _rate(llm_covered, total),
        "reviewer1_agreement": _agreement("reviewer1"),
        "reviewer2_agreement": _agreement("reviewer2"),
        "unanimous_agreement": {
            "agree": unanimous,
            "total": total,
            "rate": _rate(unanimous, total),
        },
        "disagreements": disagreements,
    }


# --- scoring ---------------------------------------------------------------


def _rate(count: int, total: int) -> float | None:
    if total == 0:
        return None
    return round(count / total, 6)


def cohen_kappa(n11: int, n10: int, n01: int, n00: int) -> float | None:
    """Return Cohen's kappa for two binary raters, or ``None`` when undefined.

    ``nXY`` counts items where rater 1 gave X and rater 2 gave Y. Kappa is
    ``(p_o - p_e) / (1 - p_e)`` with ``p_o`` the observed agreement and ``p_e``
    the agreement expected from the raters' marginals. When both raters gave one
    constant label (``p_e = 1``) the statistic is undefined and ``None`` is
    returned instead of a misleading 0 or 1.
    """
    total = n11 + n10 + n01 + n00
    if total <= 0:
        return None
    if min(n11, n10, n01, n00) < 0:
        raise HumanH1Error("kappa counts must be non-negative")
    observed = (n11 + n00) / total
    rater1_positive = (n11 + n10) / total
    rater2_positive = (n11 + n01) / total
    expected = rater1_positive * rater2_positive + (1 - rater1_positive) * (1 - rater2_positive)
    if expected >= 1.0:
        return None
    return round((observed - expected) / (1 - expected), 6)


def kappa_interpretation(kappa: float | None) -> str:
    """Return the conventional interpretation band label of *kappa*."""
    if kappa is None:
        return "undefined"
    if kappa < 0:
        return "poor"
    if kappa <= 0.20:
        return "slight"
    if kappa <= 0.40:
        return "fair"
    if kappa <= 0.60:
        return "moderate"
    if kappa <= 0.80:
        return "substantial"
    return "almost perfect"


def _source_sort_key(source: str) -> tuple[int, str]:
    if source in SOURCE_ORDER:
        return (SOURCE_ORDER.index(source), "")
    return (len(SOURCE_ORDER), source)


def score_sheets(
    rows1: Sequence[JudgedRow],
    rows2: Sequence[JudgedRow],
    *,
    specs: Sequence[QuerySpec],
    run_id: str | None = None,
    reviewer_files: Mapping[str, str] | None = None,
    queries_path: str | None = None,
    llm_judgments: Mapping[str, bool | None] | None = None,
    llm_source: str | None = None,
) -> dict[str, Any]:
    """Aggregate two filled sheets into the score structure (see the module docstring)."""
    validate_sheet_pair(rows1, rows2)
    by_query = {_query_key(spec.query): spec for spec in specs}
    for label, rows in (("reviewer1", rows1), ("reviewer2", rows2)):
        unknown = sorted({row.query for row in rows if _query_key(row.query) not in by_query})
        if unknown:
            raise HumanH1Error(f"{label} sheet has query string(s) not in the query set: {unknown}")

    index1 = {row.query_id: row for row in rows1}
    index2 = {row.query_id: row for row in rows2}
    query_ids = sorted(index1)
    pairs = [(query_id, index1[query_id], index2[query_id]) for query_id in query_ids]
    total = len(pairs)

    n11 = sum(1 for _, row1, row2 in pairs if row1.covered and row2.covered)
    n10 = sum(1 for _, row1, row2 in pairs if row1.covered and not row2.covered)
    n01 = sum(1 for _, row1, row2 in pairs if not row1.covered and row2.covered)
    n00 = sum(1 for _, row1, row2 in pairs if not row1.covered and not row2.covered)
    agree = n11 + n00
    rater1_covered = n11 + n10
    rater2_covered = n11 + n01
    kappa = cohen_kappa(n11, n10, n01, n00)
    both_covered_rate = _rate(n11, total)

    source_buckets: dict[str, list[tuple[JudgedRow, JudgedRow]]] = {}
    for _, row1, row2 in pairs:
        source = by_query[_query_key(row1.query)].source
        source_buckets.setdefault(source, []).append((row1, row2))

    sources: dict[str, Any] = {}
    for source in sorted(source_buckets, key=_source_sort_key):
        bucket = source_buckets[source]
        count = len(bucket)
        both = sum(1 for row1, row2 in bucket if row1.covered and row2.covered)
        source_agree = sum(1 for row1, row2 in bucket if row1.covered == row2.covered)
        sources[source] = {
            "queries": count,
            "reviewer1_covered": sum(1 for row1, _ in bucket if row1.covered),
            "reviewer2_covered": sum(1 for _, row2 in bucket if row2.covered),
            "both_covered": both,
            "both_covered_rate": _rate(both, count),
            "observed_agreement": _rate(source_agree, count),
            "disagreements": count - source_agree,
        }

    disagreements = [
        {
            "query_id": query_id,
            "query": row1.query,
            "reviewer1": int(row1.covered),
            "reviewer2": int(row2.covered),
            "source": by_query[_query_key(row1.query)].source,
        }
        for query_id, row1, row2 in pairs
        if row1.covered != row2.covered
    ]

    required = math.ceil(H1_MIN_COVERAGE * total - 1e-9)
    files = dict(reviewer_files or {})
    result: dict[str, Any] = {
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "run_id": run_id,
        "queries_path": queries_path,
        "reviewers": {
            "1": {
                "file": files.get("1"),
                "covered": rater1_covered,
                "valid": total,
                "queries": total,
                "coverage": _rate(rater1_covered, total),
            },
            "2": {
                "file": files.get("2"),
                "covered": rater2_covered,
                "valid": total,
                "queries": total,
                "coverage": _rate(rater2_covered, total),
            },
        },
        "agreement": {
            "queries": total,
            "both_covered": n11,
            "both_covered_rate": both_covered_rate,
            "both_not_covered": n00,
            "disagreements": n10 + n01,
            "observed_agreement": {
                "agree": agree,
                "total": total,
                "rate": _rate(agree, total),
            },
            "contingency": {"n11": n11, "n10": n10, "n01": n01, "n00": n00},
            "cohen_kappa": kappa,
            "cohen_kappa_interpretation": kappa_interpretation(kappa),
            "cohen_kappa_note": None
            if kappa is not None
            else "undefined: both raters gave one constant label (p_e = 1)",
        },
        "h1_reference": {
            "criterion": "coverage >= 50% (protocol §9.5.1)",
            "min_coverage": H1_MIN_COVERAGE,
            "required_covered": required,
            "human_coverage": both_covered_rate,
            "human_covered": n11,
            "coverage_met": both_covered_rate is not None and both_covered_rate >= H1_MIN_COVERAGE,
            "note": H1_CRITERION_NOTE,
        },
        "sources": sources,
        "disagreements": disagreements,
        "llm_comparison": None,
        "notes": [MANUAL_JUDGMENT_NOTE, KAPPA_INTERPRETATION_NOTE],
    }
    if llm_judgments is not None:
        comparison = compare_with_llm(pairs, llm_judgments, condition=CONDITION_QI_GEO)
        comparison["file"] = llm_source
        result["llm_comparison"] = comparison
    return result


# --- summary ---------------------------------------------------------------


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{100.0 * value:.1f}%"


def format_score_report(result: Mapping[str, Any]) -> str:
    """Render the short Markdown summary of a human judgment scoring result."""
    reviewers = result["reviewers"]
    agreement = result["agreement"]
    h1_reference = result["h1_reference"]
    total = agreement["queries"]
    lines = [
        f"# H1 人手判定の集計（run_id={result['run_id'] or 'n/a'}）",
        "",
        f"- 対象クエリ: {total} 本（{result['queries_path']}）",
        f"- 評価者: reviewer1 = {reviewers['1']['file']} / reviewer2 = {reviewers['2']['file']}",
        f"- {result['notes'][0]}",
        "",
        "## カバレッジ（評価者別）",
        "",
        "| 評価者 | covered | valid | カバレッジ |",
        "|---|---|---|---|",
    ]
    for reviewer in ("1", "2"):
        entry = reviewers[reviewer]
        lines.append(
            f"| reviewer{reviewer} | {entry['covered']}/{entry['queries']} "
            f"| {entry['valid']}/{entry['queries']} | {_pct(entry['coverage'])} |"
        )
    observed = agreement["observed_agreement"]
    kappa = agreement["cohen_kappa"]
    kappa_text = "n/a（両者が同じ値だけを付けたため p_e = 1）" if kappa is None else f"{kappa:.4f}"
    lines.extend(
        [
            "",
            "## 評価者間一致",
            "",
            f"- 両者が covered: {format_rate(agreement['both_covered'], total)}",
            f"- 両者が not covered: {format_rate(agreement['both_not_covered'], total)}",
            f"- 不一致: {format_rate(agreement['disagreements'], total)}",
            f"- 一致率（observed agreement）: {format_rate(observed['agree'], observed['total'])}",
            f"- Cohen's κ: {kappa_text}（{agreement['cohen_kappa_interpretation']}）",
            f"  - {result['notes'][1]}",
            "  - κ = (p_o - p_e) / (1 - p_e)。p_o = 観測一致率、p_e = 両者の周辺分布から"
            "計算した偶然一致率。",
            f"  - 表: n11={agreement['contingency']['n11']} n10={agreement['contingency']['n10']} "
            f"n01={agreement['contingency']['n01']} n00={agreement['contingency']['n00']}",
            "",
            "## H1 判定基準への当てはめ（参考値）",
            "",
            f"- 基準（protocol §9.5.1）: カバレッジ ≥ {_pct(h1_reference['min_coverage'])}"
            f"（{total} 本なら {h1_reference['required_covered']}/{total} 以上）",
            f"- 人手カバレッジ（両者一致で covered）: "
            f"{format_rate(h1_reference['human_covered'], total)} → "
            f"{'基準を満たす' if h1_reference['coverage_met'] else '基準を満たさない'}",
            f"- 参考: reviewer1 {format_rate(reviewers['1']['covered'], total)} / "
            f"reviewer2 {format_rate(reviewers['2']['covered'], total)}",
            f"- {h1_reference['note']}",
            "",
            "## source 別内訳",
            "",
            "| source | クエリ数 | reviewer1 covered | reviewer2 covered | 両者 covered | 不一致 |",
            "|---|---|---|---|---|---|",
        ]
    )
    for source, entry in result["sources"].items():
        count = entry["queries"]
        lines.append(
            f"| {source} | {count} | {format_rate(entry['reviewer1_covered'], count)} "
            f"| {format_rate(entry['reviewer2_covered'], count)} "
            f"| {format_rate(entry['both_covered'], count)} | {entry['disagreements']} |"
        )
    lines.extend(["", "## 不一致項目", ""])
    if result["disagreements"]:
        lines.extend(
            [
                "| query_id | query | reviewer1 | reviewer2 | source |",
                "|---|---|---|---|---|",
            ]
        )
        for entry in result["disagreements"]:
            lines.append(
                f"| {entry['query_id']} | {_md_cell(entry['query'])} | {entry['reviewer1']} "
                f"| {entry['reviewer2']} | {entry['source']} |"
            )
    else:
        lines.append("（なし）")
    lines.extend(["", "## LLM 判定との比較", ""])
    comparison = result.get("llm_comparison")
    if comparison is None:
        lines.append("（--llm-judgments 未指定のため省略）")
    else:
        r1_agreement = comparison["reviewer1_agreement"]
        r2_agreement = comparison["reviewer2_agreement"]
        unanimous_agreement = comparison["unanimous_agreement"]
        unanimous_rate = format_rate(unanimous_agreement["agree"], unanimous_agreement["total"])
        lines.extend(
            [
                f"- 判定ファイル: {comparison['file']}（条件: {comparison['condition']}）",
                f"- 比較できたクエリ: {comparison['compared']} 本、LLM の covered: "
                f"{format_rate(comparison['llm_covered'], comparison['compared'])}",
                "- 一致件数: "
                + " / ".join(
                    [
                        f"reviewer1 {format_rate(r1_agreement['agree'], r1_agreement['total'])}",
                        f"reviewer2 {format_rate(r2_agreement['agree'], r2_agreement['total'])}",
                        f"3 者一致 {unanimous_rate}",
                    ]
                ),
            ]
        )
        if comparison["disagreements"]:
            lines.extend(
                [
                    "",
                    "| query_id | query | reviewer1 | reviewer2 | llm |",
                    "|---|---|---|---|---|",
                ]
            )
            for entry in comparison["disagreements"]:
                lines.append(
                    f"| {entry['query_id']} | {_md_cell(entry['query'])} | {entry['reviewer1']} "
                    f"| {entry['reviewer2']} | {entry['llm']} |"
                )
        else:
            lines.append("- 全クエリで 3 者が一致した。")
    return "\n".join(lines) + "\n"


# --- CLI -------------------------------------------------------------------


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--experiments-dir",
        default=DEFAULT_EXPERIMENTS_DIR,
        help=f"experiments directory (default: {DEFAULT_EXPERIMENTS_DIR})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="compute and print the result without writing any file",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow writing outside the experiments directory (warns explicitly)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Export blind human H1 evaluation sheets (protocol §9.5.1) and aggregate two "
            "filled sheets into coverage and Cohen's kappa (issue #21)."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser(
        "export", help="write the blind sheet CSV of one reviewer and the candidate list"
    )
    source = export_parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", default=None, help="run id under the experiments directory")
    source.add_argument(
        "--diagnostics",
        default=None,
        help="diagnostics JSON file, qi_geo directory, or run directory",
    )
    _add_common_arguments(export_parser)
    export_parser.add_argument(
        "--queries",
        default=DEFAULT_QUERIES_PATH,
        help=f"query set YAML (default: {DEFAULT_QUERIES_PATH})",
    )
    export_parser.add_argument(
        "--reviewer",
        required=True,
        help="reviewer id used in the sheet file name (e.g. 1 or 2)",
    )
    export_parser.add_argument(
        "--output",
        default=None,
        help=(
            "sheet CSV (default: <run dir>/"
            f"{SHEET_FILENAME_TEMPLATE.format(reviewer='<reviewer>')})"
        ),
    )
    export_parser.add_argument(
        "--candidates",
        default=None,
        help=(
            f"candidate list Markdown (default: <output dir>/{CANDIDATES_FILENAME}); "
            "stays out of the sheet itself"
        ),
    )
    export_parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SHUFFLE_SEED,
        help=f"seed of the deterministic row shuffle (default: {DEFAULT_SHUFFLE_SEED})",
    )
    export_parser.add_argument(
        "--source-id",
        default=None,
        help="source_id of the target document (required when diagnostics hold several)",
    )

    score_parser = subparsers.add_parser(
        "score", help="aggregate two filled sheets into coverage and Cohen's kappa"
    )
    _add_common_arguments(score_parser)
    score_parser.add_argument("--run-id", default=None, help="run id under the experiments dir")
    score_parser.add_argument(
        "--reviewer1-file",
        default=None,
        help=(
            "filled sheet of reviewer 1 (default with --run-id: <run dir>/"
            f"{SHEET_FILENAME_TEMPLATE.format(reviewer='1')})"
        ),
    )
    score_parser.add_argument(
        "--reviewer2-file",
        default=None,
        help=(
            "filled sheet of reviewer 2 (default with --run-id: <run dir>/"
            f"{SHEET_FILENAME_TEMPLATE.format(reviewer='2')})"
        ),
    )
    score_parser.add_argument(
        "--queries",
        default=DEFAULT_QUERIES_PATH,
        help=f"query set YAML for the source breakdown (default: {DEFAULT_QUERIES_PATH})",
    )
    score_parser.add_argument(
        "--json-output",
        default=None,
        help=f"score JSON (default: <base dir>/{SCORE_JSON_FILENAME})",
    )
    score_parser.add_argument(
        "--report",
        default=None,
        help=f"Markdown summary (default: <base dir>/{REPORT_FILENAME})",
    )
    score_parser.add_argument(
        "--llm-judgments",
        default=None,
        help="optional H1 results.jsonl to compare the human verdicts with the LLM ones",
    )
    return parser


def _resolve_run_id(run_id: str) -> str:
    if Path(run_id).name != run_id or run_id in {".", ".."}:
        raise HumanH1Error(f"--run-id must be a single path component: {run_id!r}")
    return run_id


def _run_export(args: argparse.Namespace) -> int:
    experiments_dir = Path(args.experiments_dir).expanduser().resolve()
    run_dir, diagnostics_paths = resolve_diagnostics(args.run_id, args.diagnostics, experiments_dir)
    documents = load_diagnostics_files(diagnostics_paths, run_dir=run_dir)
    document = select_diagnostics(documents, args.source_id)
    gaps = candidate_gaps_from_diagnostics(document.data, display=str(document.path))
    specs = load_queries(resolve_repo_path(args.queries))
    entries = shuffled_entries(specs, seed=args.seed)
    reviewer = validate_reviewer_id(args.reviewer)
    output = (
        Path(args.output).expanduser()
        if args.output
        else run_dir / SHEET_FILENAME_TEMPLATE.format(reviewer=reviewer)
    )
    candidates_path = (
        Path(args.candidates).expanduser()
        if args.candidates
        else output.parent / CANDIDATES_FILENAME
    )
    for path in (output, candidates_path):
        warning = check_output_path(path, experiments_dir, force=args.force)
        if warning:
            print(warning, file=sys.stderr)
    summary = (
        f"run_id={run_dir.name} reviewer={reviewer} queries={len(entries)} gaps={len(gaps)} "
        f"shuffle_seed={args.seed} output={output} candidates={candidates_path}"
    )
    if args.dry_run:
        print(f"dry_run=true {summary}")
        return 0
    written = write_text_file(output, render_sheet_csv(entries))
    write_text_file(candidates_path, render_candidates_markdown(gaps))
    print(summary)
    print(f"written={written}")
    return 0


def _run_score(args: argparse.Namespace) -> int:
    experiments_dir = Path(args.experiments_dir).expanduser().resolve()
    base_dir: Path | None = None
    if args.run_id is not None:
        base_dir = experiments_dir / _resolve_run_id(args.run_id)
    file1 = Path(args.reviewer1_file).expanduser() if args.reviewer1_file else None
    file2 = Path(args.reviewer2_file).expanduser() if args.reviewer2_file else None
    if file1 is None or file2 is None:
        if base_dir is None:
            raise HumanH1Error(
                "--run-id, or both --reviewer1-file and --reviewer2-file, are required"
            )
        file1 = file1 or base_dir / SHEET_FILENAME_TEMPLATE.format(reviewer="1")
        file2 = file2 or base_dir / SHEET_FILENAME_TEMPLATE.format(reviewer="2")
    out_base = base_dir if base_dir is not None else file1.parent
    json_output = (
        Path(args.json_output).expanduser() if args.json_output else out_base / SCORE_JSON_FILENAME
    )
    report_path = Path(args.report).expanduser() if args.report else out_base / REPORT_FILENAME

    rows1 = parse_sheet_rows(file1, label="reviewer1")
    rows2 = parse_sheet_rows(file2, label="reviewer2")
    specs = load_queries(resolve_repo_path(args.queries))
    llm_path = Path(args.llm_judgments).expanduser() if args.llm_judgments else None
    judgments = load_llm_judgments(llm_path) if llm_path is not None else None
    result = score_sheets(
        rows1,
        rows2,
        specs=specs,
        run_id=args.run_id if args.run_id is not None else out_base.name,
        reviewer_files={"1": str(file1), "2": str(file2)},
        queries_path=str(args.queries),
        llm_judgments=judgments,
        llm_source=str(llm_path) if llm_path is not None else None,
    )
    report = format_score_report(result)
    for path in (json_output, report_path):
        warning = check_output_path(path, experiments_dir, force=args.force)
        if warning:
            print(warning, file=sys.stderr)
    print(report, end="")
    if args.dry_run:
        print(f"dry_run=true json_output={json_output} report={report_path}")
        return 0
    written_json = write_text_file(
        json_output, json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    written_report = write_text_file(report_path, report)
    print(f"json_output={written_json}")
    print(f"report={written_report}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/qi_geo_h1_human.py ...``."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "export":
            return _run_export(args)
        if args.command == "score":
            return _run_score(args)
        raise HumanH1Error(f"unknown command: {args.command}")
    except Exception as exc:  # noqa: BLE001 - CLI boundary reports any failure
        # Malformed query sets (QuerySetError) and diagnostics paths (ReviewError)
        # reach this boundary too and are reported the same way as HumanH1Error.
        print(f"qi_geo h1 human error: {format_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
