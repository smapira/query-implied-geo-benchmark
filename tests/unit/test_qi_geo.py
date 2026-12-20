"""Tests for the QI-GEO optimizer stub (T5-5).

Covers the NotImplementedError scenario, the absence of any query-accepting
member, and registry construction with and without an LLM client. Every test
runs offline with sockets blocked.
"""

from __future__ import annotations

import inspect
import socket
from typing import Any

import pytest

from qigeo.llm import FakeLLMClient
from qigeo.optimizers import (
    Document,
    OptimizationContext,
    Optimizer,
    QiGeoOptimizer,
    get_optimizer,
)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def _make_document() -> Document:
    return Document(text="Synthetic source document.", source_id="test:0:source:3")


def _make_context() -> OptimizationContext:
    return OptimizationContext(model="test-model", temperature=0.7, seed=42)


def test_qi_geo_optimize_raises_not_implemented_error() -> None:
    """Given QiGeoOptimizer、When optimize、Then NotImplementedError を送出する。"""
    optimizer = QiGeoOptimizer()

    assert optimizer.name == "qi_geo"
    assert isinstance(optimizer, Optimizer)
    with pytest.raises(NotImplementedError) as excinfo:
        optimizer.optimize(_make_document(), _make_context())
    assert "QI-GEO is out of scope for this phase" in str(excinfo.value)


def test_qi_geo_class_has_no_query_accepting_member() -> None:
    """Given QiGeoOptimizer のクラス定義、Then query を受け取るメソッドが存在しない。"""
    signature = inspect.signature(QiGeoOptimizer.optimize)
    assert list(signature.parameters) == ["self", "document", "context"]
    assert list(inspect.signature(QiGeoOptimizer).parameters) == []

    for member_name, member in inspect.getmembers(QiGeoOptimizer):
        assert "query" not in member_name.lower()
        if inspect.isfunction(member) or inspect.ismethod(member):
            for parameter in inspect.signature(member).parameters:
                assert "query" not in parameter.lower()

    assert "query" not in vars(QiGeoOptimizer)
    assert not hasattr(QiGeoOptimizer(), "query")


def test_qi_geo_is_registered_without_arguments() -> None:
    """get_optimizer("qi_geo") が引数なしで QiGeoOptimizer を返す。"""
    optimizer = get_optimizer("qi_geo")

    assert isinstance(optimizer, QiGeoOptimizer)
    assert isinstance(optimizer, Optimizer)
    assert optimizer.name == "qi_geo"


def test_qi_geo_registry_accepts_llm_keyword_for_runner_uniformity() -> None:
    """get_optimizer("qi_geo", llm=...) も llm を受け流して成功する。"""
    optimizer = get_optimizer("qi_geo", llm=FakeLLMClient())

    assert isinstance(optimizer, QiGeoOptimizer)
    with pytest.raises(NotImplementedError) as excinfo:
        optimizer.optimize(_make_document(), _make_context())
    assert "QI-GEO is out of scope for this phase" in str(excinfo.value)
