"""Tests for the live query set loader (issue #1).

Every test runs offline with sockets blocked. Synthetic YAML is written to
``tmp_path``; one test loads the committed ``configs/live-cbx-queries.yaml``.
"""

from __future__ import annotations

import re
import socket
from collections import Counter
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live.queries import (
    SOURCE_ARTICLE,
    SOURCE_GSC,
    SOURCE_PARAPHRASE,
    QuerySet,
    QuerySetError,
    QuerySpec,
    load_queries,
    load_query_set,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CBX_QUERIES_PATH = REPO_ROOT / "configs" / "live-cbx-queries.yaml"
CBX_PARAPHRASES_PATH = REPO_ROOT / "configs" / "live-cbx-paraphrases.yaml"
CBX_PARAPHRASES_EXPANDED_PATH = REPO_ROOT / "configs" / "live-cbx-paraphrases-expanded.yaml"
CBD_QUERIES_PATH = REPO_ROOT / "configs" / "live-cbd-queries.yaml"
TARGET_URL = "https://www.thch-vape.shop/guide/substance/cbx"
TARGET_SITE = "https://www.thch-vape.shop"

# Metric keys that must never reach the repository (issue #7 constraints).
GSC_METRIC_KEYS = ("impressions", "clicks", "ctr", "position")

# Expanded paraphrase note: names the main query it rewrites, then the change.
PARAPHRASE_NOTE_PATTERN = re.compile(r"^主クエリ「(?P<main>[^」]+)」の言い換え: (?P<change>.+)$")


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _write(tmp_path: Path, document: Any, name: str = "queries.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return path


def _document(queries: Any) -> dict[str, Any]:
    return {"target_url": TARGET_URL, "target_site": TARGET_SITE, "queries": queries}


def _entry(
    query: Any = "cbx とは",
    source: Any = SOURCE_GSC,
    note: Any = "GSC 上位クエリ",
) -> dict[str, Any]:
    return {"query": query, "source": source, "note": note}


# --- committed query set ---------------------------------------------------


def test_cbx_query_set_loads_within_expected_size_and_sources() -> None:
    """configs/live-cbx-queries.yaml が 12〜20 本で GSC 主軸になっている。"""
    specs = load_queries(CBX_QUERIES_PATH)

    assert 12 <= len(specs) <= 20
    sources = [spec.source for spec in specs]
    assert sources.count(SOURCE_GSC) >= 10
    assert 2 <= sources.count(SOURCE_ARTICLE) <= 4
    assert set(sources) <= {SOURCE_GSC, SOURCE_ARTICLE}
    assert len({spec.query.casefold() for spec in specs}) == len(specs)
    assert all(spec.note for spec in specs)
    assert all(spec.query.strip() == spec.query for spec in specs)


def test_cbx_query_set_has_no_gsc_metrics_or_numbers() -> None:
    """GSC の数値（表示回数・クリック数・順位）をファイルに書かない。"""
    raw = yaml.safe_load(CBX_QUERIES_PATH.read_text(encoding="utf-8"))

    assert set(raw) == {"target_url", "target_site", "queries"}
    assert raw["target_url"] == TARGET_URL
    assert raw["target_site"] == TARGET_SITE
    for entry in raw["queries"]:
        assert set(entry) == {"query", "source", "note"}
        assert not set(entry) & set(GSC_METRIC_KEYS)
        assert not re.search(r"[0-9]", entry["note"]), entry["note"]


def test_cbx_query_set_queries_target_the_cbx_page() -> None:
    """抽取されたクエリが CBX 頁のロングテール検索語になっている。"""
    queries = [spec.query for spec in load_queries(CBX_QUERIES_PATH)]

    assert all("cbx" in query.casefold() for query in queries)
    assert "cbx とは" in queries


def test_cbd_query_set_loads_for_the_cbd_page_as_hand_written_queries() -> None:
    """configs/live-cbd-queries.yaml は CBD ページ向けの人手クエリ 17 本（article）。"""
    query_set = load_query_set(CBD_QUERIES_PATH)
    raw = yaml.safe_load(CBD_QUERIES_PATH.read_text(encoding="utf-8"))

    assert set(raw) == {"target_url", "target_site", "queries"}
    assert query_set.target_url == "https://www.thch-vape.shop/guide/substance/cbd"
    assert query_set.target_site == TARGET_SITE
    assert len(query_set.queries) == 17
    assert {spec.source for spec in query_set.queries} == {SOURCE_ARTICLE}
    assert len({spec.query.casefold() for spec in query_set.queries}) == 17
    assert all("cbd" in spec.query.casefold() for spec in query_set.queries)
    for entry in raw["queries"]:
        assert set(entry) == {"query", "source", "note"}
        assert entry["source"] == SOURCE_ARTICLE
        assert not set(entry) & set(GSC_METRIC_KEYS)
        assert not re.search(r"[0-9]", entry["note"]), entry["note"]


# --- committed paraphrase query set (issue #18) ---------------------------


def test_cbx_paraphrase_set_loads_within_expected_size_and_source() -> None:
    """configs/live-cbx-paraphrases.yaml が 10〜17 本・すべて paraphrase。"""
    query_set = load_query_set(CBX_PARAPHRASES_PATH)

    assert query_set.target_url == TARGET_URL
    assert query_set.target_site == TARGET_SITE
    assert 10 <= len(query_set.queries) <= 17
    assert {spec.source for spec in query_set.queries} == {SOURCE_PARAPHRASE}
    assert len({spec.query.casefold() for spec in query_set.queries}) == len(query_set.queries)
    assert all(spec.note.startswith("主クエリ「") for spec in query_set.queries)
    assert all("cbx" in spec.query.casefold() for spec in query_set.queries)


def test_cbx_paraphrase_set_has_no_gsc_metrics_and_rewrites_main_queries() -> None:
    """GSC 生値を持たず、主クエリとは別の言い回しになっている。"""
    raw = yaml.safe_load(CBX_PARAPHRASES_PATH.read_text(encoding="utf-8"))
    main_queries = {spec.query.casefold() for spec in load_queries(CBX_QUERIES_PATH)}

    assert set(raw) == {"target_url", "target_site", "queries"}
    for entry in raw["queries"]:
        assert set(entry) == {"query", "source", "note"}
        assert entry["source"] == SOURCE_PARAPHRASE
        assert not set(entry) & set(GSC_METRIC_KEYS)
        assert not re.search(r"[0-9]", entry["note"]), entry["note"]
        assert entry["query"].casefold() not in main_queries


# --- expanded paraphrase query set (issue #28, H3) ------------------------


def test_cbx_expanded_paraphrase_set_loads_with_schema_and_unique_queries() -> None:
    """configs/live-cbx-paraphrases-expanded.yaml は schema・source・重複を満たす。"""
    query_set = load_query_set(CBX_PARAPHRASES_EXPANDED_PATH)
    raw = yaml.safe_load(CBX_PARAPHRASES_EXPANDED_PATH.read_text(encoding="utf-8"))
    main_queries = {spec.query.casefold() for spec in load_queries(CBX_QUERIES_PATH)}
    first_step_queries = {spec.query.casefold() for spec in load_queries(CBX_PARAPHRASES_PATH)}

    assert set(raw) == {"target_url", "target_site", "queries"}
    assert query_set.target_url == TARGET_URL
    assert query_set.target_site == TARGET_SITE
    assert {spec.source for spec in query_set.queries} == {SOURCE_PARAPHRASE}
    assert len({spec.query.casefold() for spec in query_set.queries}) == len(query_set.queries)
    assert all("cbx" in spec.query.casefold() for spec in query_set.queries)
    for entry in raw["queries"]:
        assert set(entry) == {"query", "source", "note"}
        assert entry["source"] == SOURCE_PARAPHRASE
        assert not set(entry) & set(GSC_METRIC_KEYS)
        assert not re.search(r"[0-9]", entry["note"]), entry["note"]
        assert entry["query"].casefold() not in main_queries
        assert entry["query"].casefold() not in first_step_queries


def test_cbx_expanded_paraphrase_set_has_three_to_five_per_main_intent() -> None:
    """主クエリ 17 意図のそれぞれに 3〜5 本の言い換えがあり、note が元を指す。"""
    main_queries = [spec.query for spec in load_queries(CBX_QUERIES_PATH)]
    specs = load_query_set(CBX_PARAPHRASES_EXPANDED_PATH).queries

    counts: Counter[str] = Counter()
    for spec in specs:
        match = PARAPHRASE_NOTE_PATTERN.match(spec.note)
        assert match, spec.note
        assert match["change"].strip()
        counts[match["main"]] += 1

    assert set(counts) == set(main_queries)
    assert all(3 <= count <= 5 for count in counts.values()), counts
    assert 3 * len(main_queries) <= len(specs) <= 5 * len(main_queries)


def test_load_queries_accepts_paraphrase_source(tmp_path: Path) -> None:
    """source: paraphrase を受理し、未知 source は引き続き拒否する。"""
    path = _write(tmp_path, _document([_entry("cbxって何ですか", SOURCE_PARAPHRASE, "言い換え")]))

    specs = load_queries(path)

    assert specs == (QuerySpec(query="cbxって何ですか", source=SOURCE_PARAPHRASE, note="言い換え"),)


def test_load_queries_rejects_duplicate_paraphrase(tmp_path: Path) -> None:
    """言い換えセットでも重複クエリは拒否する。"""
    path = _write(
        tmp_path,
        _document(
            [
                _entry("cbxって何ですか", SOURCE_PARAPHRASE, "主クエリの言い換え"),
                _entry("CBXって何ですか", SOURCE_PARAPHRASE, "重複"),
            ]
        ),
    )

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(path)

    assert "queries[1]" in str(exc_info.value)


# --- loading ---------------------------------------------------------------


def test_load_queries_returns_frozen_specs_in_file_order(tmp_path: Path) -> None:
    """ファイル順の frozen dataclass を返し、前後の空白を整える。"""
    path = _write(
        tmp_path,
        _document(
            [
                _entry("cbx とは", SOURCE_GSC, "  GSC 上位クエリ "),
                _entry("cbx  安全性", SOURCE_ARTICLE, "記事の見出しから"),
            ]
        ),
    )

    specs = load_queries(path)

    assert specs == (
        QuerySpec(query="cbx とは", source=SOURCE_GSC, note="GSC 上位クエリ"),
        QuerySpec(query="cbx 安全性", source=SOURCE_ARTICLE, note="記事の見出しから"),
    )
    with pytest.raises(FrozenInstanceError):
        specs[0].query = "other"  # type: ignore[misc]


def test_load_queries_accepts_str_path(tmp_path: Path) -> None:
    """str パスでも同じ結果になる。"""
    path = _write(tmp_path, _document([_entry()]))

    assert load_queries(str(path)) == load_queries(path)


def test_load_query_set_returns_target_metadata_and_queries(tmp_path: Path) -> None:
    """load_query_set は target_url / target_site とクエリを返す。"""
    path = _write(tmp_path, _document([_entry(), _entry("cbx 安全性", SOURCE_ARTICLE, "記事")]))

    query_set = load_query_set(path)

    assert query_set == QuerySet(
        target_url=TARGET_URL,
        target_site=TARGET_SITE,
        queries=(
            QuerySpec(query="cbx とは", source=SOURCE_GSC, note="GSC 上位クエリ"),
            QuerySpec(query="cbx 安全性", source=SOURCE_ARTICLE, note="記事"),
        ),
    )
    assert query_set.queries == load_queries(path)


def test_load_queries_ignores_extra_top_level_keys(tmp_path: Path) -> None:
    """トップレベルの未知キー（コメント的な設定）は無視される。"""
    document = _document([_entry()])
    document["note"] = "set-level note"
    path = _write(tmp_path, document)

    assert len(load_queries(path)) == 1


# --- validation errors -----------------------------------------------------


def test_load_queries_rejects_missing_file(tmp_path: Path) -> None:
    """ファイルが読めない場合は QuerySetError。"""
    with pytest.raises(QuerySetError) as exc_info:
        load_queries(tmp_path / "missing.yaml")

    assert "missing.yaml" in str(exc_info.value)


def test_load_queries_rejects_invalid_yaml(tmp_path: Path) -> None:
    """YAML 構文エラーは QuerySetError。"""
    path = tmp_path / "broken.yaml"
    path.write_text("queries: [\n", encoding="utf-8")

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(path)

    assert "broken.yaml" in str(exc_info.value)


def test_load_queries_rejects_non_mapping_top_level(tmp_path: Path) -> None:
    """トップレベルが mapping でない場合は QuerySetError。"""
    path = tmp_path / "list.yaml"
    path.write_text("- cbx とは\n", encoding="utf-8")

    with pytest.raises(QuerySetError):
        load_queries(path)


@pytest.mark.parametrize("key", ["target_url", "target_site"])
def test_load_queries_requires_target_keys(tmp_path: Path, key: str) -> None:
    """target_url / target_site は必須。"""
    document = _document([_entry()])
    del document[key]

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, document))

    assert key in str(exc_info.value)


