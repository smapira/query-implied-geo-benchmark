#!/usr/bin/env python3
"""Check cross-document consistency of the Markdown documentation.

Run from the repository root::

    uv run python tools/check_docs_consistency.py

Standard library only; no network access. Exit code 0 when there is no
violation, 1 otherwise (each violation is printed as
``FAIL: <kind>: <file>:<line>: <message>``). ``--root`` overrides the
repository root (used by tests).

Target files (relative to the repository root): ``AGENTS.md``, ``README.md``,
``documents/*.md`` and ``docs/**/*.md``. ``THIRD_PARTY_NOTICES.md``,
``third_party/`` (e.g. ``third_party/geo_optim/UPSTREAM.md``) and other
generated or vendored files are out of scope.

Checks
------
1. **Relative links** ``[text](path)`` / ``[text](path#anchor)``: the target
   file must exist, resolved relative to the file that contains the link.
   Excluded targets: external URLs (``http(s)://``, ``mailto:``), anchor-only
   links (``#...``), site-absolute paths (``/...``), generated/untracked
   outputs (``experiments/``, ``.cassettes/``), and anything containing a
   placeholder or ellipsis marker (``<``, ``>``, ``*``, ``{``, ``}``, ``...``,
   ``…``, whitespace). Images (``![...](...)``) and fenced code blocks are
   not checked.
2. **Backticked repository paths**: inline code spans starting with
   ``benchmarks/``, ``src/qigeo/``, ``configs/``, ``tools/``, ``tests/``,
   ``documents/``, ``docs/`` or ``third_party/`` must exist. Excluded:

   - tokens with placeholders, globs, ellipses or whitespace (``<run_id>``,
     ``configs/*.yaml``, ``benchmarks/...``, ``runner.py --config ...``): they
     are templates or command lines, not paths;
   - ``::symbol`` and ``:line`` / ``:start-end`` suffixes (the file part is
     checked after stripping the suffix);
   - ``docs/GEO/...``: files of the upstream GEO-optim/GEO repository;
   - ``src/`` is narrowed to ``src/qigeo/`` because ``src/utils.py``,
     ``src/geo_functions.py`` etc. in the docs name upstream GEO files, not
     this repository's package;
   - files that are planned deliverables of not-yet-started tasks recorded in
     ``documents/schedule.md`` §2.3 (``PLANNED_OUTPUTS``);
   - a line that mentions 削除: historical mention of a removed path;
   - ``experiments/`` and ``.cassettes/`` (gitignored generated output) and
     anything outside the prefixes above.

   Fenced code blocks are not checked.
3. **Section references**: ``§N`` / ``§N.M`` / ``§N.M.K`` inside
   ``docs/live-validation-protocol.md`` must match an existing heading
   (``## N.``, ``### N.M ...``, ``#### N.M.K ...``) of that document. When the
   same line names another Markdown document before the ``§`` (for example
   ``README.md`` §12.4), the number is resolved against that document's
   headings instead. Section references in other files are out of scope.
4. **Issue lists**:

   - every issue number of ``documents/schedule.md`` §2.3 (the S table, its
     heading and its notes) must appear in ``AGENTS.md`` §3.4 (closed or open
     blocks); ranges like ``#17〜#22`` are expanded;
   - the issues of an S table row whose status column is ``完了`` must appear
     in the closed-issue portion of ``AGENTS.md`` §3.4, and the issues of any
     other S table row must appear in its open-issue portion (the lines from
     the first line starting with ``オープン`` to the end of the section);
   - every open issue of ``AGENTS.md`` §3.4 must be named in
     ``documents/schedule.md`` §2.3;
   - the issue numbers of ``documents/schedule.md`` §2.2 (the R table) must
     appear in the closed-issue portion of ``AGENTS.md`` §3.4;
   - every issue number in ``AGENTS.md`` §3.5 must be one of the open issues
     of §3.4.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENTS_RELPATH = Path("AGENTS.md")
SCHEDULE_RELPATH = Path("documents") / "schedule.md"
PROTOCOL_RELPATH = Path("docs") / "live-validation-protocol.md"

PATH_PREFIXES = (
    "benchmarks/",
    "src/qigeo/",
    "configs/",
    "tools/",
    "tests/",
    "documents/",
    "docs/",
    "third_party/",
)
IGNORED_TARGET_PREFIXES = ("experiments/", ".cassettes/", "docs/GEO/")
PLANNED_OUTPUTS = frozenset(
    {
        "configs/geobench-qi-geo.yaml",
    }
)
_PLACEHOLDER_MARKERS = ("<", ">", "*", "{", "}", "...", "…", " ", "\t")

_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)]+)\)")
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_HEADING_RE = re.compile(r"^#{2,4}\s+(\d+(?:\.\d+)*)(?:[.\s]|$)")
_SECTION_REF_RE = re.compile(r"§\s*(\d+(?:\.\d+)*)")
_MD_PATH_RE = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_./-]*\.md)")
_LINE_REF_RE = re.compile(r":\d+(?:-\d+)?(?:/[\d-]+)*$")
_ISSUE_RANGE_RE = re.compile(r"#(\d+)\s*[〜～~]\s*#(\d+)")
_ISSUE_RE = re.compile(r"#(\d+)")
_FENCE_PREFIXES = ("```", "~~~")


@dataclass(frozen=True)
class Violation:
    """One documentation inconsistency."""

    kind: str
    file: str
    line: int
    message: str

    def format(self) -> str:
        return f"{self.kind}: {self.file}:{self.line}: {self.message}"


def _read_lines_with_fences(path: Path) -> list[tuple[str, bool]]:
    """Return ``(line, in_fence)`` for every line of *path*."""
    result: list[tuple[str, bool]] = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith(_FENCE_PREFIXES):
            result.append((line, True))
            in_fence = not in_fence
            continue
        result.append((line, in_fence))
    return result


def _iter_outside_fences(path: Path) -> Iterator[tuple[int, str]]:
    for line_no, (line, in_fence) in enumerate(_read_lines_with_fences(path), start=1):
        if not in_fence:
            yield line_no, line


def target_documents(root: Path) -> list[Path]:
    """Return the target Markdown documents of *root* as relative paths."""
    relatives = [Path("AGENTS.md"), Path("README.md")]
    for pattern in ("documents/*.md", "docs/**/*.md"):
        relatives.extend(sorted(path.relative_to(root) for path in root.glob(pattern)))
    return [rel for rel in relatives if (root / rel).is_file()]


def _has_placeholder(token: str) -> bool:
    return any(marker in token for marker in _PLACEHOLDER_MARKERS)


def _check_links(root: Path, rel: Path) -> list[Violation]:
    violations: list[Violation] = []
    for line_no, line in _iter_outside_fences(root / rel):
        for match in _LINK_RE.finditer(line):
            target = match.group(2).strip()
            if target.startswith(("http://", "https://", "mailto:", "#", "/")):
                continue
            if _has_placeholder(target) or target.startswith(IGNORED_TARGET_PREFIXES):
                continue
            path_part = target.split("#", 1)[0]
            if not path_part:
                continue
            if not (root / rel.parent / path_part).exists():
                violations.append(
                    Violation(
                        "リンク切れ", rel.as_posix(), line_no, f"missing link target: {target}"
                    )
                )
    return violations


def _path_token_to_check(token: str) -> str | None:
    """Return the repository path to verify, or ``None`` when excluded."""
    cleaned = token.strip()
    if not cleaned.startswith(PATH_PREFIXES):
        return None
    if _has_placeholder(cleaned) or cleaned.startswith(IGNORED_TARGET_PREFIXES):
        return None
    cleaned = cleaned.split("::", 1)[0]
    cleaned = _LINE_REF_RE.sub("", cleaned)
    if cleaned in PLANNED_OUTPUTS:
        return None
    return cleaned


def _check_backtick_paths(root: Path, rel: Path) -> list[Violation]:
    violations: list[Violation] = []
    for line_no, line in _iter_outside_fences(root / rel):
        if "削除" in line:
            continue
        for match in _CODE_SPAN_RE.finditer(line):
            path = _path_token_to_check(match.group(1))
            if path is None:
                continue
            if not (root / path).exists():
                violations.append(
                    Violation("パス無し", rel.as_posix(), line_no, f"missing path: {path}")
                )
    return violations


def _document_headings(root: Path, rel: Path) -> set[str]:
    headings: set[str] = set()
    for _, line in _iter_outside_fences(root / rel):
        match = _HEADING_RE.match(line)
        if match:
            headings.add(match.group(1))
    return headings


def _referenced_document(root: Path, source: Path, prefix: str) -> Path:
    """Return the document a ``§`` reference on *prefix* points to."""
    mentions = _MD_PATH_RE.findall(prefix)
    if not mentions:
        return source
    candidate = Path(mentions[-1])
    source_resolved = (root / source).resolve()
    for base in (root, root / source.parent):
        resolved = (base / candidate).resolve()
        if resolved.is_file() and resolved != source_resolved:
            return resolved.relative_to(root.resolve())
    return source


def _check_section_refs(root: Path, rel: Path) -> list[Violation]:
    violations: list[Violation] = []
    heading_cache: dict[Path, set[str]] = {rel: _document_headings(root, rel)}
    for line_no, line in _iter_outside_fences(root / rel):
        for match in _SECTION_REF_RE.finditer(line):
            number = match.group(1)
            target = _referenced_document(root, rel, line[: match.start()])
            headings = heading_cache.get(target)
            if headings is None:
                headings = _document_headings(root, target)
                heading_cache[target] = headings
            if number not in headings:
                violations.append(
                    Violation(
                        "節参照",
                        rel.as_posix(),
                        line_no,
                        f"§{number} is not a heading of {target.as_posix()}",
                    )
                )
    return violations


def _issue_numbers(text: str) -> set[int]:
    """Collect ``#NN`` issues from *text*, expanding ``#a〜#b`` ranges."""
    numbers: set[int] = set()
    for start, end in _ISSUE_RANGE_RE.findall(text):
        low, high = sorted((int(start), int(end)))
        numbers.update(range(low, high + 1))
    for raw in _ISSUE_RE.findall(_ISSUE_RANGE_RE.sub(" ", text)):
        numbers.add(int(raw))
    return numbers


