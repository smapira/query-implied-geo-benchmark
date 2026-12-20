"""Minimal smoke tests verifying the project setup."""

import benchmarks
import qigeo


def test_import_qigeo() -> None:
    assert qigeo.__name__ == "qigeo"


def test_version() -> None:
    assert qigeo.__version__ == "0.1.0"


def test_import_benchmarks() -> None:
    assert benchmarks.__name__ == "benchmarks"
