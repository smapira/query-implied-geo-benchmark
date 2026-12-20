#!/usr/bin/env python3
"""Verify SHA-256 provenance of vendored files against ``UPSTREAM.md``.

The manifest is the Markdown table in ``third_party/geo_optim/UPSTREAM.md``
whose header starts with ``path | upstream_path | sha256 | commit | acquired |
modification | note``. The script exits 0 when every recorded file exists and
matches its SHA-256 (and no unlisted vendored files are present), otherwise it
prints the affected paths and exits 1.

Line endings: upstream ``LICENSE`` uses CRLF. Worktree copies may normalize it
to LF, so when the raw SHA-256 differs the script retries with every newline
converted to CRLF. This tolerates newline-only differences and still detects
content changes.

Run from the repository root::

    uv run python tools/verify_provenance.py

For tests and ad-hoc checks, override ``--root`` and/or ``--manifest`` (or pass
``root`` / ``manifest`` to :func:`verify_provenance`).
"""

from __future__ import annotations

import argparse
import hashlib
import re
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO_ROOT / "third_party" / "geo_optim"
MANIFEST_FILENAME = "UPSTREAM.md"

MANIFEST_COLUMNS = (
    "path",
    "upstream_path",
    "sha256",
    "commit",
    "acquired",
    "modification",
    "note",
)
ALLOWED_MODIFICATIONS = frozenset({"none", "imports_adjusted", "extracted"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
_IGNORED_DIR_NAMES = frozenset({"__pycache__"})


class ManifestError(ValueError):
    """Raised when the provenance manifest cannot be parsed."""


def _strip_backticks(cell: str) -> str:
    if len(cell) >= 2 and cell.startswith("`") and cell.endswith("`"):
        return cell[1:-1].strip()
    return cell


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        raise ManifestError(f"not a Markdown table row: {line!r}")
    cells = [cell.strip() for cell in stripped[1:-1].split("|")]
    return [_strip_backticks(cell) for cell in cells]


def parse_manifest(manifest_path: Path) -> list[dict[str, str]]:
    """Parse the provenance table from *manifest_path*.

    Raises:
        ManifestError: If the table cannot be found or is malformed.
        OSError: If *manifest_path* cannot be read.
    """
    lines = manifest_path.read_text(encoding="utf-8").splitlines()
    header_index: int | None = None
    for index, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        try:
            cells = _split_table_row(line)
        except ManifestError:
            continue
        if tuple(cells) == MANIFEST_COLUMNS:
            header_index = index
            break
    if header_index is None:
        columns = ", ".join(MANIFEST_COLUMNS)
        raise ManifestError(f"manifest table with columns ({columns}) not found in {manifest_path}")

    entries: list[dict[str, str]] = []
    for line_number, line in enumerate(lines[header_index + 1 :], start=header_index + 2):
        if not line.strip().startswith("|"):
            break
        cells = _split_table_row(line)
        if all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells):
            continue
        if len(cells) != len(MANIFEST_COLUMNS):
            raise ManifestError(
                f"malformed manifest row at line {line_number} of {manifest_path}: "
                f"expected {len(MANIFEST_COLUMNS)} columns, got {len(cells)}"
            )
        entries.append(dict(zip(MANIFEST_COLUMNS, cells, strict=True)))
    if not entries:
        raise ManifestError(f"manifest table is empty in {manifest_path}")
    return entries


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of *path*."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file_crlf_normalized(path: Path) -> str:
    """Return the SHA-256 digest of *path* with every newline converted to CRLF."""
    data = path.read_bytes()
    normalized = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return hashlib.sha256(normalized).hexdigest()


def _validate_entry(entry: dict[str, str]) -> list[str]:
    relative_path = entry["path"]
    failures: list[str] = []
    path = Path(relative_path)
    if not relative_path or path.is_absolute() or ".." in path.parts:
        failures.append(f"{relative_path!r}: invalid relative path")
    if not _SHA256_RE.fullmatch(entry["sha256"]):
        failures.append(f"{relative_path}: invalid sha256 value: {entry['sha256']!r}")
    if entry["modification"] not in ALLOWED_MODIFICATIONS:
        failures.append(f"{relative_path}: unknown modification type: {entry['modification']!r}")
    return failures


def _resolve_paths(root: Path | str | None, manifest: Path | str | None) -> tuple[Path, Path]:
    root_path = Path(root) if root is not None else DEFAULT_ROOT
    manifest_path = Path(manifest) if manifest is not None else root_path / MANIFEST_FILENAME
    return root_path, manifest_path


def verify_provenance(
    root: Path | str | None = None,
    manifest: Path | str | None = None,
) -> list[str]:
    """Return a list of provenance failures (empty when everything matches).

    ``root`` defaults to ``third_party/geo_optim`` and ``manifest`` defaults to
    ``<root>/UPSTREAM.md``, so both can be overridden independently.
    """
    root_path, manifest_path = _resolve_paths(root, manifest)
    if not root_path.is_dir():
        return [f"vendored root not found: {root_path}"]
    try:
        entries = parse_manifest(manifest_path)
    except (ManifestError, OSError) as exc:
        return [str(exc)]

    failures: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        relative_path = entry["path"]
        if relative_path in seen:
            failures.append(f"{relative_path}: duplicate manifest entry")
            continue
        seen.add(relative_path)
        entry_failures = _validate_entry(entry)
        if entry_failures:
            failures.extend(entry_failures)
            continue
        file_path = root_path / relative_path
        if not file_path.is_file():
            failures.append(f"{relative_path}: missing file")
            continue
        actual = sha256_file(file_path)
        if actual != entry["sha256"] and sha256_file_crlf_normalized(file_path) != entry["sha256"]:
            failures.append(
                f"{relative_path}: sha256 mismatch (expected {entry['sha256']}, got {actual})"
            )

    ignored_manifests = {
        manifest_path.resolve(),
        (root_path / MANIFEST_FILENAME).resolve(),
    }
    for path in sorted(root_path.rglob("*")):
        if not path.is_file() or path.resolve() in ignored_manifests:
            continue
        relative = path.relative_to(root_path)
        if any(part in _IGNORED_DIR_NAMES or part.startswith(".") for part in relative.parts):
            continue
        relative_posix = relative.as_posix()
        if relative_posix not in seen:
            failures.append(f"{relative_posix}: file is not recorded in the manifest")
    return failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify vendored file SHA-256 values against UPSTREAM.md."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="vendored root directory (default: third_party/geo_optim)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="provenance manifest path (default: <root>/UPSTREAM.md)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root_path, manifest_path = _resolve_paths(args.root, args.manifest)
    failures = verify_provenance(root=root_path, manifest=manifest_path)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print(f"OK: vendored files under {root_path} match {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