def _format_issues(numbers: Sequence[int]) -> str:
    return ", ".join(f"#{number}" for number in numbers)


def _section_lines(lines: list[tuple[str, bool]], number: str) -> tuple[int, list[str]]:
    """Return the 1-based heading line and the lines of section *number*.

    The returned lines include the heading itself and stop before the next
    heading of the same or a higher level.
    """
    for index, (line, in_fence) in enumerate(lines):
        if in_fence:
            continue
        match = re.match(r"^(#{2,4})\s+" + re.escape(number) + r"(?:[.\s]|$)", line)
        if not match:
            continue
        level = len(match.group(1))
        body: list[str] = [line]
        for next_line, next_in_fence in lines[index + 1 :]:
            if not next_in_fence:
                heading = re.match(r"^(#{1,6})\s+", next_line)
                if heading and len(heading.group(1)) <= level:
                    break
            body.append(next_line)
        return index + 1, body
    raise ValueError(f"heading {number} not found")


def _s_table_rows(section: Sequence[str]) -> list[tuple[bool, set[int]]]:
    """Return ``(done, issues)`` for every ``| S<N> | status | ... |`` row."""
    rows: list[tuple[bool, set[int]]] = []
    for line in section:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 3 or not re.fullmatch(r"S\d+", cells[0]):
            continue
        rows.append((cells[1] == "完了", _issue_numbers(" ".join(cells[2:]))))
    return rows


