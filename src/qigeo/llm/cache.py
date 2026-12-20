"""On-disk JSONL cache wrapper for LLM clients (T3-3).

Wraps any :class:`~qigeo.llm.base.LLMClient` and serves repeated requests from
a JSON Lines cache keyed by the SHA-256 of the normalized request parameters
``(provider, model, prompt, system, temperature, n, max_tokens)``.

Cache writes go to a temporary file in the same directory and are published
with :func:`os.replace`, so a crash during a write cannot corrupt an existing
cache. When the cache is loaded, truncated or otherwise malformed lines are
skipped with a warning instead of failing the whole run.

The default location is ``experiments/.cache/llm_cache.jsonl``, which is
ignored by Git along with the rest of ``experiments/``. Pass ``cache_path=None``
or ``enabled=False`` to disable caching and forward every request unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qigeo.llm.base import LLMClient, LLMResponse, Usage

DEFAULT_CACHE_PATH = Path("experiments/.cache/llm_cache.jsonl")


def cache_key(
    *,
    provider: str,
    model: str,
    prompt: str,
    system: str | None,
    temperature: float,
    n: int,
    max_tokens: int,
) -> str:
    """Return the SHA-256 hex digest of the normalized request parameters."""
    payload = json.dumps(
        {
            "provider": provider,
            "model": model,
            "prompt": prompt,
            "system": system,
            "temperature": float(temperature),
            "n": int(n),
            "max_tokens": int(max_tokens),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _CacheEntry:
    key: str
    record: dict[str, Any]
    response: LLMResponse


class CachedLLMClient:
    """Wrap an :class:`LLMClient` with a JSONL disk cache.

    The cache key covers the wrapped client's ``provider`` attribute together
    with ``model``, ``prompt``, ``system``, ``temperature``, ``n`` and
    ``max_tokens``. A hit returns the stored :class:`LLMResponse` without
    calling the wrapped client; a miss calls it once and rewrites the cache
    file atomically.

    Args:
        client: Wrapped LLM client. Its ``provider`` attribute is part of the
            cache key; clients without one fall back to their class name.
        cache_path: JSONL cache file, interpreted relative to the current
            working directory. ``None`` disables caching.
        enabled: Set to ``False`` to disable caching while keeping the path.
    """

    def __init__(
        self,
        client: LLMClient,
        cache_path: str | os.PathLike[str] | None = DEFAULT_CACHE_PATH,
        *,
        enabled: bool = True,
    ) -> None:
        self._client = client
        self._provider = _resolve_provider(client)
        if enabled and cache_path is not None:
            self._cache_path: Path | None = Path(cache_path)
            self._signature = _file_signature(self._cache_path)
            self._entries = _load_entries(self._cache_path)
        else:
            self._cache_path = None
            self._signature = None
            self._entries: dict[str, _CacheEntry] = {}

    @property
    def provider(self) -> str:
        """Provider name of the wrapped client (also part of the cache key)."""
        return self._provider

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
        if self._cache_path is None:
            return self._delegate(
                prompt=prompt,
                system=system,
                model=model,
                temperature=temperature,
                n=n,
                max_tokens=max_tokens,
            )

        key = cache_key(
            provider=self._provider,
            model=model,
            prompt=prompt,
            system=system,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )
        cached = self._entries.get(key)
        if cached is not None:
            return cached.response

        # Another wrapper instance may have written entries since we loaded.
        self._refresh_if_changed()
        cached = self._entries.get(key)
        if cached is not None:
            return cached.response

        response = self._delegate(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )
        record = {
            "key": key,
            "request": {
                "provider": self._provider,
                "model": model,
                "prompt": prompt,
                "system": system,
                "temperature": float(temperature),
                "n": int(n),
                "max_tokens": int(max_tokens),
            },
            "response": {
                "texts": list(response.texts),
                "usage": {
                    "prompt_tokens": response.usage.prompt_tokens,
                    "completion_tokens": response.usage.completion_tokens,
                    "total_tokens": response.usage.total_tokens,
                },
                "model": response.model,
                "provider": response.provider,
            },
        }
        self._entries[key] = _CacheEntry(key=key, record=record, response=response)
        _write_entries_atomic(self._cache_path, self._entries)
        self._signature = _file_signature(self._cache_path)
        return response

    def _refresh_if_changed(self) -> None:
        if self._cache_path is None:
            return
        signature = _file_signature(self._cache_path)
        if signature == self._signature:
            return
        self._entries = _load_entries(self._cache_path)
        self._signature = signature

    def _delegate(
        self,
        *,
        prompt: str,
        system: str | None,
        model: str,
        temperature: float,
        n: int,
        max_tokens: int,
    ) -> LLMResponse:
        return self._client.complete(
            prompt=prompt,
            system=system,
            model=model,
            temperature=temperature,
            n=n,
            max_tokens=max_tokens,
        )


def _resolve_provider(client: object) -> str:
    provider = getattr(client, "provider", None)
    if isinstance(provider, str) and provider:
        return provider
    return type(client).__name__


def _file_signature(path: Path) -> tuple[int, int] | None:
    """Return a cheap change marker for *path*, or ``None`` if it is missing."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _load_entries(path: Path) -> dict[str, _CacheEntry]:
    """Load valid entries from *path*, warning about malformed lines.

    Lines are split as bytes before UTF-8 decoding so a line truncated in the
    middle of a multi-byte character is still treated as a single bad line.
    """
    entries: dict[str, _CacheEntry] = {}
    try:
        raw_lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return entries

    for line_number, raw_line in enumerate(raw_lines, start=1):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line.decode("utf-8"))
            entry = _parse_record(record)
        except ValueError as exc:
            warnings.warn(
                f"Skipping malformed LLM cache line {line_number} in {path}: {exc}",
                stacklevel=3,
            )
            continue
        entries[entry.key] = entry
    return entries


