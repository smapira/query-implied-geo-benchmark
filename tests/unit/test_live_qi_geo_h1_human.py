"""Tests for the blind human H1 evaluation kit (issue #21).

Every test runs offline with synthetic diagnostics, query sets, and sheets built
in the test: no LLM call, no network access, and no real article or query data.
"""

from __future__ import annotations

import csv
import io
import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest

from benchmarks.live.qi_geo_h1_human import (
    CANDIDATES_FILENAME,
    DEFAULT_SHUFFLE_SEED,
    H1_MIN_COVERAGE,
    MAX_CANDIDATE_GAPS,
    REPORT_FILENAME,
    SCORE_JSON_FILENAME,
    SHEET_COLUMNS,
    SHEET_FILENAME_TEMPLATE,
    HumanH1Error,
    JudgedRow,
    cohen_kappa,
    kappa_interpretation,
    main,
    parse_covered,
    parse_sheet_rows,
    score_sheets,
)
from benchmarks.live.queries import load_queries
from qigeo.optimizers.qi_geo.diagnostics import sanitize_source_id

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_ID = "20261221T000000Z-human01"
SOURCE_ID = "synthetic_target_source_0"
# Unique strings so the tests can check that generated files stay out of the repo.
QUERY_MARKER = "BLINDQ" + "zzq"
GAP_MARKER = "BLINDGAP" + "zzq"

# (query, source, note) in query-set file order: gsc first, then article, then
# paraphrase, so an unshuffled sheet would reveal the source grouping.
QUERIES: tuple[tuple[str, str, str], ...] = (
    (f"cbx 違法 {QUERY_MARKER}", "gsc", "GSC 上位クエリ。違法性の確認"),
    (f"cbx 成分 {QUERY_MARKER}", "gsc", "GSC 上位クエリ。成分の確認"),
    (f"cbx 安全性 {QUERY_MARKER}", "article", "記事の見出しに対応"),
    (f"cbx 合法？ {QUERY_MARKER}", "paraphrase", "主クエリの言い換え"),
)


def _query_set_text() -> str:
    lines = [
        "target_url: https://example.test/guide/substance/cbx",
        "target_site: https://example.test",
        "queries:",
    ]
    for query, source, note in QUERIES:
        lines.extend(
            [
                f'  - query: "{query}"',
                f"    source: {source}",
                f'    note: "{note}"',
            ]
        )
    return "\n".join(lines) + "\n"


def _write_queries(tmp_path: Path, count: int | None = None) -> Path:
    path = tmp_path / "queries.yaml"
    if count is None:
        path.write_text(_query_set_text(), encoding="utf-8")
    else:
        lines = [
            "target_url: https://example.test/guide/substance/cbx",
            "target_site: https://example.test",
            "queries:",
        ]
        for index in range(1, count + 1):
            lines.extend(
                [
                    f'  - query: "cbx 質問{index} {QUERY_MARKER}"',
                    "    source: gsc",
                    f'    note: "note {index}"',
                ]
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _gaps(count: int = 2) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index in range(1, count + 1):
        entries.append(
            {
                "rank": index,
                "score": 4.0 - index * 0.5,
                "selected": True,
                "confidence": 0.8,
                "gap": {
                    "concept": f"Gap concept {index} {GAP_MARKER}",
                    "explanation": f"Explanation {index} of the missing intent.",
                    "rationale": f"Rationale {index} anchored in block b000{index}.",
                    "anchor_id": f"b000{index}",
                },
            }
        )
    entries.append(
        {
            "rank": count + 1,
            "score": 0.1,
            "selected": False,
            "confidence": 0.1,
            "gap": {
                "concept": "Unselected gap",
                "explanation": "Not part of the candidate set.",
                "rationale": "Not selected by stage 07.",
                "anchor_id": "b0099",
            },
        }
    )
    return entries


def _diagnostics(*, gaps: list[dict[str, Any]] | None = None, source_id: str = SOURCE_ID) -> dict:
    return {
        "source_id": source_id,
        "ranking": {
            "ranked_gaps": _gaps() if gaps is None else gaps,
            "max_gaps": MAX_CANDIDATE_GAPS,
            "total_candidates": len(_gaps() if gaps is None else gaps),
        },
    }


def _write_run(
    tmp_path: Path,
    data: dict[str, Any] | None = None,
    *,
    source_id: str = SOURCE_ID,
    run_id: str = RUN_ID,
) -> Path:
    qi_dir = tmp_path / "experiments" / run_id / "qi_geo"
    qi_dir.mkdir(parents=True, exist_ok=True)
    path = qi_dir / f"{sanitize_source_id(source_id)}.json"
    payload = data if data is not None else _diagnostics(source_id=source_id)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _export_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "export",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        "--queries",
        str(_write_queries(tmp_path)),
        *extra,
    ]


