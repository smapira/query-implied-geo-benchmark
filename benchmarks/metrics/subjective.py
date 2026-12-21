"""Subjective G-Eval metrics for generated answers (T4-5).

Reimplements the upstream ``impression_subjective_impression`` family
(``src/utils.py:140-215``) against the vendored G-Eval prompts
(``third_party/geo_optim/prompts/geval/*.txt``). Upstream's implementation is
dead code after its unconditional early return (``docs/upstream-audit.md``
§7.4, B6), so this module reimplements the documented behavior instead of
calling it.

Scoring:

- :func:`build_geval_prompt` reproduces upstream prompt preparation: every
  ``[1]`` in the template is replaced with ``[{source_index + 1}]`` and the
  ``{query}`` and ``{answer}`` placeholders are filled.
- ``scoring="parse"`` (default) asks the LLM for a 1-5 score and parses a
  number from its text. Bracketed citation indices such as ``[1]`` are ignored
  so a response that echoes the evaluation label (``- Relevance for Source
  [1]: 4``) yields ``4``, and a number after the last colon is preferred.
  A response without a valid 1-5 number is retried once; if the retry also
  fails, the metric returns ``None`` so callers can exclude it from averages.
- ``scoring="logprob"`` reproduces the upstream logprob-weighting path: a
  client implementing ``complete_with_logprobs`` supplies top-token natural
  log probabilities for the first generated token, and the expected score is
  the probability-weighted mean of the clamped token scores. Clients without
  that capability raise :class:`LogprobUnsupportedError` describing the
  required interface.

Caching:

- Successful scores (never failures) can be stored in a JSONL file passed as
  ``cache_path``. The cache key is the SHA-256 of provider, model, scoring,
  metric, and the fully built prompt; a hit returns the stored score without
  calling the LLM. Writes use a temporary file plus ``os.replace``. Passing
  ``cache_path=None`` disables caching, matching
  :class:`qigeo.llm.cache.CachedLLMClient`. Caching at the score level rather
  than wrapping the client keeps unparseable responses out of the cache so
  the single retry can actually re-query, and covers the logprob path too.

Default disabled:

- Subjective scoring is disabled by default (``subjective.enabled: false`` in
  configuration; configs are added by E17). Seven metrics times five sources
  times five answers requires 175 scoring calls per query (up to 350 LLM
  calls with retries), so enabling it is an explicit opt-in.
- No model name is hardcoded; callers pass ``model``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from benchmarks.datasets.geobench import BenchItem
from qigeo.adapters.upstream_prompts import GEVAL_PROMPT_NAMES, load_geval_prompt
from qigeo.llm.base import LLMClient

ScoringMode = Literal["parse", "logprob"]

SCORE_MIN = 1.0
SCORE_MAX = 5.0
SCORE_TEMPERATURE = 0.0
PARSE_MAX_TOKENS = 64
LOGPROB_MAX_TOKENS = 3
DEFAULT_TOP_LOGPROBS = 5
SCORE_ATTEMPTS = 2

_SCORING_MODES = ("parse", "logprob")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)")
_CITATION_INDEX_RE = re.compile(r"\[\d+\]")


class LogprobUnsupportedError(RuntimeError):
    """Raised when ``scoring="logprob"`` uses a client without logprobs."""


@dataclass(frozen=True)
class TokenLogprobs:
    """Top-token log probabilities for the first generated token.

    Attributes:
        top_logprobs: Mapping from token text to its natural-log probability,
            corresponding to upstream
            ``choices[0].logprobs.top_logprobs[0]``.
    """

    top_logprobs: Mapping[str, float]


@runtime_checkable
class LogprobLLMClient(Protocol):
    """Optional client capability required for ``scoring="logprob"``."""

    def complete_with_logprobs(
        self,
        *,
        prompt: str,
        model: str,
        temperature: float,
        max_tokens: int,
        top_logprobs: int,
    ) -> TokenLogprobs: ...


def build_geval_prompt(
    metric: str,
    *,
    query: str,
    answer: str,
    source_index: int,
) -> str:
    """Build a G-Eval prompt for *metric* with upstream placeholder rules.

    Reproduces upstream ``impression_subjective_impression``: every ``[1]`` in
    the vendored template is replaced with ``[{source_index + 1}]``, then the
    ``{query}`` and ``{answer}`` placeholders are filled with ``str.format``.

    Args:
        metric: One of
            :data:`qigeo.adapters.upstream_prompts.GEVAL_PROMPT_NAMES`.
        query: User query text.
        answer: Generated answer text being evaluated.
        source_index: Zero-based source index. ``0`` leaves ``[1]`` as-is;
            ``2`` rewrites every ``[1]`` to ``[3]``.

    Returns:
        The formatted prompt sent to the LLM.

    Raises:
        KeyError: If *metric* is not a vendored G-Eval metric name.
        ValueError: If *source_index* is negative.
    """
    if source_index < 0:
        raise ValueError(f"source_index must be non-negative, got {source_index}")
    template = load_geval_prompt(metric)
    template = template.replace("[1]", f"[{source_index + 1}]")
    return template.format(query=query, answer=answer)


def parse_score(text: str) -> float | None:
    """Parse a 1-5 score from LLM output, returning ``None`` if invalid.

    Bracketed citation indices such as ``[1]`` are ignored. When a colon is
    present, the first number after the last colon is used; otherwise the
    first number in the text is used. Output with no number, a non-finite
    number, or a value outside 1..5 returns ``None``.
    """
    cleaned = _CITATION_INDEX_RE.sub(" ", text)
    match: re.Match[str] | None = None
    if ":" in cleaned:
        match = _NUMBER_RE.search(cleaned.rsplit(":", 1)[1])
    if match is None:
        match = _NUMBER_RE.search(cleaned)
    if match is None:
        return None
    value = float(match.group(0))
    if not math.isfinite(value) or not SCORE_MIN <= value <= SCORE_MAX:
        return None
    return value


def _token_score(token: str) -> float:
    """Map a token to its 1-5 score using upstream ``convert_to_number``."""
    try:
        value = float(token)
    except (TypeError, ValueError):
        return SCORE_MIN
    if not math.isfinite(value):
        return SCORE_MIN
    return max(SCORE_MIN, min(SCORE_MAX, value))


def expected_score_from_logprobs(top_logprobs: Mapping[str, float]) -> float:
    """Return the upstream expected score from first-token log probabilities.

    Computes ``sum(score(token) * p(token))`` where ``p`` is the softmax of
    the given natural-log probabilities. Token scores clamp numeric tokens to
    1..5, and non-numeric tokens map to 1.0 (the upstream
    ``convert_to_number`` fallback). The softmax is max-shifted for numerical
    stability.

    Args:
        top_logprobs: Non-empty mapping of token text to natural-log
            probability.

    Returns:
        Expected score in 1..5.

    Raises:
        ValueError: If *top_logprobs* is empty, or has a non-numeric or
            non-finite log probability.
    """
    if not top_logprobs:
        raise ValueError("top_logprobs must contain at least one token")
    items: list[tuple[str, float]] = []
    for token, logprob in top_logprobs.items():
        if isinstance(logprob, bool) or not isinstance(logprob, (int, float)):
            raise ValueError(f"invalid logprob for token {token!r}: {logprob!r}")
        value = float(logprob)
        if not math.isfinite(value):
            raise ValueError(f"non-finite logprob for token {token!r}: {logprob!r}")
        items.append((token, value))
    max_logprob = max(value for _, value in items)
    weights = [(token, math.exp(value - max_logprob)) for token, value in items]
    total = sum(weight for _, weight in weights)
    return sum(_token_score(token) * weight for token, weight in weights) / total


def score(
    item: BenchItem,
    answer: str,
    *,
    source_index: int,
    metric: str,
    llm: LLMClient,
    model: str,
    scoring: ScoringMode = "parse",
    cache_path: str | os.PathLike[str] | None = None,
) -> float | None:
    """Score one answer on one G-Eval metric.

    Args:
        item: Benchmark item; its ``query`` fills the prompt.
        answer: Generated answer text to evaluate.
        source_index: Zero-based source index; ``[1]`` placeholders in the
            prompt become ``[source_index + 1]``.
        metric: One of
            :data:`qigeo.adapters.upstream_prompts.GEVAL_PROMPT_NAMES`.
        llm: Client used for the scoring call. ``scoring="logprob"`` requires
            a client implementing :class:`LogprobLLMClient`.
        model: Model identifier passed to the LLM (never hardcoded here).
        scoring: ``"parse"`` (default) or ``"logprob"``.
        cache_path: JSONL score cache path, or ``None`` to disable caching.

    Returns:
        A score in 1..5, or ``None`` when ``parse`` mode gets invalid output
        twice (initial call plus one retry) or logprob mode gets an invalid
        distribution twice. Callers should exclude ``None`` from averages.

    Raises:
        KeyError: If *metric* is unknown.
        ValueError: If ``source_index`` is negative or ``scoring`` is invalid.
        LogprobUnsupportedError: If ``scoring="logprob"`` and *llm* does not
            implement ``complete_with_logprobs``.
    """
    _validate_scoring(scoring)
    cache = _ScoreCache(Path(cache_path)) if cache_path is not None else None
    return _score_with_cache(
        item=item,
        answer=answer,
        source_index=source_index,
        metric=metric,
        llm=llm,
        model=model,
        scoring=scoring,
        cache=cache,
    )


def subjective_impression(
    item: BenchItem,
    answer: str,
    *,
    source_index: int,
    llm: LLMClient,
    model: str,
    scoring: ScoringMode = "parse",
    cache_path: str | os.PathLike[str] | None = None,
    metrics: Iterable[str] = GEVAL_PROMPT_NAMES,
) -> dict[str, float | None]:
    """Score *answer* on every G-Eval metric (all 7 by default).

    Returns:
        Mapping from metric name to a 1..5 score, or ``None`` when that
        metric could not be scored. Use :func:`average_subjective_score` to
        average only the non-``None`` values.

    Note:
        Subjective scoring is disabled by default in configuration
        (``subjective.enabled: false``). See the module docstring for the
        cost rationale.
    """
    _validate_scoring(scoring)
    cache = _ScoreCache(Path(cache_path)) if cache_path is not None else None
    results: dict[str, float | None] = {}
    for metric in metrics:
        results[metric] = _score_with_cache(
            item=item,
            answer=answer,
            source_index=source_index,
            metric=metric,
            llm=llm,
            model=model,
            scoring=scoring,
            cache=cache,
        )
    return results


def average_subjective_score(scores: Mapping[str, float | None]) -> float | None:
    """Return the mean of non-``None`` scores, or ``None`` if there are none."""
    values = [value for value in scores.values() if value is not None]
    if not values:
        return None
    return sum(values) / len(values)


def _validate_scoring(scoring: str) -> None:
    if scoring not in _SCORING_MODES:
        raise ValueError(f"scoring must be 'parse' or 'logprob', got {scoring!r}")


def _require_logprob_client(llm: LLMClient) -> LogprobLLMClient:
    method = getattr(llm, "complete_with_logprobs", None)
    if not callable(method):
        raise LogprobUnsupportedError(
            "scoring='logprob' requires an LLM client with a "
            "complete_with_logprobs(*, prompt, model, temperature, max_tokens, "
            "top_logprobs) method returning TokenLogprobs(top_logprobs={token: "
            "logprob}); "
            f"{type(llm).__name__} does not implement it. Use scoring='parse' or "
            "a logprob-capable client."
        )
    return llm  # type: ignore[return-value]


def _score_with_cache(
    *,
    item: BenchItem,
    answer: str,
    source_index: int,
    metric: str,
    llm: LLMClient,
    model: str,
    scoring: ScoringMode,
    cache: _ScoreCache | None,
) -> float | None:
    logprob_client = _require_logprob_client(llm) if scoring == "logprob" else None
    prompt = build_geval_prompt(metric, query=item.query, answer=answer, source_index=source_index)
    provider = _provider_name(llm)
    key = _score_cache_key(
        provider=provider,
        model=model,
        scoring=scoring,
        metric=metric,
        prompt=prompt,
    )
    if cache is not None:
        cached = cache.get(key)
        if cached is not None:
            return cached

    for _ in range(SCORE_ATTEMPTS):
        if scoring == "parse":
            response = llm.complete(
                prompt=prompt,
                model=model,
                temperature=SCORE_TEMPERATURE,
                n=1,
                max_tokens=PARSE_MAX_TOKENS,
            )
            value = parse_score(response.texts[0]) if response.texts else None
        else:
            value = _logprob_score_once(logprob_client, prompt=prompt, model=model)
        if value is not None:
            if cache is not None:
                cache.put(
                    key,
                    value,
                    request={
                        "provider": provider,
                        "model": model,
                        "scoring": scoring,
                        "metric": metric,
                    },
                )
            return value
    return None


def _logprob_score_once(
    client: LogprobLLMClient | None,
    *,
    prompt: str,
    model: str,
) -> float | None:
    if client is None:
        return None
    result = client.complete_with_logprobs(
        prompt=prompt,
        model=model,
        temperature=SCORE_TEMPERATURE,
        max_tokens=LOGPROB_MAX_TOKENS,
        top_logprobs=DEFAULT_TOP_LOGPROBS,
    )
    try:
        return expected_score_from_logprobs(result.top_logprobs)
    except ValueError:
        return None


def _provider_name(llm: object) -> str:
    provider = getattr(llm, "provider", None)
    if isinstance(provider, str) and provider:
        return provider
    return type(llm).__name__


def _score_cache_key(
    *,
    provider: str,
    model: str,
    scoring: str,
    metric: str,
    prompt: str,
) -> str:
    payload = json.dumps(
        {
            "provider": provider,
            "model": model,
            "scoring": scoring,
            "metric": metric,
            "prompt": prompt,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class _ScoreCache:
    """JSONL cache of successful subjective scores keyed by SHA-256."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._entries = _load_score_cache(path)

    def get(self, key: str) -> float | None:
        record = self._entries.get(key)
        if record is None:
            return None
        return float(record["score"])

    def put(self, key: str, value: float, *, request: Mapping[str, str]) -> None:
        self._entries[key] = {
            "key": key,
            "score": float(value),
            "request": dict(request),
        }
        _write_score_cache_atomic(self._path, self._entries)


