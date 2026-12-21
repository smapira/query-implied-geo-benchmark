"""Tests for runner configuration parsing and LLM client construction (E17).

Every test runs offline with sockets blocked.
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
import yaml

from benchmarks.datasets.geobench import DEFAULT_REVISION
from benchmarks.runner import (
    ConfigError,
    RunnerConfig,
    apply_overrides,
    create_llm_client,
    load_config,
    parse_config,
    resolve_cache_path,
)
from qigeo.llm import (
    CachedLLMClient,
    FakeLLMClient,
    MissingApiKeyError,
    OpenAICompatibleClient,
)
from qigeo.optimizers import list_optimizers
from qigeo.optimizers.qi_geo import QiGeoConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = REPO_ROOT / "configs" / "default.yaml"
GEOBENCH_QI_GEO_CONFIG_PATH = REPO_ROOT / "configs" / "geobench-qi-geo.yaml"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def test_default_config_file_loads_with_required_sections() -> None:
    """configs/default.yaml が読み込め、必須項目が揃っている。"""
    raw = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    for key in (
        "dataset",
        "model",
        "temperature",
        "n",
        "max_tokens",
        "optimizers",
        "cache",
        "subjective",
        "experiments_dir",
    ):
        assert key in raw
    assert set(raw["dataset"]) >= {"split", "revision", "limit", "seed"}
    assert raw["subjective"]["enabled"] is False

    config = load_config(DEFAULT_CONFIG_PATH)

    assert isinstance(config, RunnerConfig)
    assert config.dataset.split == "test"
    assert config.dataset.revision == DEFAULT_REVISION
    assert isinstance(config.dataset.limit, int) or config.dataset.limit is None
    assert isinstance(config.dataset.seed, int) or config.dataset.seed is None
    assert config.model
    assert config.n >= 1
    assert config.max_tokens >= 1
    assert "identity" in config.optimizers
    assert "original_geo_statistics_addition" in config.optimizers
    assert config.subjective.enabled is False
    assert config.experiments_dir == "experiments"
    assert config.llm.provider in {"fake", "openai_compatible"}


def test_minimal_config_applies_documented_defaults() -> None:
    """最小設定では既定値（fake LLM、identity、experiments 等）が入る。"""
    config = parse_config({"model": "minimal-model"})

    assert config.dataset.split == "test"
    assert config.dataset.revision == DEFAULT_REVISION
    assert config.dataset.limit is None
    assert config.dataset.seed is None
    assert config.model == "minimal-model"
    assert config.temperature == pytest.approx(0.7)
    assert config.n == 5
    assert config.max_tokens == 1024
    assert config.optimizers == ("identity",)
    assert config.llm.provider == "fake"
    assert config.llm.base_url is None
    assert config.llm.timeout_sec == pytest.approx(120.0)
    assert config.llm.max_attempts == 3
    assert config.llm.max_tokens_param == "auto"
    assert config.metrics.objective_mode == "paper"
    assert config.metrics.pos_index_base == 0
    assert config.metrics.word_count_definition == "all_tokens"
    assert config.subjective.enabled is False
    assert config.cache.enabled is True
    assert config.cache.path is None
    assert config.pricing_path == "configs/pricing.yaml"
    assert config.experiments_dir == "experiments"
    assert config.qi_geo.config.chunk_chars == 8000
    assert config.qi_geo.config.max_gaps == 5
    assert config.qi_geo.diagnostics is True


def test_config_round_trips_to_json_compatible_dict() -> None:
    """to_dict は JSON シリアライズ可能な実効設定を返す。"""
    config = parse_config(
        {
            "dataset": {"limit": 2, "seed": 9},
            "model": "m",
            "optimizers": ["identity", "generic_llm"],
            "cache": {"enabled": False, "path": "cache.jsonl"},
            "experiments_dir": "tmp/exp",
        }
    )

    data = config.to_dict()

    assert data["dataset"] == {
        "split": "test",
        "revision": DEFAULT_REVISION,
        "limit": 2,
        "seed": 9,
    }
    assert data["optimizers"] == ["identity", "generic_llm"]
    assert data["cache"] == {"enabled": False, "path": "cache.jsonl"}
    assert data["experiments_dir"] == "tmp/exp"
    assert data["qi_geo"]["max_gaps"] == 5
    assert data["qi_geo"]["diagnostics"] is True


def test_config_parses_qi_geo_section() -> None:
    """qi_geo セクションは QiGeoConfig と diagnostics に変換される。"""
    config = parse_config(
        {
            "model": "m",
            "optimizers": ["identity", "qi_geo"],
            "qi_geo": {
                "chunk_chars": 4000,
                "chunk_overlap_chars": 100,
                "max_expansion_terms": 10,
                "max_gaps": 3,
                "max_edits": 2,
                "max_tokens_per_call": 512,
                "kg_vocabulary_path": "vocab.yaml",
                "preserve_numbers": False,
                "preserve_citations": False,
                "require_claim_check": False,
                "diagnostics": False,
            },
        }
    )

    assert config.optimizers == ("identity", "qi_geo")
    assert config.qi_geo.config.chunk_chars == 4000
    assert config.qi_geo.config.max_gaps == 3
    assert config.qi_geo.config.kg_vocabulary_path == "vocab.yaml"
    assert config.qi_geo.config.preserve_numbers is False
    assert config.qi_geo.diagnostics is False
    data = config.to_dict()
    assert data["qi_geo"]["diagnostics"] is False
    assert data["qi_geo"]["max_edits"] == 2


def test_config_parses_max_tokens_param() -> None:
    """llm.max_tokens_param は auto / max_completion_tokens / max_tokens を受け付ける。"""
    for value in ("auto", "max_completion_tokens", "max_tokens"):
        config = parse_config(
            {
                "model": "m",
                "llm": {"provider": "openai_compatible", "max_tokens_param": value},
            }
        )
        assert config.llm.max_tokens_param == value
        assert config.to_dict()["llm"]["max_tokens_param"] == value


def test_create_llm_client_passes_max_tokens_param(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """create_llm_client は設定の max_tokens_param をクライアントに渡す。"""
    captured: dict[str, Any] = {}

    class FakeOpenAICompatibleClient:
        provider = "openai_compatible"

        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("benchmarks.runner.OpenAICompatibleClient", FakeOpenAICompatibleClient)
    config = parse_config(
        {
            "model": "m",
            "llm": {"provider": "openai_compatible", "max_tokens_param": "max_tokens"},
            "cache": {"enabled": False},
        }
    )

    create_llm_client(config)

    assert captured["max_tokens_param"] == "max_tokens"


def test_resolve_cache_path_derives_from_experiments_dir() -> None:
    """cache.path=null は <experiments_dir>/.cache/llm_cache.jsonl になる。"""
    default_cache = parse_config({"model": "m", "experiments_dir": "my-exp"})
    assert resolve_cache_path(default_cache) == Path("my-exp/.cache/llm_cache.jsonl")

    explicit = parse_config(
        {"model": "m", "cache": {"enabled": True, "path": "custom/cache.jsonl"}}
    )
    assert resolve_cache_path(explicit) == Path("custom/cache.jsonl")

    disabled = parse_config({"model": "m", "cache": {"enabled": False}})
    assert resolve_cache_path(disabled) is None


def test_create_llm_client_selects_provider_and_cache(tmp_path: Path) -> None:
    """provider に応じて Fake / OpenAICompatible を作り、設定時にキャッシュで包む。"""
    fake_config = parse_config({"model": "m", "cache": {"enabled": False}})
    assert isinstance(create_llm_client(fake_config), FakeLLMClient)

    cached_config = parse_config({"model": "m", "experiments_dir": str(tmp_path / "exp")})
    cached = create_llm_client(cached_config)
    assert isinstance(cached, CachedLLMClient)
    assert cached.provider == "fake"

    override = FakeLLMClient()
    uncached_override = parse_config({"model": "m", "cache": {"enabled": False}})
    assert create_llm_client(uncached_override, override=override) is override


def test_create_llm_client_openai_provider_requires_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """openai_compatible は OPENAI_API_KEY 未設定で MissingApiKeyError、設定時は成功する。"""
    config = parse_config(
        {
            "model": "m",
            "llm": {"provider": "openai_compatible"},
            "cache": {"enabled": False},
        }
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(MissingApiKeyError, match="OPENAI_API_KEY"):
        create_llm_client(config)

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    client = create_llm_client(config)
    assert isinstance(client, OpenAICompatibleClient)


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"model": ""},
        {"model": "m", "unknown": 1},
        {"model": "m", "dataset": {"unknown": 1}},
        {"model": "m", "dataset": {"limit": -1}},
        {"model": "m", "dataset": {"split": ""}},
        {"model": "m", "llm": {"provider": "other"}},
        {"model": "m", "llm": {"timeout_sec": 0}},
        {"model": "m", "llm": {"max_attempts": 0}},
        {"model": "m", "llm": {"max_tokens_param": "other"}},
        {"model": "m", "llm": {"max_tokens_param": ""}},
        {"model": "m", "temperature": -0.1},
        {"model": "m", "n": 0},
        {"model": "m", "n": True},
        {"model": "m", "max_tokens": 0},
        {"model": "m", "optimizers": []},
        {"model": "m", "optimizers": "identity"},
        {"model": "m", "optimizers": ["identity", "identity"]},
        {"model": "m", "optimizers": ["not_registered"]},
        {"model": "m", "metrics": {"objective_mode": "other"}},
        {"model": "m", "metrics": {"pos_index_base": 2}},
        {"model": "m", "metrics": {"word_count_definition": "other"}},
        {"model": "m", "subjective": {"enabled": "false"}},
        {"model": "m", "subjective": {"scoring": "other"}},
        {"model": "m", "subjective": {"max_items": 0}},
        {"model": "m", "subjective": {"max_items": "5"}},
        {"model": "m", "subjective": {"max_items": True}},
        {"model": "m", "budget_usd": 0},
        {"model": "m", "budget_usd": -1},
        {"model": "m", "budget_usd": "15"},
        {"model": "m", "budget_usd": True},
        {"model": "m", "cache": {"enabled": "yes"}},
        {"model": "m", "cache": {"path": ""}},
        {"model": "m", "pricing_path": ""},
        {"model": "m", "experiments_dir": ""},
        {"model": "m", "qi_geo": "x"},
        {"model": "m", "qi_geo": {"unknown": 1}},
        {"model": "m", "qi_geo": {"chunk_chars": 0}},
        {"model": "m", "qi_geo": {"chunk_overlap_chars": 8000}},
        {"model": "m", "qi_geo": {"diagnostics": "yes"}},
        {"model": "m", "qi_geo": {"preserve_numbers": "true"}},
    ],
)
def test_invalid_config_raises_config_error(data: Any) -> None:
    """不正な設定は ConfigError（ValueError サブクラス）になる。"""
    with pytest.raises(ConfigError):
        parse_config(data)


def test_subjective_enabled_and_max_items_parse() -> None:
    """subjective.enabled=true と max_items が検証・保持される。"""
    config = parse_config(
        {
            "model": "m",
            "subjective": {"enabled": True, "scoring": "parse", "max_items": 5},
        }
    )

    assert config.subjective.enabled is True
    assert config.subjective.scoring == "parse"
    assert config.subjective.max_items == 5
    assert config.to_dict()["subjective"] == {
        "enabled": True,
        "scoring": "parse",
        "max_items": 5,
    }

    default = parse_config({"model": "m", "subjective": {"enabled": True}})
    assert default.subjective.max_items is None


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"model": "m"}, None),
        ({"model": "m", "budget_usd": None}, None),
        ({"model": "m", "budget_usd": 15}, 15.0),
        ({"model": "m", "budget_usd": 0.5}, 0.5),
    ],
)
def test_budget_usd_parses_optional_limit(data: dict[str, Any], expected: float | None) -> None:
    """budget_usd は省略・null・正数を受け付け、実効値に保持する。"""
    config = parse_config(data)

    assert config.budget_usd == expected
    assert config.to_dict()["budget_usd"] == expected


def test_geobench_qi_geo_config_matches_issue_requirements() -> None:
    """configs/geobench-qi-geo.yaml が issue #33 の条件を満たす。"""
    config = load_config(GEOBENCH_QI_GEO_CONFIG_PATH)

    assert config.dataset.split == "test"
    assert config.dataset.revision == DEFAULT_REVISION
    assert config.dataset.limit == 30
    assert config.dataset.seed == 42
    assert config.llm.provider == "openai_compatible"
    assert config.model == "gpt-5.4-mini"
    assert config.temperature == pytest.approx(0.7)
    assert config.n == 3
    assert config.max_tokens == 1024
    assert len(config.optimizers) == 12
    assert set(config.optimizers) == set(list_optimizers())
    assert config.optimizers[0] == "identity"
    assert "qi_geo" in config.optimizers
    assert config.metrics.objective_mode == "paper"
    assert config.metrics.pos_index_base == 0
    assert config.metrics.word_count_definition == "all_tokens"
    assert config.subjective.enabled is True
    assert config.subjective.scoring == "parse"
    assert config.subjective.max_items == 5
    assert config.budget_usd == pytest.approx(15.0)
    assert config.qi_geo.config == QiGeoConfig()
    assert config.qi_geo.diagnostics is True
    assert config.cache.enabled is True
    assert config.cache.path is None
    assert config.pricing_path == "configs/pricing.yaml"
    assert config.experiments_dir == "experiments"