def _run_dir(tmp_path: Path) -> Path:
    return tmp_path / "experiments" / RUN_ID


def _sheet_path(tmp_path: Path, reviewer: str) -> Path:
    return _run_dir(tmp_path) / SHEET_FILENAME_TEMPLATE.format(reviewer=reviewer)


def _candidates_path(tmp_path: Path) -> Path:
    return _run_dir(tmp_path) / CANDIDATES_FILENAME


def _read_sheet(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _sheet_text(path: Path, answers: dict[str, str]) -> str:
    """Return an exported sheet with ``covered`` filled by query text."""
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    header = rows[0]
    query_index = header.index("query")
    covered_index = header.index("covered")
    for row in rows[1:]:
        row[covered_index] = answers[row[query_index]]
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _write_pair(
    tmp_path: Path,
    reviewer1: dict[str, str],
    reviewer2: dict[str, str],
    *,
    queries: tuple[tuple[str, str, str], ...] = QUERIES,
) -> tuple[Path, Path]:
    """Write two filled sheets for the queries of *queries* (same ids in both)."""
    run_dir = _run_dir(tmp_path)
    run_dir.mkdir(parents=True, exist_ok=True)
    paths = (
        _sheet_path(tmp_path, "1"),
        _sheet_path(tmp_path, "2"),
    )
    for path, answers in zip(paths, (reviewer1, reviewer2), strict=True):
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(SHEET_COLUMNS)
            for index, (query, _source, _note) in enumerate(queries, start=1):
                writer.writerow([f"q{index:02d}", query, answers[query], "", ""])
    return paths


def _score_args(tmp_path: Path, *extra: str) -> list[str]:
    queries = _write_queries(tmp_path)
    return [
        "score",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        "--queries",
        str(queries),
        *extra,
    ]


def _answers(labels: tuple[int, ...]) -> dict[str, str]:
    return {
        query: str(label) for (query, _source, _note), label in zip(QUERIES, labels, strict=True)
    }


# --- export ----------------------------------------------------------------


def test_export_writes_sheet_and_candidate_list(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0

    sheet = _read_sheet(_sheet_path(tmp_path, "1"))
    assert list(sheet[0]) == list(SHEET_COLUMNS)
    assert [row["query_id"] for row in sheet] == ["q01", "q02", "q03", "q04"]
    assert sorted(row["query"] for row in sheet) == sorted(query for query, _, _ in QUERIES)
    assert all(row["covered"] == "" for row in sheet)
    assert all(row["matched_gap_index"] == "" for row in sheet)
    assert all(row["note"] == "" for row in sheet)

    candidates = _candidates_path(tmp_path).read_text(encoding="utf-8")
    assert "| gap_index |" in candidates
    assert "Gap concept 1" in candidates and "Gap concept 2" in candidates
    assert "Explanation 1 of the missing intent." in candidates
    assert "Rationale 2 anchored in block b0002." in candidates
    assert "Unselected gap" not in candidates
    # The rubric and entry rules live in the candidate document.
    assert "判定ルーブリック" in candidates
    assert "covered" in candidates


def test_export_sheet_is_blind_to_source_condition_llm_and_hypothesis(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0
    sheet_text = _sheet_path(tmp_path, "1").read_text(encoding="utf-8")
    candidates_text = _candidates_path(tmp_path).read_text(encoding="utf-8")

    for leaked in (
        "gsc",
        "article",
        "paraphrase",
        "qi_geo",
        "qi-geo",
        "QI-GEO",
        "qigeo",
        "H1",
        "hypothesis",
        "仮説",
        "条件",
        RUN_ID,
        "source",
        "出所",
        "GSC 上位クエリ",
        "主クエリの言い換え",
        "記事の見出しに対応",
        "queries.yaml",
    ):
        assert leaked not in sheet_text, f"{leaked!r} leaked into the sheet"
        assert leaked not in candidates_text, f"{leaked!r} leaked into the candidate list"
    # Only the id, the query text and the empty answer columns are in the sheet.
    assert sheet_text.splitlines()[0] == "query_id,query,covered,matched_gap_index,note"
    assert len(sheet_text.splitlines()) == 1 + len(QUERIES)


def test_export_shuffles_rows_deterministically(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0
    first = _sheet_path(tmp_path, "1").read_text(encoding="utf-8")

    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0
    assert _sheet_path(tmp_path, "1").read_text(encoding="utf-8") == first

    original = [query for query, _, _ in QUERIES]
    shuffled = [row["query"] for row in _read_sheet(_sheet_path(tmp_path, "1"))]
    assert sorted(shuffled) == sorted(original)
    assert shuffled != original
    assert [row["query_id"] for row in _read_sheet(_sheet_path(tmp_path, "1"))] == [
        "q01",
        "q02",
        "q03",
        "q04",
    ]

    # Another seed reorders the rows; the same seed reproduces them.
    seeded = _run_dir(tmp_path) / "seeded.csv"
    args = [
        "export",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        "--queries",
        str(_write_queries(tmp_path)),
        "--reviewer",
        "9",
        "--seed",
        "7",
        "--output",
        str(seeded),
    ]
    assert main(args) == 0
    seeded_text = seeded.read_text(encoding="utf-8")
    assert [row["query"] for row in _read_sheet(seeded)] != shuffled
    assert main(args) == 0
    assert seeded.read_text(encoding="utf-8") == seeded_text
    assert DEFAULT_SHUFFLE_SEED == 0


def test_export_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "1", "--dry-run")) == 0
    assert not _sheet_path(tmp_path, "1").exists()
    assert not _candidates_path(tmp_path).exists()
    stdout = capsys.readouterr().out
    assert "dry_run=true" in stdout
    assert f"queries={len(QUERIES)}" in stdout
    assert "shuffle_seed=0" in stdout


def test_export_rejects_output_outside_experiments(tmp_path: Path) -> None:
    _write_run(tmp_path)
    outside = tmp_path / "outside" / "sheet.csv"
    assert main(_export_args(tmp_path, "--reviewer", "1", "--output", str(outside))) == 1
    assert not outside.exists()
    assert not (tmp_path / "outside" / CANDIDATES_FILENAME).exists()

    outside_candidates = tmp_path / "outside2" / CANDIDATES_FILENAME
    assert (
        main(_export_args(tmp_path, "--reviewer", "1", "--candidates", str(outside_candidates)))
        == 1
    )
    assert not outside_candidates.exists()

    assert main(_export_args(tmp_path, "--reviewer", "1", "--output", str(outside), "--force")) == 0
    assert outside.exists()
    assert (tmp_path / "outside" / CANDIDATES_FILENAME).exists()


def test_export_requires_source_id_when_diagnostics_hold_several(tmp_path: Path) -> None:
    _write_run(tmp_path)
    _write_run(tmp_path, _diagnostics(source_id="second_source"), source_id="second_source")
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 1
    assert not _sheet_path(tmp_path, "1").exists()
    assert main(_export_args(tmp_path, "--reviewer", "1", "--source-id", "second_source")) == 0
    assert _sheet_path(tmp_path, "1").exists()


def test_export_rejects_diagnostics_without_selected_gaps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = _diagnostics(gaps=[])
    _write_run(tmp_path, data)
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 1
    assert "no selected gaps" in capsys.readouterr().err
    assert not _sheet_path(tmp_path, "1").exists()


def test_export_uses_at_most_five_candidates(tmp_path: Path) -> None:
    _write_run(tmp_path, _diagnostics(gaps=_gaps(count=MAX_CANDIDATE_GAPS + 2)))
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0
    candidates = _candidates_path(tmp_path).read_text(encoding="utf-8")
    assert f"候補一覧（{MAX_CANDIDATE_GAPS} 件）" in candidates
    for index in range(1, MAX_CANDIDATE_GAPS + 1):
        assert f"Gap concept {index} {GAP_MARKER}" in candidates
    assert "Gap concept 6" not in candidates
    assert "Gap concept 7" not in candidates


def test_export_rejects_bad_reviewer_id(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "../escape")) == 1
    assert not (tmp_path / "experiments" / "escape.csv").exists()


# --- kappa -----------------------------------------------------------------


def test_cohen_kappa_known_tables() -> None:
    # Perfect agreement on mixed labels -> kappa 1.
    assert cohen_kappa(3, 0, 0, 2) == 1.0
    # Complete disagreement -> kappa -1.
    assert cohen_kappa(0, 5, 5, 0) == -1.0
    # Agreement exactly at chance level -> kappa 0.
    assert cohen_kappa(1, 1, 1, 1) == 0.0
    # Hand calculation: n11=1 n10=1 n01=0 n00=2 -> p_o=0.75, p_e=0.5 -> 0.5.
    assert cohen_kappa(1, 1, 0, 2) == 0.5
    # Both raters gave one constant label -> undefined (p_e = 1).
    assert cohen_kappa(4, 0, 0, 0) is None
    assert cohen_kappa(0, 0, 0, 4) is None


def test_kappa_interpretation_bands() -> None:
    assert kappa_interpretation(None) == "undefined"
    assert kappa_interpretation(-0.01) == "poor"
    assert kappa_interpretation(0.0) == "slight"
    assert kappa_interpretation(0.20) == "slight"
    assert kappa_interpretation(0.21) == "fair"
    assert kappa_interpretation(0.40) == "fair"
    assert kappa_interpretation(0.60) == "moderate"
    assert kappa_interpretation(0.80) == "substantial"
    assert kappa_interpretation(0.81) == "almost perfect"
    assert kappa_interpretation(1.0) == "almost perfect"


# --- score -----------------------------------------------------------------


def test_score_matches_hand_computed_table(tmp_path: Path) -> None:
    queries = _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    assert main(_score_args(tmp_path)) == 0

    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert result["reviewers"]["1"]["covered"] == 2
    assert result["reviewers"]["2"]["covered"] == 1
    assert result["reviewers"]["1"]["valid"] == len(QUERIES)
    assert result["reviewers"]["1"]["coverage"] == 0.5
    assert result["reviewers"]["2"]["coverage"] == 0.25

    agreement = result["agreement"]
    assert agreement["queries"] == 4
    assert agreement["contingency"] == {"n11": 1, "n10": 1, "n01": 0, "n00": 2}
    assert agreement["both_covered"] == 1
    assert agreement["both_covered_rate"] == 0.25
    assert agreement["both_not_covered"] == 2
    assert agreement["disagreements"] == 1
    assert agreement["observed_agreement"] == {"agree": 3, "total": 4, "rate": 0.75}
    assert agreement["cohen_kappa"] == 0.5
    assert agreement["cohen_kappa_interpretation"] == "moderate"
    assert agreement["cohen_kappa_note"] is None

    assert result["disagreements"] == [
        {
            "query_id": "q02",
            "query": QUERIES[1][0],
            "reviewer1": 1,
            "reviewer2": 0,
            "source": "gsc",
        }
    ]
    assert result["queries_path"] == str(queries)
    assert result["run_id"] == RUN_ID
    assert result["llm_comparison"] is None

    report = (_run_dir(tmp_path) / REPORT_FILENAME).read_text(encoding="utf-8")
    assert "Cohen's κ: 0.5000（moderate）" in report
    assert "一致率（observed agreement）: 3/4 (75.0%)" in report
    assert "q02" in report


def test_score_perfect_and_chance_agreement(tmp_path: Path) -> None:
    queries = _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 1, 0, 0)))
    assert main(_score_args(tmp_path)) == 0
    perfect = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert perfect["agreement"]["cohen_kappa"] == 1.0
    assert perfect["agreement"]["cohen_kappa_interpretation"] == "almost perfect"
    assert perfect["agreement"]["observed_agreement"]["rate"] == 1.0
    assert perfect["disagreements"] == []

    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 1, 0)))
    assert main(_score_args(tmp_path)) == 0
    chance = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert chance["agreement"]["cohen_kappa"] == 0.0
    assert chance["agreement"]["cohen_kappa_interpretation"] == "slight"
    assert chance["agreement"]["disagreements"] == 2
    assert queries.exists()


