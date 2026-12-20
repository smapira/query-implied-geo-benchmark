"""Tests for execution cost calculation and pricing YAML (T4-7).

Every test runs offline with sockets blocked. Pricing files are written under
``tmp_path``; the repository ``configs/pricing.yaml`` is tested read-only.
"""

from __future__ import annotations

import socket
import warnings
from pathlib import Path
from typing import Any

import pytest

from benchmarks.metrics import (
    DEFAULT_PRICING_PATH,
    ModelPricing,
    PricingTable,
    execution_cost,
    load_pricing,
)
from qigeo.llm import FakeLLMClient, Usage


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _write_pricing(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "pricing.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_pricing_from_file(tmp_path: Path) -> None:
    """models 配下の prompt/completion 単価を読み込む。"""
    path = _write_pricing(
        tmp_path,
        "models:\n"
        "  priced-model:\n"
        "    prompt_per_million: 0.15\n"
        "    completion_per_million: 0.60\n",
    )

    table = load_pricing(path)

    assert isinstance(table, PricingTable)
    assert table.lookup("priced-model") == ModelPricing(0.15, 0.60)
    assert table.lookup("other-model") is None


def test_load_pricing_empty_models_returns_empty_table(tmp_path: Path) -> None:
    """空の models テーブルは空の PricingTable になる。"""
    table = load_pricing(_write_pricing(tmp_path, "models: {}\n"))

    assert table.models == {}


def test_repository_pricing_file_loads() -> None:
    """リポジトリの configs/pricing.yaml が読み込める。"""
    assert DEFAULT_PRICING_PATH.name == "pricing.yaml"
    assert DEFAULT_PRICING_PATH.parent.name == "configs"
    table = load_pricing(DEFAULT_PRICING_PATH)
    assert isinstance(table.models, dict)
    assert table.models == load_pricing().models


def test_execution_cost_sums_prompt_and_completion_usd() -> None:
    """1M トークン単価から prompt/completion の合計 USD を計算する。"""
    pricing = PricingTable(models={"test-model": ModelPricing(0.15, 0.60)})
    usage = Usage(prompt_tokens=1_000_000, completion_tokens=500_000, total_tokens=1_500_000)

    cost = execution_cost(usage, "test-model", pricing)

    assert cost == pytest.approx(0.15 + 0.30)


def test_execution_cost_accepts_mapping_pricing_and_partial_tokens() -> None:
    """マッピング形式の単価でも計算でき、端数トークンも比例計算する。"""
    usage = Usage(prompt_tokens=2_000, completion_tokens=1_000, total_tokens=3_000)
    pricing = {
        "priced-model": {
            "prompt_per_million": 2.0,
            "completion_per_million": 4.0,
        }
    }

    cost = execution_cost(usage, "priced-model", pricing)

    assert cost == pytest.approx(0.004 + 0.004)


def test_fake_llm_zero_usage_costs_zero_without_pricing_entry() -> None:
    """FakeLLMClient（0 トークン）は未登録モデルでも警告なしで cost 0.0。"""
    response = FakeLLMClient().complete(
        prompt="synthetic prompt",
        model="unregistered-model",
        temperature=0.7,
        n=2,
        max_tokens=64,
    )
    assert response.usage == Usage(0, 0, 0)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        cost = execution_cost(response.usage, "unregistered-model", PricingTable({}))

    assert cost == 0.0


def test_unpriced_model_with_tokens_returns_none_with_warning() -> None:
    """単価未登録のモデルにトークン使用があると None + UserWarning。"""
    usage = Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)

    with pytest.warns(UserWarning, match="unpriced-model") as record:
        cost = execution_cost(usage, "unpriced-model", PricingTable({}))

    assert cost is None
    message = str(record[0].message)
    assert "execution_cost is None" in message


def test_default_pricing_is_used_when_pricing_is_none() -> None:
    """pricing=None は configs/pricing.yaml を読み、未登録モデルは None + 警告。"""
    usage = Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2)
    table = load_pricing()
    if "synthetic-unlisted-model" in table.models:
        pytest.skip("unexpected pricing entry")

    with pytest.warns(UserWarning, match="synthetic-unlisted-model"):
        cost = execution_cost(usage, "synthetic-unlisted-model")

    assert cost is None


@pytest.mark.parametrize(
    "usage",
    [
        Usage(prompt_tokens=-1, completion_tokens=0, total_tokens=0),
        Usage(prompt_tokens=0, completion_tokens=-1, total_tokens=0),
        {"prompt_tokens": 1.5, "completion_tokens": 0},
        {"prompt_tokens": True, "completion_tokens": 0},
    ],
)
def test_invalid_usage_raises_value_error(usage: Any) -> None:
    """負数・非整数・bool の usage は ValueError。"""
    with pytest.raises(ValueError):
        execution_cost(usage, "any-model", PricingTable({}))


@pytest.mark.parametrize(
    "text",
    [
        "not: [valid",
        "- just-a-list\n",
        "unexpected: {}\n",
        "models: []\n",
        "models:\n  m:\n    prompt_per_million: 1.0\n",
        "models:\n  m:\n    prompt_per_million: -1\n    completion_per_million: 1\n",
        "models:\n  m:\n    prompt_per_million: 1\n    completion_per_million: 1\n    extra: 2\n",
        "models:\n  m:\n    prompt_per_million: not-a-number\n    completion_per_million: 1\n",
    ],
)
def test_invalid_pricing_file_raises_value_error(tmp_path: Path, text: str) -> None:
    """不正な pricing YAML は ValueError にする。"""
    with pytest.raises(ValueError):
        load_pricing(_write_pricing(tmp_path, text))
