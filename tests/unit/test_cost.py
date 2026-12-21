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

from benchmarks.live._common import UsageTracker, cost_for_tracker, cost_for_usage
from benchmarks.metrics import (
    DEFAULT_PRICING_PATH,
    ModelPricing,
    PricingTable,
    execution_cost,
    load_pricing,
    web_search_call_cost,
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
        "web_search_per_1000_calls_usd: -1\nmodels: {}\n",
        "web_search_per_1000_calls_usd: not-a-number\nmodels: {}\n",
        "models:\n  m:\n    prompt_per_million: 1\n    completion_per_million: 1\n"
        "    web_search_per_1000_calls_usd: -2\n",
    ],
)
def test_invalid_pricing_file_raises_value_error(tmp_path: Path, text: str) -> None:
    """不正な pricing YAML は ValueError にする。"""
    with pytest.raises(ValueError):
        load_pricing(_write_pricing(tmp_path, text))


# --- web_search tool pricing (issue #17) -----------------------------------


def test_load_pricing_reads_web_search_default_and_model_override(tmp_path: Path) -> None:
    """トップレベル既定とモデル別上書きを読み、USD/呼び出しに直す。"""
    path = _write_pricing(
        tmp_path,
        "web_search_per_1000_calls_usd: 10.0\n"
        "models:\n"
        "  with-override:\n"
        "    prompt_per_million: 1.0\n"
        "    completion_per_million: 2.0\n"
        "    web_search_per_1000_calls_usd: 25.0\n"
        "  defaulted:\n"
        "    prompt_per_million: 1.0\n"
        "    completion_per_million: 2.0\n",
    )

    table = load_pricing(path)

    assert table.lookup("with-override") == ModelPricing(1.0, 2.0, 25.0)
    assert table.lookup("defaulted") == ModelPricing(1.0, 2.0)
    assert table.web_search_per_call_usd("with-override") == pytest.approx(0.025)
    assert table.web_search_per_call_usd("defaulted") == pytest.approx(0.01)
    assert table.web_search_per_call_usd("unpriced-model") == pytest.approx(0.01)


def test_repository_pricing_has_web_search_rate() -> None:
    """リポジトリの pricing.yaml は web_search 単価 $10/1k（既定）を持つ。"""
    table = load_pricing(DEFAULT_PRICING_PATH)

    assert table.web_search_per_1000_calls_usd == pytest.approx(10.0)
    assert table.web_search_per_call_usd("gpt-5.4-mini") == pytest.approx(0.01)


def test_execution_cost_adds_web_search_calls() -> None:
    """トークン費用に web_search 呼び出し単価を足す。"""
    pricing = PricingTable(
        models={"test-model": ModelPricing(0.15, 0.60)},
        web_search_per_1000_calls_usd=10.0,
    )
    usage = Usage(prompt_tokens=1_000_000, completion_tokens=500_000, total_tokens=1_500_000)

    cost = execution_cost(usage, "test-model", pricing, web_search_calls=3)

    assert cost == pytest.approx(0.15 + 0.30 + 3 * 0.01)


def test_execution_cost_default_is_backward_compatible_token_only() -> None:
    """web_search_calls 省略時は従来どおりトークン単価のみで計算する。"""
    pricing = PricingTable(models={"test-model": ModelPricing(0.15, 0.60)})
    usage = Usage(prompt_tokens=1_000_000, completion_tokens=0, total_tokens=1_000_000)

    assert execution_cost(usage, "test-model", pricing) == pytest.approx(0.15)
    assert execution_cost(usage, "test-model", pricing, web_search_calls=0) == pytest.approx(0.15)


def test_execution_cost_zero_tokens_bills_web_search_rate() -> None:
    """トークン 0 でも web_search 呼び出しがあれば呼び出し単価を課金する。"""
    pricing = PricingTable(models={}, web_search_per_1000_calls_usd=10.0)
    usage = Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)

    assert execution_cost(usage, "any-model", pricing, web_search_calls=2) == pytest.approx(0.02)
    assert execution_cost(usage, "any-model", pricing, web_search_calls=0) == 0.0


