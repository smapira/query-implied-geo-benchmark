"""Registry of optimizer factories (T5-2).

An optimizer registers a factory callable under a stable name. A class is a
valid factory (calling it constructs an instance), and a plain function can
be used when the optimizer needs injected dependencies. :func:`get_optimizer`
forwards keyword arguments to the factory, so LLM-backed optimizers added in
E14/E15 can be created with ``get_optimizer("...", llm=client)`` while
stateless optimizers such as ``identity`` need no arguments.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from qigeo.optimizers.base import Optimizer

FactoryT = TypeVar("FactoryT", bound=Callable[..., Optimizer])

_FACTORIES: dict[str, Callable[..., Optimizer]] = {}


def register_optimizer(name: str) -> Callable[[FactoryT], FactoryT]:
    """Return a decorator that registers an optimizer factory under *name*.

    The decorated class or function is returned unchanged, so it can still be
    instantiated or called directly. Registering the same name twice raises
    :class:`ValueError`.

    Raises:
        ValueError: If *name* is not a non-empty string, or if *name* is
            already registered when the decorator is applied.
        TypeError: If the decorated object is not callable.
    """
    if not isinstance(name, str) or not name:
        raise ValueError(f"optimizer name must be a non-empty string, got {name!r}")

    def decorator(factory: FactoryT) -> FactoryT:
        if not callable(factory):
            raise TypeError(f"optimizer factory for {name!r} must be callable")
        if name in _FACTORIES:
            raise ValueError(f"optimizer {name!r} is already registered")
        _FACTORIES[name] = factory
        return factory

    return decorator


def get_optimizer(name: str, **kwargs: Any) -> Optimizer:
    """Create the optimizer registered under *name*.

    Keyword arguments are forwarded to the registered factory, for example
    ``get_optimizer("generic_llm", llm=client)``.

    Raises:
        KeyError: If *name* is not registered. The message lists every
            registered optimizer name.
    """
    try:
        factory = _FACTORIES[name]
    except KeyError:
        registered = ", ".join(sorted(_FACTORIES)) or "(none)"
        raise KeyError(f"unknown optimizer {name!r}; registered optimizers: {registered}") from None
    return factory(**kwargs)


def list_optimizers() -> tuple[str, ...]:
    """Return the registered optimizer names in sorted order."""
    return tuple(sorted(_FACTORIES))


__all__ = ["get_optimizer", "list_optimizers", "register_optimizer"]