def _parse_record(record: object) -> _CacheEntry:
    if not isinstance(record, dict):
        raise ValueError("record is not a JSON object")
    key = record.get("key")
    if not isinstance(key, str) or not key:
        raise ValueError("missing or invalid 'key'")
    raw_response = record.get("response")
    if not isinstance(raw_response, Mapping):
        raise ValueError("missing or invalid 'response'")
    raw_texts = raw_response.get("texts")
    if not isinstance(raw_texts, list) or not all(isinstance(text, str) for text in raw_texts):
        raise ValueError("invalid 'response.texts'")
    raw_usage = raw_response.get("usage")
    if not isinstance(raw_usage, Mapping):
        raise ValueError("invalid 'response.usage'")
    model = raw_response.get("model")
    provider = raw_response.get("provider")
    if not isinstance(model, str) or not isinstance(provider, str):
        raise ValueError("invalid 'response.model' or 'response.provider'")
    usage = Usage(
        prompt_tokens=_require_int(raw_usage, "prompt_tokens"),
        completion_tokens=_require_int(raw_usage, "completion_tokens"),
        total_tokens=_require_int(raw_usage, "total_tokens"),
    )
    response = LLMResponse(texts=tuple(raw_texts), usage=usage, model=model, provider=provider)
    return _CacheEntry(key=key, record=record, response=response)


def _require_int(mapping: Mapping[str, Any], field: str) -> int:
    value = mapping.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"invalid usage field {field!r}")
    return value


def _write_entries_atomic(path: Path, entries: Mapping[str, _CacheEntry]) -> None:
    """Rewrite *path* with all *entries*, replacing the file atomically.

    The temporary file is created in the same directory so :func:`os.replace`
    stays on one filesystem. If any step fails, the temporary file is removed
    and the existing cache file is left untouched.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for entry in entries.values():
                line = json.dumps(
                    entry.record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                )
                handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


__all__ = ["CachedLLMClient", "DEFAULT_CACHE_PATH", "cache_key"]
