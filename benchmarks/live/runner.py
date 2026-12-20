"""Live citation runner for the CBX baseline measurement (issue #3).

Asks a generative search engine (OpenAI Responses API ``web_search``) the
queries of ``configs/live-cbx-queries.yaml`` and records, per query and
repetition, whether the target page and the target site were cited and how
much of the answer the target citations cover.

Configuration
-------------

``configs/live-cbx.yaml`` is validated like ``benchmarks/runner.py`` (unknown
keys rejected, types checked). ``target_url`` / ``target_site`` are not
duplicated in this config: they are read from the query set file named by
``queries_path`` (see ``benchmarks.live.queries.load_query_set``).

Each run writes ``<experiments_dir>/<run_id>/`` (``experiments/`` is
``.gitignore``d):

- ``live_manifest.json``: run conditions (model, reported model snapshots,
  query set metadata, usage, cost, wall time, environment) written atomically.
  A failure partway through still writes the manifest with an ``error`` field
  and the partial usage/cost/time totals.
- ``live_results.jsonl``: one record per query x repetition, appended and
  flushed as the run progresses so partial results survive a failure.
- ``report.md``: Japanese summary table plus domain distribution and notes.

Costs use ``benchmarks.metrics.cost.execution_cost`` with the pricing table
from ``pricing_path`` (token prices only; the web_search tool surcharge is not
part of the pricing table and is noted in the manifest and report). A model
without a pricing entry yields ``cost_usd: null`` with a ``UserWarning``.

A record stores:

- ``query``, ``source`` (``gsc`` / ``article``), ``repetition`` (1-based),
  ``answer_chars``, ``answer_sha256`` (the answer text itself is not saved).
- ``citations``: every citation as ``{url, normalized_url, title,
  start_index, end_index}`` in answer order.
- ``target_cited`` (a normalized citation URL equals the target page URL),
  ``site_cited`` (a citation host equals the target site host).
- ``first_citation_position``: 0-based index in ``citations`` of the first
  target citation, or ``None``. ``first_citation_char_index``: smallest
  ``start_index`` among target citations (``None`` when absent).
- ``cited_share``: characters covered by the union of the target citations'
  ``[start_index, end_index)`` (clipped to the answer) divided by
  ``answer_chars``. Target citations with a missing offset are excluded from
  the calculation and counted in ``cited_share_excluded_citations``;
  ``cited_chars`` is the covered character count.
- ``search_queries``, ``usage`` (prompt/completion/total), ``cost_usd``,
  ``wall_time_sec``, ``model`` (requested), ``reported_model`` (snapshot
  reported by the API).
"""

# ruff: noqa: E402
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Running as a script puts benchmarks/live first on sys.path. Replace it
    # with the repo root (and src/) so ``benchmarks.*`` and ``qigeo`` resolve.
    _SCRIPT_DIR = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if Path(entry).resolve() != _SCRIPT_DIR]
    _REPO_ROOT = _SCRIPT_DIR.parents[1]
    for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "src")):
        if _path not in sys.path:
            sys.path.insert(0, _path)

import argparse
import hashlib
import json
import math
import os
import tempfile
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO
from urllib.parse import urlsplit

import yaml

from benchmarks.live.queries import QuerySpec, load_query_set
from benchmarks.metrics.cost import PricingTable, execution_cost, load_pricing
from qigeo.llm.base import Usage
from qigeo.llm.web_search import OpenAIWebSearchClient, WebCitation, WebSearchAnswer
from qigeo.manifest import REPO_ROOT, collect_environment
from qigeo.urls import normalize_url

DEFAULT_CONFIG_PATH = "configs/live-cbx.yaml"
DEFAULT_QUERIES_PATH = "configs/live-cbx-queries.yaml"
DEFAULT_EXPERIMENTS_DIR = "experiments"
DEFAULT_PRICING_PATH = "configs/pricing.yaml"
DEFAULT_REPETITIONS = 1
DEFAULT_TIMEOUT_SEC = 180.0
DEFAULT_MAX_ATTEMPTS = 3
PROVIDER_NAME = "openai_web_search"
SUPPORTED_PROVIDERS = frozenset({PROVIDER_NAME})

MANIFEST_FILENAME = "live_manifest.json"
RESULTS_FILENAME = "live_results.jsonl"
REPORT_FILENAME = "report.md"
TOP_DOMAINS = 10