def test_execution_cost_missing_web_search_rate_warns_and_returns_none() -> None:
    """web_search 単価未登録は None + 警告、0 回ならトークン費用を返す。"""
    pricing = PricingTable(models={"test-model": ModelPricing(0.15, 0.60)})
    usage = Usage(prompt_tokens=1_000_000, completion_tokens=0, total_tokens=1_000_000)

    with pytest.warns(UserWarning, match="no web_search per-call price"):
        cost = execution_cost(usage, "test-model", pricing, web_search_calls=2)

    assert cost is None
    assert execution_cost(usage, "test-model", pricing, web_search_calls=0) == pytest.approx(0.15)


def test_execution_cost_unknown_web_search_calls_warns_and_returns_none() -> None:
    """web_search 回数不明は None + 警告。"""
    pricing = PricingTable(
        models={"test-model": ModelPricing(0.15, 0.60)},
        web_search_per_1000_calls_usd=10.0,
    )
    usage = Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)

    with pytest.warns(UserWarning, match="web_search_calls is unknown"):
        cost = execution_cost(usage, "test-model", pricing, web_search_calls=None)

    assert cost is None


@pytest.mark.parametrize("calls", [-1, True, 1.5, "2"])
def test_execution_cost_rejects_invalid_web_search_calls(calls: Any) -> None:
    """負数・bool・非整数の web_search_calls は ValueError。"""
    pricing = PricingTable(models={}, web_search_per_1000_calls_usd=10.0)
    usage = Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)

    with pytest.raises(ValueError):
        execution_cost(usage, "any-model", pricing, web_search_calls=calls)


def test_web_search_call_cost_handles_zero_known_and_unknown() -> None:
    """web_search_call_cost は 0 回・既知回数・不明を扱う。"""
    pricing = PricingTable(models={}, web_search_per_1000_calls_usd=10.0)

    assert web_search_call_cost(0, "m", pricing) == 0.0
    assert web_search_call_cost(5, "m", pricing) == pytest.approx(0.05)
    with pytest.warns(UserWarning, match="web_search_calls is unknown"):
        assert web_search_call_cost(None, "m", pricing) is None

    no_rate = PricingTable(models={})
    with pytest.warns(UserWarning, match="no web_search per-call price"):
        assert web_search_call_cost(1, "m", no_rate) is None


def test_cost_for_usage_adds_web_search_calls() -> None:
    """cost_for_usage はトークン費用に web_search 費用を足す。"""
    pricing = PricingTable(
        models={"m": ModelPricing(1.0, 2.0)},
        web_search_per_1000_calls_usd=10.0,
    )
    usage_by_model = {"m": (1_000_000, 0, 1_000_000)}

    assert cost_for_usage(usage_by_model, pricing) == pytest.approx(1.0)
    assert cost_for_usage(usage_by_model, pricing, web_search_calls=3) == pytest.approx(1.03)
    with pytest.warns(UserWarning, match="web_search_calls is unknown"):
        assert cost_for_usage(usage_by_model, pricing, web_search_calls=None) is None


def test_cost_for_tracker_includes_recorded_web_search_calls() -> None:
    """cost_for_tracker は tracker に記録した web_search 回数も合算する。"""
    pricing = PricingTable(
        models={"m": ModelPricing(1.0, 2.0)},
        web_search_per_1000_calls_usd=10.0,
    )
    tracker = UsageTracker()
    tracker.record("m", Usage(prompt_tokens=1_000_000, completion_tokens=0, total_tokens=1_000_000))
    tracker.record_web_search("m", 2, "response")

    assert cost_for_tracker(tracker, pricing) == pytest.approx(1.02)

    tracker.record_web_search("m", None)
    assert tracker.web_search_calls() is None
    assert cost_for_tracker(tracker, pricing) is None
