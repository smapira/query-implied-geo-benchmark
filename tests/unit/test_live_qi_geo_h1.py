"""Tests for the QI-GEO H1 pilot runner (issue #11).

Every test runs offline: sockets are blocked, the article fetcher and LLM
client are local fakes, and all article/query content is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import socket
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.live import qi_geo_h1 as h1_module
from benchmarks.live.article import Article
from benchmarks.live.qi_geo_h1 import (
    CONDITION_HEADINGS,
    CONDITION_HEADINGS_SAME_COUNT,
    CONDITION_QI_GEO,
    COVERAGE_SYSTEM_PROMPT,
    VALIDITY_SYSTEM_PROMPT,
    H1Config,
    bigram_jaccard,
    build_coverage_prompt,
    build_report,
    build_summary,
    build_validity_prompt,
    char_bigrams,
    heading_candidates,
    heading_candidates_same_count,
    load_config,
    main,
    parse_config,
    run_h1,
    selected_gap_candidates,
)
from benchmarks.live.qi_geo_review import ReviewError, excerpt_text
from qigeo.llm import LLMResponse, Usage
from qigeo.manifest import sha256_file
from qigeo.optimizers.qi_geo.blocks import extract_blocks
from qigeo.optimizers.qi_geo.edits import append_addition

REPO_ROOT = Path(__file__).resolve().parents[2]
H1_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-qi-geo-h1.yaml"
H1_EXPANDED_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbx-qi-geo-h1-expanded.yaml"
H1_CBD_CONFIG_PATH = REPO_ROOT / "configs" / "live-cbd-qi-geo-h1.yaml"
PARAPHRASES_PATH = REPO_ROOT / "configs" / "live-cbx-paraphrases.yaml"
TARGET_URL = "https://www.thch-vape.shop/guide/substance/cbx"
TARGET_SITE = "https://www.thch-vape.shop"
MODEL = "test-model"
JUDGE_MODEL = "judge-model"

BODY = "Alpha topic is explained here. Beta detail is mentioned."
EDIT_ADDITION = "Its usage and safety are explained."
EDIT_TEXT = BODY + " " + EDIT_ADDITION
REVIEW_BODY = "Alpha topic is explained here.\n\nBeta detail is mentioned."
REVIEW_ADDITION = "Reviewed addition stays."
REVIEW_SOURCE_ID = "live-cbx:target:source:0"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class _ScriptedLLM:
    provider = "scripted"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_if_called = False

    def complete(
        self,
        *,
        prompt: str,
        system: str | None = None,
        model: str,
        temperature: float,
        n: int,
        max_tokens: int,
    ) -> LLMResponse:
        if self.fail_if_called:
            raise AssertionError("LLM must not be called")
        self.calls.append(
            {
                "prompt": prompt,
                "system": system,
                "model": model,
                "temperature": temperature,
                "n": n,
                "max_tokens": max_tokens,
            }
        )
        text = self._respond(prompt, system)
        return LLMResponse(
            texts=(text,),
            usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model=model,
            provider=self.provider,
        )

    def _respond(self, prompt: str, system: str | None) -> str:
        if system == COVERAGE_SYSTEM_PROMPT:
            query = prompt.split("Search query:\n", 1)[1].split("\n\nCandidate topics:", 1)[0]
            covered = "alpha" in query.casefold() and (
                "Alpha topic usage" in prompt or "Alpha topic safety" in prompt
            )
            return json.dumps({"covered": covered, "reason": "synthetic coverage verdict"})
        if system == VALIDITY_SYSTEM_PROMPT:
            return json.dumps({"grounded": True, "reason": "synthetic grounding verdict"})
        if "Resolve coreferences" in prompt:
            return json.dumps({"mentions": [{"mention": "here", "entity": "Alpha topic"}]})
        if "Extract entities and subject-predicate-object relations" in prompt:
            return json.dumps(
                {
                    "entities": [
                        ["Alpha topic", "concept", "b0001"],
                        ["Beta detail", "concept", "b0001"],
                    ],
                    "relations": [["E1", "is explained in", "E2", "b0001"]],
                }
            )
        if "Map each entity to a KG node id/type" in prompt:
            return json.dumps(
                {
                    "nodes": [
                        {"name": "Alpha topic", "kg_id": "kg:concept:alpha", "kg_type": "concept"},
                        {"name": "Beta detail", "kg_id": "kg:concept:beta", "kg_type": "concept"},
                    ],
                    "relations": [
                        {
                            "subject": "Alpha topic",
                            "predicate": "is explained in",
                            "object": "Beta detail",
                            "kg_predicate": "kg:relation:explain",
                            "relation_type": "definitional",
                        }
                    ],
                }
            )
        if "Expand the document knowledge graph" in prompt:
            return json.dumps(
                {
                    "terms": [
                        {
                            "concept": "Alpha topic rationale",
                            "source_node": "kg:concept:alpha",
                            "relation_type": "definitional",
                            "rationale": "definition of alpha topic",
                            "anchor_id": "b0001",
                        }
                    ]
                }
            )
        if "Infer the search intents" in prompt:
            return json.dumps(
                {
                    "intents": [
                        [
                            "How alpha topic is used",
                            "alpha topic usage",
                            "b0001",
                            0.8,
                            "The block explains alpha topic.",
                        ]
                    ]
                }
            )
        if "Identify informational gaps" in prompt:
            return json.dumps(
                {
                    "gaps": [
                        {
                            "concept": "Alpha topic usage",
                            "explanation": "How alpha topic is used.",
                            "rationale": "The block mentions alpha topic.",
                            "confidence": 0.8,
                            "anchor_id": "b0001",
                        },
                        {
                            "concept": "Alpha topic safety",
                            "explanation": "Safety of alpha topic.",
                            "rationale": "The block mentions alpha topic.",
                            "confidence": 0.5,
                            "anchor_id": "b0001",
                        },
                    ]
                }
            )
        if "Append one short localized addition" in prompt:
            return json.dumps(
                {
                    "anchor_id": "b0001",
                    "addition": EDIT_ADDITION,
                    "grounding": ["Alpha topic usage", "Alpha topic safety"],
                }
            )
        if "Decide whether the proposed block keeps the original claims" in prompt:
            return json.dumps(
                {"claims_preserved": True, "differences": [], "rationale": "same claims"}
            )
        raise AssertionError(f"unexpected prompt: {prompt[:80]!r}")


def _article(body: str = BODY) -> Article:
    return Article(
        url=TARGET_URL,
        title="Synthetic CBX title",
        h1="Synthetic CBX title",
        body_text=body,
        sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        updated_at=date(2026, 12, 20),
        fetched_at=datetime(2026, 12, 21, tzinfo=UTC),
        jsonld_types=("Article", "FAQPage"),
        headings=("Synthetic heading", "Other heading"),
        faq_questions=("Synthetic question?",),
    )


def _write_queries(tmp_path: Path) -> Path:
    path = tmp_path / "queries.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "target_url": TARGET_URL,
                "target_site": TARGET_SITE,
                "queries": [
                    {"query": "alpha topic usage", "source": "gsc", "note": "n1"},
                    {"query": "alpha topic safety", "source": "gsc", "note": "n2"},
                    {"query": "gamma query", "source": "article", "note": "n3"},
                ],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


def _write_paraphrase_queries(tmp_path: Path) -> Path:
    path = tmp_path / "paraphrase_queries.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "target_url": TARGET_URL,
                "target_site": TARGET_SITE,
                "queries": [
                    {
                        "query": "alpha topic usage",
                        "source": "paraphrase",
                        "note": "主クエリの言い換え n1",
                    },
                    {
                        "query": "alpha topic safety",
                        "source": "paraphrase",
                        "note": "主クエリの言い換え n2",
                    },
                    {
                        "query": "gamma query",
                        "source": "paraphrase",
                        "note": "主クエリの言い換え n3",
                    },
                ],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


def _write_pricing(tmp_path: Path) -> Path:
    path = tmp_path / "pricing.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "models": {
                    MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0},
                    JUDGE_MODEL: {"prompt_per_million": 1.0, "completion_per_million": 2.0},
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def _write_config(
    tmp_path: Path,
    *,
    budget_usd: float = 10.0,
    qi_geo: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> Path:
    data: dict[str, Any] = {
        "model": MODEL,
        "temperature": 0.0,
        "qi_geo": qi_geo
        if qi_geo is not None
        else {
            "chunk_chars": 200,
            "chunk_overlap_chars": 0,
            "max_gaps": 2,
            "max_edits": 3,
            "max_tokens_per_call": 256,
        },
        "llm": {"provider": "openai_compatible"},
        "judge": {"model": JUDGE_MODEL, "temperature": 0.0, "max_tokens": 128},
        "queries_path": str(_write_queries(tmp_path)),
        "pricing_path": str(_write_pricing(tmp_path)),
        "experiments_dir": str(tmp_path / "experiments"),
        "cache": {"enabled": False, "path": None},
        "budget_usd": budget_usd,
    }
    if overrides:
        data.update(overrides)
    path = tmp_path / "h1.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _read_records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _write_review_file(
    tmp_path: Path,
    block: Any,
    addition: str,
    *,
    source_id: str = REVIEW_SOURCE_ID,
    decision: str = "approve",
    anchor_id: str | None = None,
) -> Path:
    item = {
        "id": "r001",
        "source_id": source_id,
        "anchor_id": anchor_id or block.anchor_id,
        "block_sha256": hashlib.sha256(block.text.encode("utf-8")).hexdigest(),
        "block_excerpt": excerpt_text(block.text),
        "addition": addition,
        "grounding": ["Beta detail"],
        "decision": decision,
        "reviewer": "reviewer-a",
        "note": "synthetic decision",
    }
    path = tmp_path / "qi_geo_review.yaml"
    path.write_text(
        yaml.safe_dump({"version": 1, "items": [item]}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


# --- configuration ---------------------------------------------------------


def test_committed_config_loads_and_has_no_target_keys() -> None:
    """configs/live-cbx-qi-geo-h1.yaml が読み込め、target_url/site を持たない。"""
    raw = yaml.safe_load(H1_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(H1_CONFIG_PATH)

    assert isinstance(config, H1Config)
    assert config.model == "gpt-5.4-mini"
    assert config.temperature == pytest.approx(0.7)
    assert config.qi_geo.config.max_gaps == 5
    assert config.qi_geo.config.max_edits == 5
    assert config.qi_geo.diagnostics is True
    assert config.judge.model == "gpt-5.4-mini"
    assert config.judge.temperature == pytest.approx(0.0)
    assert config.llm.provider == "openai_compatible"
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.budget_usd == pytest.approx(1.0)
    assert config.cache.enabled is True
    assert config.review_file is None
    json.dumps(config.to_dict())


def test_committed_expanded_config_differs_only_in_query_set_and_budget() -> None:
    """configs/live-cbx-qi-geo-h1-expanded.yaml は H3 の 68 本用の設定。"""
    raw = yaml.safe_load(H1_EXPANDED_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(H1_EXPANDED_CONFIG_PATH)
    main_config = load_config(H1_CONFIG_PATH)

    assert isinstance(config, H1Config)
    # 主クエリの H1 設定とは、クエリセットと予算上限だけが違う。
    assert config.queries_path == "configs/live-cbx-paraphrases-expanded.yaml"
    assert config.to_dict() | {"queries_path": main_config.queries_path} == (
        main_config.to_dict() | {"budget_usd": config.budget_usd}
    )
    # 68 本の保守的な実行前見積（1.785802 USD）が上限を下回る。
    assert config.budget_usd == pytest.approx(2.0)
    json.dumps(config.to_dict())


def test_committed_cbd_config_differs_only_in_query_set_and_budget() -> None:
    """configs/live-cbd-qi-geo-h1.yaml は H4(a) の CBD ページ用の設定。"""
    raw = yaml.safe_load(H1_CBD_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "target_url" not in raw
    assert "target_site" not in raw

    config = load_config(H1_CBD_CONFIG_PATH)
    main_config = load_config(H1_CONFIG_PATH)

    assert isinstance(config, H1Config)
    assert config.queries_path == "configs/live-cbd-queries.yaml"
    assert config.to_dict() | {"queries_path": main_config.queries_path} == (
        main_config.to_dict() | {"budget_usd": config.budget_usd}
    )
    assert config.budget_usd == pytest.approx(2.0)
    json.dumps(config.to_dict())


def test_minimal_config_applies_documented_defaults() -> None:
    """最小設定（model のみ）に既定値が入る。"""
    config = parse_config({"model": "minimal"})

    assert config.model == "minimal"
    assert config.temperature == pytest.approx(0.7)
    assert config.qi_geo.config.max_gaps == 5
    assert config.qi_geo.diagnostics is True
    assert config.judge.model == "minimal"
    assert config.judge.temperature == pytest.approx(0.0)
    assert config.judge.max_tokens == 512
    assert config.llm.provider == "openai_compatible"
    assert config.queries_path == "configs/live-cbx-queries.yaml"
    assert config.budget_usd == pytest.approx(1.0)
    assert config.cache.enabled is True


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"model": ""},
        {"model": "m", "unknown": 1},
        {"model": "m", "temperature": -1},
        {"model": "m", "budget_usd": 0},
        {"model": "m", "budget_usd": "1"},
        {"model": "m", "llm": {"provider": "other"}},
        {"model": "m", "llm": {"provider": "fake", "extra": 1}},
        {"model": "m", "llm": {"max_tokens_param": "other"}},
        {"model": "m", "judge": {"model": ""}},
        {"model": "m", "judge": {"temperature": -0.1}},
        {"model": "m", "judge": {"max_tokens": 0}},
        {"model": "m", "judge": {"extra": 1}},
        {"model": "m", "qi_geo": "x"},
        {"model": "m", "qi_geo": {"extra": 1}},
        {"model": "m", "qi_geo": {"max_gaps": 0}},
        {"model": "m", "qi_geo": {"diagnostics": False}},
        {"model": "m", "cache": {"enabled": "yes"}},
        {"model": "m", "review_file": ""},
        {"model": "m", "review_file": 1},
        {"model": "m", "queries_path": ""},
        {"model": "m", "pricing_path": ""},
        {"model": "m", "experiments_dir": ""},
    ],
)
def test_invalid_config_raises_config_error(data: Any) -> None:
    """未知キー・型不正・範囲外・H1 に必要な diagnostics=false は ConfigError。"""
    with pytest.raises(ValueError):
        parse_config(data)


def test_load_config_invalid_yaml_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.yaml"
    path.write_text("model: [unclosed\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid YAML"):
        load_config(path)


# --- deterministic metrics and prompts ------------------------------------


def test_bigram_jaccard_normalizes_and_handles_disjoint() -> None:
    """文字 bigram Jaccard は空白・全角・大小文字を正規化する。"""
    assert bigram_jaccard("CBX 成分", "ｃｂｘ 成分") == pytest.approx(1.0)
    assert bigram_jaccard("cbx 成分", "完全に無関係") == pytest.approx(0.0)
    assert char_bigrams("") == frozenset()
    assert char_bigrams("a") == frozenset({"a"})
    assert 0.0 < bigram_jaccard("cbx 成分", "cbx の成分と規制") < 1.0


def test_heading_candidates_dedupes_and_preserves_kinds() -> None:
    """見出しベースラインは見出しと FAQ 質問を重複除去して作る。"""
    article = _article()
    candidates = heading_candidates(article)

    assert [candidate.kind for candidate in candidates] == ["heading", "heading", "faq"]
    assert [candidate.text for candidate in candidates] == [
        "Synthetic heading",
        "Other heading",
        "Synthetic question?",
    ]
    assert candidates[0].candidate_id == "heading-1"
    assert candidates[2].candidate_id == "faq-1"


def test_heading_candidates_same_count_returns_document_order_prefix() -> None:
    """同数ベースラインは文書順の先頭 count 件で、0 件や超過も決定的に扱う。"""
    candidates = heading_candidates(_article())

    subset = heading_candidates_same_count(candidates, 2)

    assert [candidate.text for candidate in subset] == ["Synthetic heading", "Other heading"]
    assert heading_candidates_same_count(candidates, 0) == ()
    assert heading_candidates_same_count(candidates, -1) == ()
    assert heading_candidates_same_count(candidates, 10) == candidates


def test_selected_gap_candidates_extracts_selected_only_with_expansion() -> None:
    """段階 07 診断から selected のギャップだけを展開概念付きで取り出す。"""
    diagnostics = {
        "ranking": {
            "ranked_gaps": [
                {
                    "rank": 1,
                    "score": 5.5,
                    "selected": True,
                    "gap": {
                        "concept": "Alpha topic usage",
                        "explanation": "e1",
                        "rationale": "r1",
                        "confidence": 0.8,
                        "anchor_id": "b0001",
                    },
                    "convergence": 3,
                    "support_entities": ["Alpha topic"],
                    "support_blocks": ["b0001"],
                    "relation_importance": 1.0,
                },
                {
                    "rank": 2,
                    "score": 2.0,
                    "selected": False,
                    "gap": {
                        "concept": "not selected",
                        "explanation": "e2",
                        "rationale": "r2",
                        "confidence": 0.2,
                        "anchor_id": "b0001",
                    },
                    "convergence": 1,
                    "support_entities": [],
                    "support_blocks": ["b0001"],
                    "relation_importance": 0.0,
                },
            ]
        },
        "expansion": {"terms": [{"concept": "alpha topic usage", "rationale": "r"}]},
    }

    gaps = selected_gap_candidates(diagnostics)

    assert len(gaps) == 1
    assert gaps[0].candidate_id == "gap-1"
    assert gaps[0].concept == "Alpha topic usage"
    assert gaps[0].support_entities == ("Alpha topic",)
    assert gaps[0].matched_expansion_terms == ("alpha topic usage",)
    assert "Alpha topic usage" in gaps[0].text


def test_coverage_prompt_is_blind_and_shared_between_conditions() -> None:
    """カバレッジ判定プロンプトは出所・仮説を見せず、同一文面を使う。"""
    prompt = build_coverage_prompt("alpha query", ["candidate one", "candidate two"])

    assert "Rubric:" in prompt
    assert "alpha query" in prompt
    assert "1. candidate one" in prompt
    assert "2. candidate two" in prompt
    assert '{"covered": true, "reason": "short explanation"}' in prompt
    for hidden in ("qi_geo", "headings", "gsc", "H1", "hypothesis", "source:"):
        assert hidden not in prompt
    assert (
        h1_module.build_coverage_prompt("alpha query", ["candidate one", "candidate two"]) == prompt
    )


def test_validity_prompt_contains_gap_evidence_and_document() -> None:
    """妥当性判定プロンプトはギャップと根拠・本文を含む。"""
    diagnostics = {
        "ranking": {
            "ranked_gaps": [
                {
                    "rank": 1,
                    "score": 1.0,
                    "selected": True,
                    "gap": {
                        "concept": "Alpha topic usage",
                        "explanation": "e",
                        "rationale": "r",
                        "confidence": 0.5,
                        "anchor_id": "b0001",
                    },
                    "support_entities": ["Alpha topic"],
                    "support_blocks": ["b0001"],
                }
            ]
        },
        "expansion": {"terms": []},
    }
    gap = selected_gap_candidates(diagnostics)[0]

    prompt = build_validity_prompt(gap, "Document body text.")

    assert "Alpha topic usage" in prompt
    assert "Supporting entities: Alpha topic" in prompt
    assert "Document body text." in prompt
    assert '{"grounded": true, "reason": "short explanation"}' in prompt


def _coverage_record(
    query: str, source: str, condition: str, covered: bool | None, *, error: str | None = None
) -> dict[str, Any]:
    return {
        "type": "coverage",
        "query": query,
        "source": source,
        "condition": condition,
        "covered": covered,
        "error": error,
        "jaccard_max": 0.25,
    }


def test_build_summary_decision_thresholds_and_errors() -> None:
    """H1 判定は事前登録の閾値で決まり、判定不能はカバー無しとして扱う。"""
    specs = [
        h1_module.QuerySpec(query="q1", source="gsc", note="n"),
        h1_module.QuerySpec(query="q2", source="gsc", note="n"),
        h1_module.QuerySpec(query="q3", source="article", note="n"),
        h1_module.QuerySpec(query="q4", source="article", note="n"),
    ]
    records = [
        _coverage_record("q1", "gsc", CONDITION_QI_GEO, True),
        _coverage_record("q2", "gsc", CONDITION_QI_GEO, True),
        _coverage_record("q3", "article", CONDITION_QI_GEO, False),
        _coverage_record("q4", "article", CONDITION_QI_GEO, None, error="invalid_json"),
        _coverage_record("q1", "gsc", CONDITION_HEADINGS, False),
        _coverage_record("q2", "gsc", CONDITION_HEADINGS, True),
        _coverage_record("q3", "article", CONDITION_HEADINGS, False),
        _coverage_record("q4", "article", CONDITION_HEADINGS, False),
        _coverage_record("q1", "gsc", CONDITION_HEADINGS_SAME_COUNT, False),
        _coverage_record("q2", "gsc", CONDITION_HEADINGS_SAME_COUNT, True),
        _coverage_record("q3", "article", CONDITION_HEADINGS_SAME_COUNT, False),
        _coverage_record("q4", "article", CONDITION_HEADINGS_SAME_COUNT, False),
        {"type": "validity", "grounded": True},
        {"type": "validity", "grounded": False},
        {"type": "validity", "grounded": True},
    ]

    summary = build_summary(records, specs=specs, gap_count=4, expansion_term_count=2)

    assert summary["coverage"][CONDITION_QI_GEO]["covered"] == 2
    assert summary["coverage"][CONDITION_QI_GEO]["total"] == 4
    assert summary["coverage"][CONDITION_QI_GEO]["judge_errors"] == 1
    assert summary["coverage"][CONDITION_QI_GEO]["rate"] == pytest.approx(0.5)
    assert summary["coverage"][CONDITION_HEADINGS]["rate"] == pytest.approx(0.25)
    assert summary["coverage"][CONDITION_HEADINGS_SAME_COUNT]["rate"] == pytest.approx(0.25)
    assert summary["coverage_diff_pt"] == pytest.approx(25.0)
    assert summary["coverage_same_count_diff_pt"] == pytest.approx(25.0)
    assert summary["coverage_by_source"][CONDITION_QI_GEO]["gsc"]["covered"] == 2
    assert summary["validity"]["grounded"] == 2
    assert summary["validity"]["total"] == 4
    assert summary["validity"]["rate"] == pytest.approx(0.5)
    assert summary["criteria"] == {
        "coverage_ge_50pct": True,
        "improvement_ge_20pt": True,
        "validity_ge_70pct": False,
    }
    assert summary["supported"] is False
    assert summary["verdict"] == "not_supported"
    assert summary["manual_judgment"]["status"] == "pending"


def test_build_summary_same_count_baseline_is_reported_separately() -> None:
    """同数ベースラインとの差は別フィールドで報告し、事前登録の判定を変えない。"""
    specs = [
        h1_module.QuerySpec(query="q1", source="gsc", note="n"),
        h1_module.QuerySpec(query="q2", source="gsc", note="n"),
        h1_module.QuerySpec(query="q3", source="gsc", note="n"),
    ]
    records = [
        _coverage_record("q1", "gsc", CONDITION_QI_GEO, True),
        _coverage_record("q2", "gsc", CONDITION_QI_GEO, True),
        _coverage_record("q3", "gsc", CONDITION_QI_GEO, False),
        _coverage_record("q1", "gsc", CONDITION_HEADINGS, True),
        _coverage_record("q2", "gsc", CONDITION_HEADINGS, True),
        _coverage_record("q3", "gsc", CONDITION_HEADINGS, True),
        _coverage_record("q1", "gsc", CONDITION_HEADINGS_SAME_COUNT, False),
        _coverage_record("q2", "gsc", CONDITION_HEADINGS_SAME_COUNT, False),
        _coverage_record("q3", "gsc", CONDITION_HEADINGS_SAME_COUNT, True),
        {"type": "validity", "grounded": True},
        {"type": "validity", "grounded": True},
        {"type": "validity", "grounded": True},
    ]

    summary = build_summary(records, specs=specs, gap_count=3, expansion_term_count=0)

    assert summary["coverage"][CONDITION_QI_GEO]["rate"] == pytest.approx(2 / 3)
    assert summary["coverage"][CONDITION_HEADINGS]["rate"] == pytest.approx(1.0)
    assert summary["coverage"][CONDITION_HEADINGS_SAME_COUNT]["rate"] == pytest.approx(1 / 3)
    assert summary["coverage_diff_pt"] == pytest.approx(-100 / 3)
    assert summary["coverage_same_count_diff_pt"] == pytest.approx(100 / 3)
    # 事前登録の判定は全見出し比較（-33.3pt）のまま不支持。
    assert summary["criteria"]["improvement_ge_20pt"] is False
    assert summary["supported"] is False
    assert set(summary["coverage_by_source"]) == set(h1_module.CONDITIONS)
    assert set(summary["jaccard"]) == set(h1_module.CONDITIONS)


# --- end-to-end H1 run -----------------------------------------------------


def test_run_h1_end_to_end_optimizes_once_and_evaluates(tmp_path: Path) -> None:
    """記事を 1 回最適化し、診断・編集・H1 指標・判定を保存する。"""
    config_path = _write_config(tmp_path)
    llm = _ScriptedLLM()
    article = _article()

    outcome = run_h1(
        config_path,
        llm=llm,
        fetcher=lambda url: article,
        repo_root=tmp_path,
    )

    assert outcome.run_dir == tmp_path / "experiments" / outcome.run_id
    assert outcome.manifest_path.is_file()
    assert outcome.results_path.is_file()
    assert outcome.report_path.is_file()
    diagnostics_file = outcome.run_dir / "qi_geo" / "live-cbx_target_source_0.json"
    assert diagnostics_file.is_file()
    optimized_text = (outcome.run_dir / "optimized_document.txt").read_text(encoding="utf-8")
    assert optimized_text == EDIT_TEXT
    diagnostics = json.loads(diagnostics_file.read_text(encoding="utf-8"))
    assert diagnostics["llm_usage"]["call_count"] >= 4
    assert diagnostics["edits"]["attempts"]

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert "error" not in manifest
    assert manifest["target_article"]["sha256"] == article.sha256
    assert manifest["target_article"]["updated_at"] == "2026-12-20"
    assert manifest["target_article"]["body_chars"] == len(BODY)
    assert manifest["judge"]["model"] == JUDGE_MODEL
    assert manifest["judge"]["temperature"] == pytest.approx(0.0)
    assert manifest["optimizer"]["changed"] is True
    assert manifest["optimizer"]["edits"]["applied_count"] == 1
    assert manifest["optimizer"]["edits"]["discarded_count"] == 1
    assert manifest["optimizer"]["edits"]["discard_reason_counts"] == {"anchor_already_edited": 1}
    assert manifest["candidates"]["qi_geo"][0]["concept"] == "Alpha topic usage"
    assert len(manifest["candidates"]["baseline"]) == 3
    assert len(manifest["candidates"]["baseline_same_count"]) == len(
        manifest["candidates"]["qi_geo"]
    )
    assert [entry["text"] for entry in manifest["candidates"]["baseline_same_count"]] == [
        "Synthetic heading",
        "Other heading",
    ]
    assert manifest["budget"]["enforced"] is True
    assert manifest["budget"]["projected_cost_usd"] > 0.0
    assert manifest["budget"]["projected_cost_usd"] < manifest["budget"]["budget_usd"]
    assert manifest["cost_usd"] > 0.0
    assert manifest["provider_calls"] == len(llm.calls)
    assert manifest["usage_total"] == {
        "prompt_tokens": 10 * len(llm.calls),
        "completion_tokens": 5 * len(llm.calls),
        "total_tokens": 15 * len(llm.calls),
    }
    h1 = manifest["h1"]
    assert h1["coverage"][CONDITION_QI_GEO]["covered"] == 2
    assert h1["coverage"][CONDITION_QI_GEO]["total"] == 3
    assert h1["coverage"][CONDITION_HEADINGS]["covered"] == 0
    assert h1["coverage"][CONDITION_HEADINGS_SAME_COUNT]["covered"] == 0
    assert h1["coverage"][CONDITION_HEADINGS_SAME_COUNT]["total"] == 3
    assert h1["coverage_diff_pt"] == pytest.approx(200.0 / 3.0)
    assert h1["coverage_same_count_diff_pt"] == pytest.approx(200.0 / 3.0)
    assert h1["coverage_by_source"][CONDITION_QI_GEO]["gsc"] == {
        "total": 2,
        "covered": 2,
        "valid_judgments": 2,
        "judge_errors": 0,
        "rate": 1.0,
        "valid_rate": 1.0,
    }
    assert h1["coverage_by_source"][CONDITION_QI_GEO]["article"]["covered"] == 0
    assert h1["validity"]["grounded"] == 2
    assert h1["validity"]["total"] == 2
    assert h1["validity"]["rate"] == pytest.approx(1.0)
    assert h1["supported"] is True
    assert h1["verdict"] == "supported"
    assert manifest["manual_judgment"]["status"] == "pending"

    records = _read_records(outcome.results_path)
    types = [record["type"] for record in records]
    assert types[0] == "target_article"
    assert types[1] == "optimizer"
    assert types.count("coverage") == 9
    assert types.count("validity") == 2
    assert types[-1] == "summary"
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "QI-GEO H1 パイロットレポート" in report
    assert "支持 (supported)" in report
    assert "人手判定: pending" in report
    assert "| ギャップ妥当性 | 2/2 (100.0%) | ok |" in report
    assert "同数ベースライン" in report
    assert "`headings_same_count`" in report


def test_run_h1_applies_approved_review_file_to_saved_document(tmp_path: Path) -> None:
    """review_file の approve を適用後の文書を optimized_document.txt に保存する。"""
    blocks = extract_blocks(REVIEW_BODY).blocks
    assert len(blocks) == 2
    review_path = _write_review_file(tmp_path, blocks[1], REVIEW_ADDITION)
    config_path = _write_config(tmp_path, overrides={"review_file": str(review_path)})

    outcome = run_h1(
        config_path,
        llm=_ScriptedLLM(),
        fetcher=lambda url: _article(REVIEW_BODY),
        repo_root=tmp_path,
    )

    optimizer_output = append_addition(blocks[0].text, EDIT_ADDITION) + blocks[1].text
    expected = append_addition(blocks[0].text, EDIT_ADDITION) + append_addition(
        blocks[1].text, REVIEW_ADDITION
    )
    saved = (outcome.run_dir / "optimized_document.txt").read_text(encoding="utf-8")
    assert saved == expected
    assert REVIEW_ADDITION in saved

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    review = manifest["review"]
    assert review["applied"] is True
    assert review["review_file"] == str(review_path)
    assert review["review_file_sha256"] == sha256_file(review_path)
    assert review["counts"]["approved_applied"] == 1
    assert review["decision_counts"]["approve_applied"] == 1
    optimizer = manifest["optimizer"]
    assert optimizer["optimized_sha256"] == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert optimizer["optimizer_output_chars"] == len(optimizer_output)
    assert optimizer["review"]["counts"]["approved_applied"] == 1

    diagnostics_path = outcome.run_dir / "qi_geo" / "live-cbx_target_source_0.json"
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    assert diagnostics["review_applied"]["counts"]["approved_applied"] == 1
    assert diagnostics["edits"]["attempts"]

    report = outcome.report_path.read_text(encoding="utf-8")
    assert "承認済み編集 (review_file)" in report
    assert "適用 1 件" in report


def test_run_h1_review_source_id_mismatch_raises(tmp_path: Path) -> None:
    blocks = extract_blocks(REVIEW_BODY).blocks
    review_path = _write_review_file(
        tmp_path, blocks[1], REVIEW_ADDITION, source_id="other:source:0"
    )
    config_path = _write_config(tmp_path, overrides={"review_file": str(review_path)})

    with pytest.raises(ReviewError, match="does not match the target document source_id"):
        run_h1(
            config_path,
            llm=_ScriptedLLM(),
            fetcher=lambda url: _article(REVIEW_BODY),
            repo_root=tmp_path,
        )


def test_run_h1_review_anchor_mismatch_raises(tmp_path: Path) -> None:
    blocks = extract_blocks(REVIEW_BODY).blocks
    review_path = _write_review_file(tmp_path, blocks[1], REVIEW_ADDITION, anchor_id="b9999")
    config_path = _write_config(tmp_path, overrides={"review_file": str(review_path)})

    with pytest.raises(ReviewError, match="is not in the diagnostics blocks"):
        run_h1(
            config_path,
            llm=_ScriptedLLM(),
            fetcher=lambda url: _article(REVIEW_BODY),
            repo_root=tmp_path,
        )


def test_run_h1_never_passes_evaluation_queries_to_optimizer(tmp_path: Path) -> None:
    """評価クエリは最適化に渡らず、プロンプトにも現れない。"""
    config_path = _write_config(tmp_path)
    llm = _ScriptedLLM()

    run_h1(config_path, llm=llm, fetcher=lambda url: _article(), repo_root=tmp_path)

    judge_systems = {COVERAGE_SYSTEM_PROMPT, VALIDITY_SYSTEM_PROMPT}
    optimizer_calls = [call for call in llm.calls if call["system"] not in judge_systems]
    judge_calls = [call for call in llm.calls if call["system"] in judge_systems]
    assert optimizer_calls
    assert judge_calls
    queries = ("alpha topic usage", "alpha topic safety", "gamma query")
    for call in optimizer_calls:
        for query in queries:
            assert query not in call["prompt"]
    last_optimizer_index = max(
        index for index, call in enumerate(llm.calls) if call["system"] not in judge_systems
    )
    first_judge_index = min(
        index for index, call in enumerate(llm.calls) if call["system"] in judge_systems
    )
    assert first_judge_index > last_optimizer_index
    coverage_calls = [call for call in judge_calls if call["system"] == COVERAGE_SYSTEM_PROMPT]
    assert len(coverage_calls) == 9
    for call in coverage_calls:
        assert "gsc" not in call["prompt"]
        assert "qi_geo" not in call["prompt"]
        assert "H1" not in call["prompt"]


def test_run_h1_aborts_before_llm_calls_when_projection_exceeds_budget(tmp_path: Path) -> None:
    """事前見積もりが上限を超える場合は LLM を呼ばずに中止し manifest に残す。"""
    config_path = _write_config(tmp_path, budget_usd=0.000001)
    llm = _ScriptedLLM()
    llm.fail_if_called = True

    with pytest.raises(h1_module.BudgetExceededError, match="projected cost"):
        run_h1(config_path, llm=llm, fetcher=lambda url: _article(), repo_root=tmp_path)

    assert llm.calls == []
    run_dirs = list((tmp_path / "experiments").iterdir())
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["error"].startswith("BudgetExceededError: projected cost")
    assert manifest["budget"]["projected_cost_usd"] > manifest["budget"]["budget_usd"]
    records = _read_records(run_dirs[0] / "results.jsonl")
    assert [record["type"] for record in records] == ["target_article"]


def test_run_h1_paraphrase_query_set_reports_source_breakdown(tmp_path: Path) -> None:
    """言い換えクエリセットでは source 内訳が paraphrase として記録・報告される。"""
    config_path = _write_config(
        tmp_path, overrides={"queries_path": str(_write_paraphrase_queries(tmp_path))}
    )
    llm = _ScriptedLLM()

    outcome = run_h1(
        config_path,
        llm=llm,
        fetcher=lambda url: _article(),
        repo_root=tmp_path,
    )

    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    h1 = manifest["h1"]
    assert manifest["query_sources"] == {"paraphrase": 3}
    assert manifest["queries_path"] == str(tmp_path / "paraphrase_queries.yaml")
    for condition in (CONDITION_QI_GEO, CONDITION_HEADINGS, CONDITION_HEADINGS_SAME_COUNT):
        assert set(h1["coverage_by_source"][condition]) == {"paraphrase"}
        assert h1["coverage_by_source"][condition]["paraphrase"]["total"] == 3
    assert h1["coverage_by_source"][CONDITION_QI_GEO]["paraphrase"]["covered"] == 2
    records = [
        record for record in _read_records(outcome.results_path) if record["type"] == "coverage"
    ]
    assert len(records) == 9
    assert {record["source"] for record in records} == {"paraphrase"}
    assert any(
        "言い換えクエリは主クエリと記事の見出し・本文だけから作成者が手作り" in item
        for item in manifest["limitations"]
    )
    assert any("評価クエリは 3 本（paraphrase 3）" in item for item in manifest["limitations"])
    report = outcome.report_path.read_text(encoding="utf-8")
    assert "| クエリセット |" in report
    assert "paraphrase_queries.yaml" in report
    assert "| `qi_geo` | paraphrase | 2/3 |" in report
    assert "| `headings` | paraphrase | 0/3 |" in report


def test_run_h1_judge_retry_and_invalid_verdict(tmp_path: Path) -> None:
    """判定 JSON が不正なら 1 回再試行し、失敗は判定不能として記録する。"""

    class _RetryLLM(_ScriptedLLM):
        def __init__(self) -> None:
            super().__init__()
            self.judge_calls = 0

        def _respond(self, prompt: str, system: str | None) -> str:
            if system in {COVERAGE_SYSTEM_PROMPT, VALIDITY_SYSTEM_PROMPT}:
                self.judge_calls += 1
                if self.judge_calls == 1:
                    return "not json"
                if self.judge_calls == 2:
                    return json.dumps({"covered": True, "reason": "ok"})
                if self.judge_calls in (3, 4):
                    return "still invalid"
                return json.dumps({"covered": True, "grounded": True, "reason": "ok"})
            return super()._respond(prompt, system)

    config_path = _write_config(tmp_path)
    llm = _RetryLLM()

    outcome = run_h1(config_path, llm=llm, fetcher=lambda url: _article(), repo_root=tmp_path)

    records = _read_records(outcome.results_path)
    by_condition = {
        (record["query"], record["condition"]): record
        for record in records
        if record["type"] == "coverage"
    }
    # Query 1 qi_geo: first response invalid, retry returns covered=true.
    assert by_condition[("alpha topic usage", CONDITION_QI_GEO)]["covered"] is True
    assert by_condition[("alpha topic usage", CONDITION_QI_GEO)]["judge_attempts"] == 2
    # Query 1 headings: two invalid responses -> covered=None with error recorded.
    headings = by_condition[("alpha topic usage", CONDITION_HEADINGS)]
    assert headings["covered"] is None
    assert headings["judge_attempts"] == 2
    assert headings["error"] is not None
    h1 = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))["h1"]
    assert h1["coverage"][CONDITION_HEADINGS]["judge_errors"] >= 1


def test_summarize_edits_reports_review_required_attempts() -> None:
    """編集概要は試行ごとの review_required も集計する。"""
    diagnostics = {
        "edits": {
            "attempts": [
                {"status": "discarded", "reason": "invalid_json", "review_required": True},
                {"status": "applied", "reason": None, "review_required": False},
            ],
            "edited_anchor_ids": ["b0001"],
            "review_required_anchor_ids": [],
            "has_valid_edits": True,
        }
    }

    summary = h1_module.summarize_edits(diagnostics)

    assert summary["attempt_count"] == 2
    assert summary["applied_count"] == 1
    assert summary["discarded_count"] == 1
    assert summary["discard_reason_counts"] == {"invalid_json": 1}
    assert summary["review_required_attempt_count"] == 1
    assert summary["edited_anchor_ids"] == ["b0001"]


def test_h1_report_and_summary_without_gaps(tmp_path: Path) -> None:
    """ギャップが 0 件でもレポートと summary を生成できる。"""
    manifest = {
        "run_id": "run",
        "target_article": {},
        "optimizer": {},
        "h1": build_summary(
            [
                {"type": "validity", "grounded": True},
                {"type": "validity", "grounded": False},
            ],
            specs=[],
            gap_count=2,
            expansion_term_count=0,
        ),
        "budget": {},
        "judge": {},
        "candidates": {"baseline": []},
        "limitations": [],
        "manual_judgment": {},
    }

    report = build_report(manifest)

    assert "不支持 (not_supported)" in report
    assert "| ギャップ妥当性 | 1/2 (50.0%) | NG |" in report
    assert "0/0" in report


# --- CLI -------------------------------------------------------------------


def test_cli_dry_run_does_not_call_api_or_create_experiments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run は設定とクエリを検証し、API を呼ばず成果物も作らない。"""
    config_path = _write_config(tmp_path)

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("dry-run must not create clients or fetch pages")

    monkeypatch.setattr(h1_module, "OpenAICompatibleClient", fail)
    monkeypatch.setattr(h1_module, "fetch_article", fail)

    returncode = main(["--config", str(config_path), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert f"model={MODEL}" in output
    assert f"judge_model={JUDGE_MODEL}" in output
    assert "queries=3" in output
    assert "qi_geo_max_gaps=2" in output
    assert "qi_geo_max_edits=3" in output
    assert "review_file=(none)" in output
    assert "budget_usd=10" in output
    assert not (tmp_path / "experiments").exists()


def test_cli_missing_config_reports_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    returncode = main(["--config", str(tmp_path / "missing.yaml")])

    captured = capsys.readouterr()
    assert returncode == 1
    assert "h1 runner error" in captured.err


def test_cli_dry_run_queries_override_switches_to_committed_paraphrases(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--queries で既定の主クエリセットから言い換えセットへ切り替えられる。"""
    returncode = main(
        [
            "--config",
            str(H1_CONFIG_PATH),
            "--queries",
            "configs/live-cbx-paraphrases.yaml",
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert returncode == 0
    assert "dry_run=true" in output
    assert "queries_path=configs/live-cbx-paraphrases.yaml" in output
    assert "queries=17" in output


def test_cli_dry_run_queries_override_uses_synthetic_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--queries は設定の queries_path を上書きし、他の設定は保つ。"""
    config_path = _write_config(tmp_path)
    paraphrase_path = _write_paraphrase_queries(tmp_path)

    returncode = main(
        ["--config", str(config_path), "--queries", str(paraphrase_path), "--dry-run"]
    )

    output = capsys.readouterr().out
    assert returncode == 0
    assert f"queries_path={paraphrase_path}" in output
    assert "queries=3" in output
    assert f"model={MODEL}" in output
    assert not (tmp_path / "experiments").exists()


def test_cli_dry_run_reports_review_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run は review_file の指定を表示する（API は呼ばない）。"""
    review_path = tmp_path / "qi_geo_review.yaml"
    config_path = _write_config(tmp_path, overrides={"review_file": str(review_path)})

    returncode = main(["--config", str(config_path), "--dry-run"])

    output = capsys.readouterr().out
    assert returncode == 0
    assert f"review_file={review_path}" in output
    assert not (tmp_path / "experiments").exists()