def test_load_queries_rejects_target_url_outside_target_site(tmp_path: Path) -> None:
    """target_url が target_site の下にない場合は QuerySetError。"""
    document = _document([_entry()])
    document["target_site"] = "https://example.com"

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, document))

    assert "target_site" in str(exc_info.value)


@pytest.mark.parametrize("queries", [None, [], "cbx とは", {}])
def test_load_queries_rejects_empty_or_non_list_queries(tmp_path: Path, queries: Any) -> None:
    """queries は要素 1 つ以上のリスト。"""
    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document(queries)))

    assert "queries" in str(exc_info.value)


def test_load_queries_rejects_non_mapping_entry(tmp_path: Path) -> None:
    """各要素は mapping。"""
    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document(["cbx とは"])))

    assert "queries[0]" in str(exc_info.value)


@pytest.mark.parametrize("key", ["query", "source", "note"])
def test_load_queries_reports_missing_entry_key(tmp_path: Path, key: str) -> None:
    """必須キーが欠けた場合は、キー名と位置を報告する。"""
    entry = _entry()
    del entry[key]

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document([_entry(), entry])))

    message = str(exc_info.value)
    assert "queries[1]" in message
    assert key in message


def test_load_queries_rejects_unknown_entry_key(tmp_path: Path) -> None:
    """未知のキー（例: GSC の数値）は受け入れない。"""
    entry = _entry()
    entry["impressions"] = 467

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document([entry])))

    assert "impressions" in str(exc_info.value)


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        (_entry(query="  "), "query"),
        (_entry(note=""), "note"),
        (_entry(query=42), "query"),
        (_entry(source=None), "source"),
    ],
)
def test_load_queries_rejects_empty_or_non_string_values(
    tmp_path: Path, entry: dict[str, Any], key: str
) -> None:
    """query / source / note は空でない文字列でなければならない。"""
    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document([entry])))

    assert key in str(exc_info.value)


def test_load_queries_rejects_unknown_source(tmp_path: Path) -> None:
    """source は gsc / article / paraphrase のいずれか。"""
    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document([_entry(source="serp")])))

    assert "serp" in str(exc_info.value)


def test_load_queries_rejects_duplicate_query(tmp_path: Path) -> None:
    """重複（大文字小文字・空白を無視）を検出し、位置を報告する。"""
    duplicate = _entry("CBX  とは", SOURCE_ARTICLE, "記事から")

    with pytest.raises(QuerySetError) as exc_info:
        load_queries(_write(tmp_path, _document([_entry(), duplicate])))

    message = str(exc_info.value)
    assert "queries[1]" in message
    assert "queries[0]" in message
