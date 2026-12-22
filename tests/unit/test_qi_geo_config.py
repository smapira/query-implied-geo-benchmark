"""Tests for QiGeoConfig defaults and validation (issue #8)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from qigeo.optimizers import QiGeoConfig
from qigeo.optimizers.qi_geo import QiGeoConfigError, load_config, parse_config


def test_default_config_matches_protocol_table() -> None:
    """既定値が protocol §9.3 の表と一致する。"""
    config = QiGeoConfig()

    assert config.chunk_chars == 8000
    assert config.chunk_overlap_chars == 500
    assert config.max_expansion_terms == 20
    assert config.max_intents == 5
    assert config.max_gaps == 5
    assert config.max_edits == 5
    assert config.max_tokens_per_call == 1024
    assert config.kg_vocabulary_path is None
    assert config.preserve_numbers is True
    assert config.preserve_citations is True
    assert config.require_claim_check is True


def test_parse_config_applies_defaults_and_overrides() -> None:
    """最小マッピングは既定値、指定キーは上書きされる。"""
    assert parse_config({}) == QiGeoConfig()

    config = parse_config(
        {
            "chunk_chars": 4000,
            "chunk_overlap_chars": 100,
            "max_expansion_terms": 7,
            "max_intents": 3,
            "max_gaps": 3,
            "max_edits": 2,
            "max_tokens_per_call": 512,
            "kg_vocabulary_path": "configs/kg.yaml",
            "preserve_numbers": False,
            "preserve_citations": False,
            "require_claim_check": False,
        }
    )

    assert config.chunk_chars == 4000
    assert config.chunk_overlap_chars == 100
    assert config.max_expansion_terms == 7
    assert config.max_intents == 3
    assert config.max_gaps == 3
    assert config.max_edits == 2
    assert config.max_tokens_per_call == 512
    assert config.kg_vocabulary_path == "configs/kg.yaml"
    assert config.preserve_numbers is False
    assert config.preserve_citations is False
    assert config.require_claim_check is False
    assert QiGeoConfig.from_mapping({"chunk_chars": 4000}) == QiGeoConfig(chunk_chars=4000)


def test_config_to_dict_is_json_compatible_round_trip() -> None:
    """to_dict は全キーを返し、そこから同じ設定を再構築できる。"""
    config = QiGeoConfig(chunk_chars=1200, chunk_overlap_chars=24, require_claim_check=False)

    data = config.to_dict()

    assert set(data) == set(QiGeoConfig.__dataclass_fields__)
    assert data["chunk_chars"] == 1200
    assert data["chunk_overlap_chars"] == 24
    assert data["require_claim_check"] is False
    assert parse_config(data) == config


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        "chunk_chars: 10",
        {"unknown": 1},
        {"diagnostics_dir": "experiments/diag"},
        {"chunk_chars": "8000"},
        {"chunk_chars": True},
        {"chunk_chars": 0},
        {"chunk_chars": -1},
        {"chunk_overlap_chars": -1},
        {"chunk_chars": 100, "chunk_overlap_chars": 100},
        {"chunk_chars": 100, "chunk_overlap_chars": 101},
        {"max_expansion_terms": 0},
        {"max_intents": 0},
        {"max_intents": "5"},
        {"max_gaps": 0},
        {"max_edits": 0},
        {"max_tokens_per_call": 0},
        {"max_tokens_per_call": True},
        {"kg_vocabulary_path": ""},
        {"kg_vocabulary_path": 123},
        {"preserve_numbers": 1},
        {"preserve_numbers": "true"},
        {"preserve_citations": 0},
        {"require_claim_check": "yes"},
    ],
)
def test_invalid_config_raises_config_error(data: Any) -> None:
    """未知キー・型不正・範囲不正は QiGeoConfigError（ValueError）になる。"""
    with pytest.raises(QiGeoConfigError):
        parse_config(data)


def test_unknown_key_error_lists_key_name() -> None:
    """未知キーエラーはキー名を含む。"""
    with pytest.raises(QiGeoConfigError, match="unknown key.*mystery"):
        parse_config({"chunk_chars": 100, "mystery": 1})


def test_direct_construction_validates_types_and_ranges() -> None:
    """QiGeoConfig の直接構築でも同じ検証がかかる。"""
    with pytest.raises(QiGeoConfigError, match="chunk_chars"):
        QiGeoConfig(chunk_chars=0)
    with pytest.raises(QiGeoConfigError, match="preserve_numbers"):
        QiGeoConfig(preserve_numbers="true")  # type: ignore[arg-type]
    with pytest.raises(QiGeoConfigError, match="chunk_overlap_chars"):
        QiGeoConfig(chunk_chars=100, chunk_overlap_chars=100)


def test_load_config_reads_yaml_mapping(tmp_path: Path) -> None:
    """load_config は YAML ファイルから設定を読み込む。"""
    path = tmp_path / "qi_geo.yaml"
    path.write_text("chunk_chars: 200\nchunk_overlap_chars: 20\nmax_gaps: 2\n", encoding="utf-8")

    config = load_config(path)

    assert config.chunk_chars == 200
    assert config.chunk_overlap_chars == 20
    assert config.max_gaps == 2


def test_load_config_rejects_broken_yaml(tmp_path: Path) -> None:
    """壊れた YAML は QiGeoConfigError になる。"""
    path = tmp_path / "broken.yaml"
    path.write_text("chunk_chars: [unclosed\n", encoding="utf-8")

    with pytest.raises(QiGeoConfigError, match="invalid YAML"):
        load_config(path)


def test_optimizer_rejects_non_config_argument() -> None:
    """QiGeoOptimizer の config は QiGeoConfig / mapping / None のみ受け付ける。"""
    from qigeo.optimizers import QiGeoOptimizer

    with pytest.raises(TypeError, match="QiGeoConfig"):
        QiGeoOptimizer(config=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="diagnostics_dir"):
        QiGeoOptimizer(diagnostics_dir="  ")