def test_score_complete_disagreement_and_constant_labels(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((0, 0, 1, 1)))
    assert main(_score_args(tmp_path)) == 0
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert result["agreement"]["cohen_kappa"] == -1.0
    assert result["agreement"]["cohen_kappa_interpretation"] == "poor"
    assert result["agreement"]["both_covered"] == 0

    # Both raters gave only 1: kappa is undefined, not 1.
    _write_pair(tmp_path, _answers((1, 1, 1, 1)), _answers((1, 1, 1, 1)))
    assert main(_score_args(tmp_path)) == 0
    constant = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert constant["agreement"]["cohen_kappa"] is None
    assert constant["agreement"]["cohen_kappa_interpretation"] == "undefined"
    assert constant["agreement"]["cohen_kappa_note"]
    report = (_run_dir(tmp_path) / REPORT_FILENAME).read_text(encoding="utf-8")
    assert "n/a（両者が同じ値だけを付けたため p_e = 1）" in report


def test_score_source_breakdown_and_disagreements(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 1)), _answers((1, 0, 0, 0)))
    assert main(_score_args(tmp_path)) == 0
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))

    sources = result["sources"]
    assert list(sources) == ["gsc", "article", "paraphrase"]
    assert sources["gsc"] == {
        "queries": 2,
        "reviewer1_covered": 2,
        "reviewer2_covered": 1,
        "both_covered": 1,
        "both_covered_rate": 0.5,
        "observed_agreement": 0.5,
        "disagreements": 1,
    }
    assert sources["article"]["queries"] == 1
    assert sources["article"]["both_covered_rate"] == 0.0
    assert sources["article"]["observed_agreement"] == 1.0
    assert sources["paraphrase"]["queries"] == 1
    assert sources["paraphrase"]["both_covered"] == 0
    assert [entry["query_id"] for entry in result["disagreements"]] == ["q02", "q04"]
    assert [entry["source"] for entry in result["disagreements"]] == ["gsc", "paraphrase"]