def _load_score_cache(path: Path) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    try:
        raw_lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return entries
    for line_number, raw_line in enumerate(raw_lines, start=1):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line.decode("utf-8"))
            key = _validate_score_record(record)
        except ValueError as exc:
            warnings.warn(
                f"Skipping malformed subjective score cache line {line_number} in {path}: {exc}",
                stacklevel=3,
            )
            continue
        assert isinstance(record, dict)
        entries[key] = record
    return entries


def _validate_score_record(record: object) -> str:
    if not isinstance(record, dict):
        raise ValueError("record is not a JSON object")
    key = record.get("key")
    if not isinstance(key, str) or not key:
        raise ValueError("missing or invalid 'key'")
    value = record.get("score")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("missing or invalid 'score'")
    numeric = float(value)
    if not math.isfinite(numeric) or not SCORE_MIN <= numeric <= SCORE_MAX:
        raise ValueError("score is outside 1..5")
    return key


def _write_score_cache_atomic(path: Path, entries: Mapping[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for record in entries.values():
                line = json.dumps(
                    record,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


__all__ = [
    "DEFAULT_TOP_LOGPROBS",
    "LogprobLLMClient",
    "LogprobUnsupportedError",
    "ScoringMode",
    "TokenLogprobs",
    "average_subjective_score",
    "build_geval_prompt",
    "expected_score_from_logprobs",
    "parse_score",
    "score",
    "subjective_impression",
]