def test_apply_overrides_limit_and_experiments_dir() -> None:
    """CLI 上書きは dataset.limit と experiments_dir だけを変える。"""
    base = parse_config({"model": "m", "dataset": {"limit": 30}})

    overridden = apply_overrides(
        base,
        limit=2,
        experiments_dir="/tmp/geobench-pilot",
    )

    assert base.dataset.limit == 30
    assert base.experiments_dir == "experiments"
    assert overridden.dataset.limit == 2
    assert overridden.experiments_dir == "/tmp/geobench-pilot"
    assert overridden.model == "m"
    assert apply_overrides(base) == base

    with pytest.raises(ConfigError, match="dataset.limit"):
        apply_overrides(base, limit=-1)
    with pytest.raises(ConfigError, match="experiments_dir"):
        apply_overrides(base, experiments_dir="")


def test_load_config_invalid_yaml_raises_config_error(tmp_path: Path) -> None:
    """壊れた YAML は ConfigError になる。"""
    path = tmp_path / "broken.yaml"
    path.write_text("model: [unclosed\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(path)


def test_load_config_non_mapping_yaml_raises_config_error(tmp_path: Path) -> None:
    """YAML がマッピングでない場合は ConfigError。"""
    path = tmp_path / "list.yaml"
    path.write_text("- item\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="mapping"):
        load_config(path)