COST_NOTE = (
    "費用は configs/pricing.yaml のトークン単価のみで計算している。"
    "web_search ツール呼び出し自体の追加課金は pricing に無いため含まない。"
)

_TOP_LEVEL_KEYS = frozenset(
    {
        "model",
        "queries_path",
        "repetitions",
        "timeout_sec",
        "max_attempts",
        "experiments_dir",
        "pricing_path",
        "llm",
    }
)
_LLM_KEYS = frozenset({"provider"})


class ConfigError(ValueError):
    """Raised when a live runner configuration file is invalid or unsupported."""


class WebSearchClient(Protocol):
    """Client interface used by :func:`run_live` (see ``OpenAIWebSearchClient``)."""

    def answer(self, query: str, *, model: str) -> WebSearchAnswer: ...


@dataclass(frozen=True)
class LiveLLMConfig:
    provider: str

    def to_dict(self) -> dict[str, Any]:
        return {"provider": self.provider}


@dataclass(frozen=True)
class LiveRunnerConfig:
    """Validated live runner configuration parsed from YAML."""

    model: str
    queries_path: str
    repetitions: int
    timeout_sec: float
    max_attempts: int
    experiments_dir: str
    pricing_path: str
    llm: LiveLLMConfig

    def to_dict(self) -> dict[str, Any]:
        """Return the effective configuration as JSON-compatible data."""
        return {
            "model": self.model,
            "queries_path": self.queries_path,
            "repetitions": self.repetitions,
            "timeout_sec": self.timeout_sec,
            "max_attempts": self.max_attempts,
            "experiments_dir": self.experiments_dir,
            "pricing_path": self.pricing_path,
            "llm": self.llm.to_dict(),
        }


@dataclass(frozen=True)
class LiveRunOutcome:
    """Paths and manifest of a completed run."""

    run_id: str
    run_dir: Path
    manifest_path: Path
    results_path: Path
    report_path: Path
    manifest: dict[str, Any]


def _reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], context: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ConfigError(f"unknown key(s) in {context}: {', '.join(unknown)}")


def _as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _as_number(
    value: Any,
    name: str,
    *,
    minimum: float | None = None,
    exclusive_minimum: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"{name} must be finite, got {value!r}")
    if minimum is not None:
        if exclusive_minimum and number <= minimum:
            raise ConfigError(f"{name} must be > {minimum:g}, got {number:g}")
        if not exclusive_minimum and number < minimum:
            raise ConfigError(f"{name} must be >= {minimum:g}, got {number:g}")
    return number


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be a non-empty string, got {value!r}")
    return value


def parse_config(data: Any) -> LiveRunnerConfig:
    """Validate a parsed YAML mapping and return a :class:`LiveRunnerConfig`."""
    if not isinstance(data, Mapping):
        raise ConfigError("config must be a YAML mapping")
    _reject_unknown(data, _TOP_LEVEL_KEYS, "config")

    llm_raw = data.get("llm")
    if llm_raw is None:
        llm_raw = {}
    if not isinstance(llm_raw, Mapping):
        raise ConfigError("llm must be a mapping")
    _reject_unknown(llm_raw, _LLM_KEYS, "llm")
    provider = _as_str(llm_raw.get("provider", PROVIDER_NAME), "llm.provider")
    if provider not in SUPPORTED_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_PROVIDERS))
        raise ConfigError(f"llm.provider must be one of ({supported}), got {provider!r}")

    return LiveRunnerConfig(
        model=_as_str(data.get("model"), "model"),
        queries_path=_as_str(data.get("queries_path", DEFAULT_QUERIES_PATH), "queries_path"),
        repetitions=_as_int(data.get("repetitions", DEFAULT_REPETITIONS), "repetitions", minimum=1),
        timeout_sec=_as_number(
            data.get("timeout_sec", DEFAULT_TIMEOUT_SEC),
            "timeout_sec",
            minimum=0.0,
            exclusive_minimum=True,
        ),
        max_attempts=_as_int(
            data.get("max_attempts", DEFAULT_MAX_ATTEMPTS), "max_attempts", minimum=1
        ),
        experiments_dir=_as_str(
            data.get("experiments_dir", DEFAULT_EXPERIMENTS_DIR), "experiments_dir"
        ),
        pricing_path=_as_str(data.get("pricing_path", DEFAULT_PRICING_PATH), "pricing_path"),
        llm=LiveLLMConfig(provider=provider),
    )