def _check_issue_lists(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for rel in (AGENTS_RELPATH, SCHEDULE_RELPATH):
        if not (root / rel).is_file():
            return [Violation("issue 一覧", rel.as_posix(), 0, "file not found")]

    agents_lines = _read_lines_with_fences(root / AGENTS_RELPATH)
    agents_heading_line, agents_section = _section_lines(agents_lines, "3.4")
    split = next(
        (i for i, line in enumerate(agents_section) if line.startswith("オープン")),
        None,
    )
    if split is None:
        return [
            Violation(
                "issue 一覧",
                AGENTS_RELPATH.as_posix(),
                agents_heading_line,
                "§3.4 にオープン issue 一覧（行頭が「オープン」の行）が見つからない",
            )
        ]
    agents_closed = _issue_numbers("\n".join(agents_section[:split]))
    agents_open = _issue_numbers("\n".join(agents_section[split:]))

    priority_heading_line, priority_section = _section_lines(agents_lines, "3.5")
    priority_issues = _issue_numbers("\n".join(priority_section))

    schedule_lines = _read_lines_with_fences(root / SCHEDULE_RELPATH)
    r_heading_line, r_section = _section_lines(schedule_lines, "2.2")
    r_issues = _issue_numbers("\n".join(r_section))
    s_heading_line, s_section = _section_lines(schedule_lines, "2.3")
    s_issues = _issue_numbers("\n".join(s_section))

    s_done: set[int] = set()
    s_pending: set[int] = set()
    for done, row_issues in _s_table_rows(s_section):
        (s_done if done else s_pending).update(row_issues)

    extra_in_schedule = sorted(s_issues - agents_open - agents_closed)
    if extra_in_schedule:
        violations.append(
            Violation(
                "issue 一覧",
                SCHEDULE_RELPATH.as_posix(),
                s_heading_line,
                "schedule.md §2.3 の issue が AGENTS.md §3.4 のどちらにも無い: "
                + _format_issues(extra_in_schedule),
            )
        )

    done_not_closed = sorted(s_done - agents_closed)
    if done_not_closed:
        violations.append(
            Violation(
                "issue 一覧",
                SCHEDULE_RELPATH.as_posix(),
                s_heading_line,
                "§2.3（S 表）で完了の issue が AGENTS.md §3.4 の完了済み一覧に無い: "
                + _format_issues(done_not_closed),
            )
        )

    pending_not_open = sorted(s_pending - agents_open)
    if pending_not_open:
        violations.append(
            Violation(
                "issue 一覧",
                SCHEDULE_RELPATH.as_posix(),
                s_heading_line,
                "§2.3（S 表）で未完了の issue が AGENTS.md §3.4 のオープン一覧に無い: "
                + _format_issues(pending_not_open),
            )
        )

    open_not_in_schedule = sorted(agents_open - s_issues)
    if open_not_in_schedule:
        violations.append(
            Violation(
                "issue 一覧",
                AGENTS_RELPATH.as_posix(),
                agents_heading_line,
                "AGENTS.md §3.4 のオープン issue が schedule.md §2.3 に無い: "
                + _format_issues(open_not_in_schedule),
            )
        )

    missing_closed = sorted(r_issues - agents_closed)
    if missing_closed:
        violations.append(
            Violation(
                "issue 一覧",
                SCHEDULE_RELPATH.as_posix(),
                r_heading_line,
                "§2.2（R 表）の issue が AGENTS.md §3.4 の完了済み一覧に無い: "
                + _format_issues(missing_closed),
            )
        )

    not_in_open = sorted(priority_issues - agents_open)
    if not_in_open:
        violations.append(
            Violation(
                "issue 一覧",
                AGENTS_RELPATH.as_posix(),
                priority_heading_line,
                "§3.5 の issue が §3.4 のオープン一覧に無い: " + _format_issues(not_in_open),
            )
        )
    return violations


def check_docs_consistency(root: Path | str | None = None) -> list[Violation]:
    """Return the documentation inconsistencies under *root* (empty when clean)."""
    root_path = Path(root).resolve() if root is not None else REPO_ROOT
    violations: list[Violation] = []
    for rel in target_documents(root_path):
        violations.extend(_check_links(root_path, rel))
        violations.extend(_check_backtick_paths(root_path, rel))
    if (root_path / PROTOCOL_RELPATH).is_file():
        violations.extend(_check_section_refs(root_path, PROTOCOL_RELPATH))
    else:
        violations.append(Violation("節参照", PROTOCOL_RELPATH.as_posix(), 0, "file not found"))
    violations.extend(_check_issue_lists(root_path))
    return violations


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Check Markdown documentation consistency (relative links, backticked "
            "repository paths, section references, issue lists)."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="repository root (default: this repository)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    violations = check_docs_consistency(root=root)
    if violations:
        for violation in violations:
            print(f"FAIL: {violation.format()}")
        print(f"{len(violations)} violation(s) found")
        return 1
    documents = target_documents(root)
    print(
        f"OK: {len(documents)} documents checked under {root}, 0 violations "
        "(relative links, backticked paths, section refs, issue lists)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