def test_score_h1_reference_threshold(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    assert main(_score_args(tmp_path)) == 0
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    reference = result["h1_reference"]
    assert reference["min_coverage"] == H1_MIN_COVERAGE
    assert reference["required_covered"] == 2
    assert reference["human_covered"] == 1
    assert reference["human_coverage"] == 0.25
    assert reference["coverage_met"] is False

    # 17 queries: 9/17 is the 50% threshold, and all-17 covered meets it.
    queries = _write_queries(tmp_path, count=17)
    generated = tuple(
        (f"cbx 質問{index} {QUERY_MARKER}", "gsc", f"note {index}") for index in range(1, 18)
    )
    all_covered = {query: "1" for query, _source, _note in generated}
    _write_pair(tmp_path, all_covered, all_covered, queries=generated)
    args = [
        "score",
        "--run-id",
        RUN_ID,
        "--experiments-dir",
        str(tmp_path / "experiments"),
        "--queries",
        str(queries),
    ]
    assert main(args) == 0
    big = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert big["h1_reference"]["required_covered"] == 9
    assert big["h1_reference"]["coverage_met"] is True


def test_score_compares_with_llm_judgments(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 1)))
    llm_path = _run_dir(tmp_path) / "results.jsonl"
    llm_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "coverage",
                        "query": QUERIES[0][0],
                        "condition": "qi_geo",
                        "covered": True,
                    }
                ),
                json.dumps(
                    {
                        "type": "coverage",
                        "query": QUERIES[1][0],
                        "condition": "qi_geo",
                        "covered": False,
                    }
                ),
                json.dumps(
                    {
                        "type": "coverage",
                        "query": QUERIES[2][0],
                        "condition": "headings",
                        "covered": True,
                    }
                ),
                json.dumps(
                    {
                        "type": "coverage",
                        "query": QUERIES[3][0],
                        "condition": "qi_geo",
                        "covered": None,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert main(_score_args(tmp_path, "--llm-judgments", str(llm_path))) == 0
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    comparison = result["llm_comparison"]
    assert comparison["condition"] == "qi_geo"
    assert comparison["file"] == str(llm_path)
    # The headings record and the null verdict are not compared.
    assert comparison["compared"] == 2
    assert comparison["llm_covered"] == 1
    assert comparison["llm_coverage"] == 0.5
    assert comparison["reviewer1_agreement"] == {"agree": 1, "total": 2, "rate": 0.5}
    assert comparison["reviewer2_agreement"] == {"agree": 2, "total": 2, "rate": 1.0}
    assert comparison["unanimous_agreement"] == {"agree": 1, "total": 2, "rate": 0.5}
    assert comparison["disagreements"] == [
        {
            "query_id": "q02",
            "query": QUERIES[1][0],
            "reviewer1": 1,
            "reviewer2": 0,
            "llm": 0,
        }
    ]
    report = (_run_dir(tmp_path) / REPORT_FILENAME).read_text(encoding="utf-8")
    assert "LLM 判定との比較" in report
    assert "比較できたクエリ: 2 本" in report


def test_score_accepts_yes_no_and_true_false(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(
        tmp_path,
        {
            QUERIES[0][0]: "TRUE",
            QUERIES[1][0]: "no",
            QUERIES[2][0]: "Yes",
            QUERIES[3][0]: "0",
        },
        {
            QUERIES[0][0]: "1",
            QUERIES[1][0]: "false",
            QUERIES[2][0]: "yes",
            QUERIES[3][0]: "no",
        },
    )
    assert main(_score_args(tmp_path)) == 0
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert result["agreement"]["observed_agreement"]["rate"] == 1.0
    assert result["agreement"]["both_covered"] == 2


def test_score_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    assert main(_score_args(tmp_path, "--dry-run")) == 0
    assert not (_run_dir(tmp_path) / SCORE_JSON_FILENAME).exists()
    assert not (_run_dir(tmp_path) / REPORT_FILENAME).exists()
    stdout = capsys.readouterr().out
    assert "Cohen's κ" in stdout
    assert "dry_run=true" in stdout


def test_score_rejects_outputs_outside_experiments(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    outside_json = tmp_path / "outside" / "score.json"
    assert main(_score_args(tmp_path, "--json-output", str(outside_json))) == 1
    assert not outside_json.exists()
    assert not (_run_dir(tmp_path) / REPORT_FILENAME).exists()
    assert main(_score_args(tmp_path, "--json-output", str(outside_json), "--force")) == 0
    assert outside_json.exists()


def test_score_defaults_to_run_id_paths(tmp_path: Path) -> None:
    _write_run(tmp_path)
    queries = _write_queries(tmp_path)
    for reviewer, answers in (("1", _answers((1, 1, 0, 0))), ("2", _answers((1, 0, 0, 0)))):
        assert main(_export_args(tmp_path, "--reviewer", reviewer)) == 0
        sheet = _sheet_path(tmp_path, reviewer)
        sheet.write_text(_sheet_text(sheet, answers), encoding="utf-8")
    assert (
        main(
            [
                "score",
                "--run-id",
                RUN_ID,
                "--experiments-dir",
                str(tmp_path / "experiments"),
                "--queries",
                str(queries),
            ]
        )
        == 0
    )
    assert (_run_dir(tmp_path) / SCORE_JSON_FILENAME).exists()
    assert (_run_dir(tmp_path) / REPORT_FILENAME).exists()
    result = json.loads((_run_dir(tmp_path) / SCORE_JSON_FILENAME).read_text(encoding="utf-8"))
    assert result["reviewers"]["1"]["file"] == str(_sheet_path(tmp_path, "1"))
    assert result["reviewers"]["2"]["file"] == str(_sheet_path(tmp_path, "2"))


def test_score_accepts_explicit_sheet_files_without_run_id(tmp_path: Path) -> None:
    queries = _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    args = [
        "score",
        "--reviewer1-file",
        str(_sheet_path(tmp_path, "1")),
        "--reviewer2-file",
        str(_sheet_path(tmp_path, "2")),
        "--queries",
        str(queries),
        "--experiments-dir",
        str(tmp_path / "experiments"),
    ]
    assert main(args) == 0
    assert (_run_dir(tmp_path) / SCORE_JSON_FILENAME).exists()


def test_score_requires_run_id_or_explicit_files(tmp_path: Path) -> None:
    queries = _write_queries(tmp_path)
    args = [
        "score",
        "--reviewer1-file",
        str(_sheet_path(tmp_path, "1")),
        "--queries",
        str(queries),
        "--experiments-dir",
        str(tmp_path / "experiments"),
    ]
    assert main(args) == 1


# --- score input validation ------------------------------------------------


def test_parse_covered_rejects_unknown_values() -> None:
    for value, expected in ((" 1 ", True), ("TRUE", True), ("yes", True), ("0", False)):
        assert parse_covered(value, where="row") is expected
    with pytest.raises(HumanH1Error, match="covered must be one of"):
        parse_covered("maybe", where="row")
    with pytest.raises(HumanH1Error, match="covered must be one of"):
        parse_covered("2", where="row")


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda rows: rows[1].__setitem__(2, ""),
            "empty covered",
        ),
        (
            lambda rows: rows[1].__setitem__(2, "maybe"),
            "covered must be one of 0/1/true/false/yes/no",
        ),
        (
            lambda rows: rows[2].__setitem__(0, rows[1][0]),
            "duplicate query_id",
        ),
        (
            lambda rows: rows[1].__setitem__(0, ""),
            "empty query_id",
        ),
        (
            lambda rows: rows[1].__setitem__(1, ""),
            "empty query",
        ),
        (
            lambda rows: rows[1].__setitem__(3, "abc"),
            "matched_gap_index must be an integer",
        ),
        (
            lambda rows: rows[1].__setitem__(3, "0"),
            "matched_gap_index must be >= 1",
        ),
        (
            lambda rows: rows[1].pop(),
            "expected 5 field(s) for the header, got 4",
        ),
    ],
)
def test_parse_sheet_rows_reports_bad_rows(tmp_path: Path, mutate: Any, message: str) -> None:
    rows: list[list[str]] = [list(SHEET_COLUMNS)]
    for index, (query, _source, _note) in enumerate(QUERIES, start=1):
        rows.append([f"q{index:02d}", query, "1", "", ""])
    mutated: list[list[str]] = [row[:] for row in rows]
    mutate(mutated)
    path = tmp_path / "sheet.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerows(mutated)
    with pytest.raises(HumanH1Error, match=re.escape(message)) as excinfo:
        parse_sheet_rows(path, label="reviewer1")
    assert "line" in str(excinfo.value)


def test_parse_sheet_rows_rejects_missing_columns_and_empty_files(tmp_path: Path) -> None:
    no_covered = tmp_path / "no_covered.csv"
    no_covered.write_text("query_id,query,note\nq01,alpha,\n", encoding="utf-8")
    with pytest.raises(HumanH1Error, match=re.escape("missing required column(s): covered")):
        parse_sheet_rows(no_covered, label="reviewer1")

    extra = tmp_path / "extra.csv"
    extra.write_text("query_id,query,covered,reviewer\nq01,alpha,1,me\n", encoding="utf-8")
    with pytest.raises(HumanH1Error, match=re.escape("unknown column(s): reviewer")):
        parse_sheet_rows(extra, label="reviewer1")

    header_only = tmp_path / "header.csv"
    header_only.write_text(",".join(SHEET_COLUMNS) + "\n", encoding="utf-8")
    with pytest.raises(HumanH1Error, match="no data rows"):
        parse_sheet_rows(header_only, label="reviewer1")

    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(HumanH1Error, match="empty file"):
        parse_sheet_rows(empty, label="reviewer1")

    missing = tmp_path / "missing.csv"
    with pytest.raises(HumanH1Error, match="cannot read reviewer1 sheet"):
        parse_sheet_rows(missing, label="reviewer1")


def test_score_cli_rejects_row_count_and_id_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_queries(tmp_path)
    paths = _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    lines = paths[1].read_text(encoding="utf-8").splitlines()
    paths[1].write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    assert main(_score_args(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "disagree on query_id set" in err
    assert "reviewer1 rows=4, reviewer2 rows=3" in err
    assert not (_run_dir(tmp_path) / SCORE_JSON_FILENAME).exists()


def test_score_cli_rejects_query_text_mismatch(tmp_path: Path) -> None:
    _write_queries(tmp_path)
    paths = _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    rows = _read_sheet(paths[1])
    rows[0]["query"] = "a different query"
    with paths[1].open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SHEET_COLUMNS), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    assert main(_score_args(tmp_path)) == 1


def test_score_rejects_query_not_in_query_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_queries(tmp_path)
    paths = _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    for path in paths:
        rows = _read_sheet(path)
        rows[0]["query"] = "unknown query"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(SHEET_COLUMNS), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    assert main(_score_args(tmp_path)) == 1
    assert "not in the query set" in capsys.readouterr().err


def test_score_rejects_invalid_llm_judgment_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_queries(tmp_path)
    _write_pair(tmp_path, _answers((1, 1, 0, 0)), _answers((1, 0, 0, 0)))
    empty = _run_dir(tmp_path) / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert main(_score_args(tmp_path, "--llm-judgments", str(empty))) == 1
    assert "no coverage records" in capsys.readouterr().err


def test_score_sheets_report_per_rater_valid_rows(tmp_path: Path) -> None:
    specs = load_queries(_write_queries(tmp_path))
    assert len(specs) == len(QUERIES)
    rows1 = [
        JudgedRow(query_id=f"q{index:02d}", query=query, covered=index % 2 == 1)
        for index, (query, _source, _note) in enumerate(QUERIES, start=1)
    ]
    rows2 = [JudgedRow(row.query_id, row.query, True) for row in rows1]
    result = score_sheets(rows1, rows2, specs=specs)
    assert result["reviewers"]["1"]["valid"] == len(QUERIES)
    assert result["reviewers"]["2"]["valid"] == len(QUERIES)
    assert result["reviewers"]["2"]["covered"] == len(QUERIES)
    assert result["agreement"]["both_covered"] == 2
    assert result["agreement"]["observed_agreement"]["rate"] == 0.5


# --- generated artifacts stay under experiments/ ---------------------------


def test_generated_files_stay_under_experiments(tmp_path: Path) -> None:
    _write_run(tmp_path)
    assert main(_export_args(tmp_path, "--reviewer", "1")) == 0
    assert main(_export_args(tmp_path, "--reviewer", "2")) == 0
    for reviewer, labels in (("1", (1, 1, 0, 0)), ("2", (1, 0, 0, 0))):
        sheet = _sheet_path(tmp_path, reviewer)
        sheet.write_text(_sheet_text(sheet, _answers(labels)), encoding="utf-8")
    assert main(_score_args(tmp_path)) == 0

    generated = [
        _sheet_path(tmp_path, "1"),
        _sheet_path(tmp_path, "2"),
        _candidates_path(tmp_path),
        _run_dir(tmp_path) / SCORE_JSON_FILENAME,
        _run_dir(tmp_path) / REPORT_FILENAME,
    ]
    for path in generated:
        assert path.is_relative_to(tmp_path / "experiments")
    for path in generated:
        if path == _candidates_path(tmp_path):
            assert GAP_MARKER in path.read_text(encoding="utf-8")
        else:
            assert QUERY_MARKER in path.read_text(encoding="utf-8")

    # No tracked repository file may hold the query strings or gap text.
    skipped = {".git", "experiments", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skipped for part in path.relative_to(REPO_ROOT).parts):
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        assert QUERY_MARKER not in content, f"query string leaked into {path}"
        assert GAP_MARKER not in content, f"gap description leaked into {path}"