def load_config(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> LiveRunnerConfig:
    """Load and validate a live runner configuration YAML file."""
    config_path = Path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_config(raw)


def _coerce_config(
    config: LiveRunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
) -> LiveRunnerConfig:
    if isinstance(config, LiveRunnerConfig):
        return config
    if isinstance(config, Mapping):
        return parse_config(config)
    return load_config(config)


def _resolve_repo_path(value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or path.exists():
        return path
    candidate = REPO_ROOT / path
    if candidate.exists():
        return candidate
    return path


def _create_client(config: LiveRunnerConfig) -> OpenAIWebSearchClient:
    return OpenAIWebSearchClient(
        timeout=config.timeout_sec,
        max_attempts=config.max_attempts,
    )


def _host_of(normalized_url: str) -> str | None:
    hostname = urlsplit(normalized_url).hostname
    return hostname.lower() if hostname else None


def _serialize_citation(citation: WebCitation) -> dict[str, Any]:
    return {
        "url": citation.url,
        "normalized_url": citation.normalized_url,
        "title": citation.title,
        "start_index": citation.start_index,
        "end_index": citation.end_index,
    }


def _union_length(intervals: Sequence[tuple[int, int]]) -> int:
    ordered = sorted(intervals)
    if not ordered:
        return 0
    total = 0
    current_start, current_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= current_end:
            current_end = max(current_end, end)
        else:
            total += current_end - current_start
            current_start, current_end = start, end
    total += current_end - current_start
    return total


def _cited_share(
    answer_text: str,
    target_citations: Sequence[WebCitation],
) -> tuple[int, int, float | None]:
    """Return ``(covered_chars, excluded_citations, share)`` for target citations."""
    excluded = sum(
        1
        for citation in target_citations
        if citation.start_index is None or citation.end_index is None
    )
    if not answer_text:
        return 0, excluded, None
    intervals: list[tuple[int, int]] = []
    for citation in target_citations:
        if citation.start_index is None or citation.end_index is None:
            continue
        start = max(0, citation.start_index)
        end = min(len(answer_text), citation.end_index)
        if end > start:
            intervals.append((start, end))
    covered = _union_length(intervals)
    return covered, excluded, covered / len(answer_text)


def _build_record(
    *,
    spec: QuerySpec,
    repetition: int,
    answer: WebSearchAnswer,
    model: str,
    target_url: str,
    target_host: str | None,
    pricing: PricingTable,
    wall_time_sec: float,
) -> dict[str, Any]:
    answer_text = answer.answer_text
    target_indices = [
        index
        for index, citation in enumerate(answer.citations)
        if citation.normalized_url == target_url
    ]
    target_citations = [answer.citations[index] for index in target_indices]
    first_char_index = min(
        (c.start_index for c in target_citations if c.start_index is not None),
        default=None,
    )
    covered_chars, excluded, cited_share = _cited_share(answer_text, target_citations)
    reported_model = answer.model or model
    usage = answer.usage
    return {
        "query": spec.query,
        "source": spec.source,
        "repetition": repetition,
        "answer_chars": len(answer_text),
        "answer_sha256": hashlib.sha256(answer_text.encode("utf-8")).hexdigest(),
        "citations": [_serialize_citation(citation) for citation in answer.citations],
        "target_cited": bool(target_indices),
        "site_cited": any(
            _host_of(citation.normalized_url) == target_host for citation in answer.citations
        ),
        "first_citation_position": target_indices[0] if target_indices else None,
        "first_citation_char_index": first_char_index,
        "cited_share": cited_share,
        "cited_chars": covered_chars,
        "cited_share_excluded_citations": excluded,
        "search_queries": list(answer.search_queries),
        "usage": {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
        },
        "cost_usd": execution_cost(usage, reported_model, pricing),
        "wall_time_sec": wall_time_sec,
        "model": model,
        "reported_model": reported_model,
    }


def _usage_by_model(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, tuple[int, int, int]]:
    usage: dict[str, list[int]] = {}
    for record in records:
        totals = usage.setdefault(record["reported_model"], [0, 0, 0])
        record_usage = record["usage"]
        totals[0] += record_usage["prompt_tokens"]
        totals[1] += record_usage["completion_tokens"]
        totals[2] += record_usage["total_tokens"]
    return {model: (values[0], values[1], values[2]) for model, values in usage.items()}


def _aggregate_usage(usage_by_model: Mapping[str, tuple[int, int, int]]) -> dict[str, int]:
    return {
        "prompt_tokens": sum(values[0] for values in usage_by_model.values()),
        "completion_tokens": sum(values[1] for values in usage_by_model.values()),
        "total_tokens": sum(values[2] for values in usage_by_model.values()),
    }


def _cost_for_usage(
    usage_by_model: Mapping[str, tuple[int, int, int]],
    pricing: PricingTable,
) -> float | None:
    total = 0.0
    for model in sorted(usage_by_model):
        prompt_tokens, completion_tokens, total_tokens = usage_by_model[model]
        cost = execution_cost(
            Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            ),
            model,
            pricing,
        )
        if cost is None:
            return None
        total += cost
    return total


class _JsonlWriter:
    """Write one JSON object per line and flush after every record."""

    def __init__(self, handle: TextIO) -> None:
        self._handle = handle
        self.record_count = 0

    def write(self, record: Mapping[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
        self._handle.write(line + "\n")
        self._handle.flush()
        self.record_count += 1


def _write_json_atomic(path: Path, data: Mapping[str, Any]) -> Path:
    """Write *data* atomically as pretty-printed JSON (like ``write_manifest``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def _new_run_id(started_at: datetime) -> str:
    stamp = started_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _format_error(exc: BaseException) -> str:
    message = str(exc)
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _group_by_query(records: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for record in records:
        groups.setdefault(record["query"], []).append(record)
    return groups


def _domain_distribution(
    records: Sequence[Mapping[str, Any]],
    *,
    top_n: int = TOP_DOMAINS,
) -> list[tuple[str, int]]:
    counts: Counter[str] = Counter()
    for record in records:
        for citation in record["citations"]:
            host = _host_of(citation["normalized_url"]) or "(unknown)"
            counts[host] += 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:top_n]


def _format_rate(count: int, total: int) -> str:
    if total == 0:
        return "0/0 (n/a)"
    return f"{count}/{total} ({100.0 * count / total:.1f}%)"


def _format_optional_float(value: float | None, digits: int) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def _format_cost(value: float | None) -> str:
    if value is None:
        return "null（単価未登録）"
    return f"{value:.6f}"


def build_report(manifest: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> str:
    """Render the Japanese summary report (``report.md``) from manifest and records."""
    answer_count = len(records)
    target_count = sum(1 for record in records if record["target_cited"])
    site_count = sum(1 for record in records if record["site_cited"])
    shares = [record["cited_share"] for record in records if record["cited_share"] is not None]
    share_mean = _mean(shares)
    excluded_total = sum(record["cited_share_excluded_citations"] for record in records)
    search_queries_mean = (
        sum(len(record["search_queries"]) for record in records) / answer_count
        if answer_count
        else None
    )
    usage = manifest.get("usage_total", {})
    reported_models = ", ".join(manifest.get("reported_models") or []) or "(なし)"
    share_cell = f"{_format_optional_float(share_mean, 4)}（算出対象 {len(shares)} 回答）"
    lines = [
        "# ライブ引用計測レポート（CBX ページ）",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| run_id | `{manifest['run_id']}` |",
        f"| 開始 (UTC) | {manifest['started_at']} |",
        f"| 終了 (UTC) | {manifest['finished_at']} |",
        f"| 対象ページ | {manifest['target_url']} |",
        f"| 対象サイト | {manifest['target_site']} |",
        f"| モデル（設定） | `{manifest['model']}` |",
        f"| 報告モデル | {reported_models} |",
        f"| クエリ数 | {manifest['query_count']} |",
        f"| 反復数 | {manifest['repetitions']} |",
        f"| 回答数 | {answer_count} |",
        "| usage (prompt / completion / total) | "
        f"{usage.get('prompt_tokens', 0)} / {usage.get('completion_tokens', 0)} / "
        f"{usage.get('total_tokens', 0)} |",
        f"| 費用 (USD) | {_format_cost(manifest.get('cost_usd'))} |",
        f"| 実行時間 (秒) | {manifest['wall_time_sec']:.3f} |",
        "",
        f"> {COST_NOTE}",
        "",
        "## 集計",
        "",
        "| 指標 | 値 |",
        "|---|---|",
        f"| 対象ページ引用率 | {_format_rate(target_count, answer_count)} |",
        f"| サイト引用率 | {_format_rate(site_count, answer_count)} |",
        f"| 引用シェア平均 | {share_cell} |",
        f"| 検索クエリ数平均 | {_format_optional_float(search_queries_mean, 2)} |",
        "",
        "## クエリ別結果",
        "",
        "| # | クエリ | source | 対象引用 | サイト引用 | 引用シェア平均 "
        "| 引用数平均 | 検索クエリ数平均 | 最初の対象引用位置 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    grouped = _group_by_query(records)
    if not grouped:
        lines.append("| - | (記録なし) | - | - | - | - | - | - | - |")
    for index, (query, group) in enumerate(grouped.items(), start=1):
        total = len(group)
        query_target = sum(1 for record in group if record["target_cited"])
        query_site = sum(1 for record in group if record["site_cited"])
        query_shares = [
            record["cited_share"] for record in group if record["cited_share"] is not None
        ]
        citation_mean = _mean([len(record["citations"]) for record in group])
        search_mean = _mean([len(record["search_queries"]) for record in group])
        positions = "/".join(
            "-"
            if record["first_citation_position"] is None
            else str(record["first_citation_position"])
            for record in group
        )
        safe_query = query.replace("|", "\\|")
        lines.append(
            f"| {index} | `{safe_query}` | {group[0]['source']} | "
            f"{_format_rate(query_target, total)} | {_format_rate(query_site, total)} | "
            f"{_format_optional_float(_mean(query_shares), 4)} | "
            f"{_format_optional_float(citation_mean, 2)} | "
            f"{_format_optional_float(search_mean, 2)} | {positions} |"
        )
    lines.extend(
        [
            "",
            f"## 引用されたドメイン（上位 {TOP_DOMAINS}）",
            "",
            "| ドメイン | 引用数 |",
            "|---|---|",
        ]
    )
    domains = _domain_distribution(records)
    if domains:
        lines.extend(f"| {host} | {count} |" for host, count in domains)
    else:
        lines.append("| (引用なし) | 0 |")
    lines.extend(
        [
            "",
            "## 注意",
            "",
            "- 引用シェアは対象ページ引用の `[start_index, end_index)` の和集合が"
            "回答文字数に占める割合。start_index / end_index が無い対象引用は"
            f"計算から除外した（除外 {excluded_total} 件）。",
            "- 引用 URL は回答の注釈（url_citation）に基づく。"
            "web_search の候補一覧そのものは取得できない。",
            "- 回答本文は保存せず、文字数と SHA-256 のみを `live_results.jsonl` に記録している。",
            f"- {COST_NOTE}",
            "",
        ]
    )
    return "\n".join(lines)


def run_live(
    config: LiveRunnerConfig | Mapping[str, Any] | str | os.PathLike[str],
    *,
    web_search_client: WebSearchClient | None = None,
    queries: Sequence[QuerySpec] | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> LiveRunOutcome:
    """Run the live citation measurement and write manifest/results/report.

    Args:
        config: :class:`LiveRunnerConfig` or path to a live runner YAML file.
        web_search_client: Client used instead of constructing
            :class:`OpenAIWebSearchClient` (tests inject a fake).
        queries: Optional query list replacing the queries loaded from
            ``queries_path``; target URL/site still come from that file.
        repo_root: Repository root used for Git/uv.lock environment collection.

    Returns:
        :class:`LiveRunOutcome` with run paths and the serialized manifest.

    Raises:
        Exception: Any measurement error is re-raised after
            ``live_manifest.json`` is written with an ``error`` field and the
            partial ``live_results.jsonl`` is preserved.
    """
    started_at = datetime.now(UTC)
    started_perf = time.perf_counter()
    resolved = _coerce_config(config)
    environment = collect_environment(repo_root=repo_root)
    query_path = _resolve_repo_path(resolved.queries_path)
    query_set = load_query_set(query_path)
    specs = tuple(queries) if queries is not None else query_set.queries
    if not specs:
        raise ConfigError("queries must contain at least one query")
    try:
        target_url = normalize_url(query_set.target_url)
        target_site = normalize_url(query_set.target_site)
    except ValueError as exc:
        raise ConfigError(f"invalid target_url/target_site in {query_path}: {exc}") from exc
    target_host = urlsplit(target_site).hostname
    if target_host is None:  # pragma: no cover - normalize_url guarantees a hostname
        raise ConfigError(f"invalid target_site in {query_path}: {query_set.target_site!r}")
    pricing = load_pricing(_resolve_repo_path(resolved.pricing_path))

    run_id = _new_run_id(started_at)
    run_dir = Path(resolved.experiments_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    results_path = run_dir / RESULTS_FILENAME
    manifest_path = run_dir / MANIFEST_FILENAME
    report_path = run_dir / REPORT_FILENAME
    records: list[dict[str, Any]] = []

    def build_manifest(error: str | None) -> dict[str, Any]:
        usage_by_model = _usage_by_model(records)
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "git_sha": environment["git_sha"],
            "dirty": bool(environment["dirty"]),
            "python_version": str(environment["python_version"]),
            "uv_lock_sha256": environment["uv_lock_sha256"],
            "model": resolved.model,
            "reported_models": sorted({record["reported_model"] for record in records}),
            "queries_path": resolved.queries_path,
            "query_count": len(specs),
            "repetitions": resolved.repetitions,
            "target_url": target_url,
            "target_site": target_site,
            "config": resolved.to_dict(),
            "usage_total": _aggregate_usage(usage_by_model),
            "cost_usd": _cost_for_usage(usage_by_model, pricing),
            "wall_time_sec": time.perf_counter() - started_perf,
            "cost_note": COST_NOTE,
        }
        if error is not None:
            manifest["error"] = error
        return manifest

    try:
        with results_path.open("w", encoding="utf-8") as handle:
            writer = _JsonlWriter(handle)
            client: WebSearchClient = (
                web_search_client if web_search_client is not None else _create_client(resolved)
            )
            for spec in specs:
                for repetition in range(1, resolved.repetitions + 1):
                    call_started = time.perf_counter()
                    answer = client.answer(spec.query, model=resolved.model)
                    wall_time_sec = time.perf_counter() - call_started
                    record = _build_record(
                        spec=spec,
                        repetition=repetition,
                        answer=answer,
                        model=resolved.model,
                        target_url=target_url,
                        target_host=target_host,
                        pricing=pricing,
                        wall_time_sec=wall_time_sec,
                    )
                    writer.write(record)
                    records.append(record)
        manifest = build_manifest(error=None)
        report_path.write_text(build_report(manifest, records), encoding="utf-8")
    except BaseException as exc:
        _write_json_atomic(manifest_path, build_manifest(error=_format_error(exc)))
        raise

    _write_json_atomic(manifest_path, manifest)
    return LiveRunOutcome(
        run_id=run_id,
        run_dir=run_dir,
        manifest_path=manifest_path,
        results_path=results_path,
        report_path=report_path,
        manifest=manifest,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the live citation measurement (issue #3).")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"live runner configuration YAML (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the configuration and query set without calling the API",
    )
    return parser


def _dry_run(config_path: str) -> int:
    config = load_config(config_path)
    query_set = load_query_set(_resolve_repo_path(config.queries_path))
    target_url = normalize_url(query_set.target_url)
    target_site = normalize_url(query_set.target_site)
    planned = len(query_set.queries) * config.repetitions
    print(
        f"dry_run=true model={config.model} queries_path={config.queries_path} "
        f"queries={len(query_set.queries)} repetitions={config.repetitions} "
        f"planned_answers={planned} target_url={target_url} target_site={target_site}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``uv run python benchmarks/live/runner.py --config ...``."""
    args = build_parser().parse_args(argv)
    try:
        if args.dry_run:
            return _dry_run(args.config)
        outcome = run_live(args.config)
    except Exception as exc:
        print(f"live runner error: {_format_error(exc)}", file=sys.stderr)
        return 1
    print(
        f"run_id={outcome.run_id} manifest={outcome.manifest_path} "
        f"results={outcome.results_path} report={outcome.report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
