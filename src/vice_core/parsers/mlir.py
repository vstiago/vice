"""Pure parser for MLIR textual IR with ``--mlir-print-debuginfo`` location tracking.

Handles:
- Inline locations: ``loc("file.mlir":10:5)`` and ``loc("file.mlir":10:5 to 12:1)``
- Aliased locations: ``#loc3 = loc("file.mlir":10:5)`` referenced by ``loc(#loc3)``
- Composite locations: ``loc(fused[#loc1, #loc2])``, ``loc(callsite(#loc1 at #loc2))``,
  and ``loc("name"(#loc1))`` (named locations)
- Function/kernel definitions (``func.func``, ``llvm.func``, ``gpu.func``) and basic
  block labels (``^bb0:``)
- Optional stripping of trailing ``loc(...)`` annotations and ``#locN = loc(...)``
  definitions when ``filter_directives=True``

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re

from vice_core.parsers._common import (
    ParsedAssembly,
    build_ordered_file_table,
    finalize_parsed_assembly,
    normalize_path,
)
from vice_core.schema import AsmLine, LineKind

# `#loc12 = loc(...)` alias definitions at the bottom of MLIR dumps.
_LOC_ALIAS_DEF_RE = re.compile(r"^\s*(?P<alias>#loc\d*)\s*=\s*loc\((?P<body>.*)\)\s*$")

# File-line-col inside a loc(...): `"path/to/file.mlir":12:5`
_FILE_LOC_RE = re.compile(r'"(?P<file>(?:[^"\\]|\\.)+)":(?P<line>\d+)(?::\d+)?')

# Reference to a `#loc` alias inside a loc(...) body.
_ALIAS_REF_RE = re.compile(r"#loc\d*")

# Trailing ` loc(...)` annotation on an MLIR operation line.
# Matches balanced single-level or nested parentheses up to end of line.
_TRAILING_LOC_RE = re.compile(r"\s+loc\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\s*$")

# Function / kernel / module header lines.
_FUNC_HEADER_RE = re.compile(r"^\s*(?:func\.func|llvm\.func|gpu\.func|spirv\.func|tt\.func)\b")
_BLOCK_LABEL_RE = re.compile(r"^\s*\^[A-Za-z0-9_$.-]+(?:\([^)]*\))?:\s*(?://.*)?$")
_MODULE_WRAPPER_RE = re.compile(r"^\s*(?:module\b.*\{|\})\s*$")
_ATTR_OR_TYPE_ALIAS_RE = re.compile(r"^\s*#[A-Za-z0-9_$.-]+\s*=|^\s*![A-Za-z0-9_$.-]+\s*=")


def _resolve_loc_body(
    body: str,
    aliases: dict[str, tuple[str, int]],
    raw_aliases: dict[str, str],
    seen: set[str] | None = None,
) -> tuple[str, int] | None:
    """Resolve an MLIR ``loc(...)`` body to ``(file_path, 1-based line)`` if present."""
    m = _FILE_LOC_RE.search(body)
    if m is not None:
        return m.group("file").replace('\\"', '"'), int(m.group("line"))

    visited = seen if seen is not None else set()
    for ref_m in _ALIAS_REF_RE.finditer(body):
        alias = ref_m.group(0)
        if alias in aliases:
            return aliases[alias]
        if alias in raw_aliases and alias not in visited:
            visited.add(alias)
            resolved = _resolve_loc_body(raw_aliases[alias], aliases, raw_aliases, visited)
            if resolved is not None:
                aliases[alias] = resolved
                return resolved
    return None


def _collect_loc_aliases(
    raw_lines: list[str],
) -> tuple[dict[str, tuple[str, int]], dict[str, str]]:
    """Pre-scan ``#locN = loc(...)`` definitions at the end of an MLIR module."""
    raw_aliases: dict[str, str] = {}
    for line in raw_lines:
        m = _LOC_ALIAS_DEF_RE.match(line)
        if m is not None:
            raw_aliases[m.group("alias")] = m.group("body")

    resolved: dict[str, tuple[str, int]] = {}
    for alias, body in raw_aliases.items():
        if alias not in resolved:
            loc = _resolve_loc_body(body, resolved, raw_aliases, {alias})
            if loc is not None:
                resolved[alias] = loc
    return resolved, raw_aliases


def _normalize_mlir_file(path: str, primary_file: str | None) -> str:
    norm = normalize_path(path)
    if norm == "<stdin>" or norm.endswith("/<stdin>") or norm.endswith("\\<stdin>"):
        return normalize_path(primary_file) if primary_file else "<stdin>"
    return norm


def parse_mlir(
    raw_text: str,
    *,
    source_path: str | None = None,
    filter_directives: bool = True,
    filter_comments: bool = False,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse MLIR textual IR into a :class:`ParsedAssembly`."""
    raw_lines = raw_text.replace("\r\n", "\n").splitlines()
    aliases, raw_aliases = _collect_loc_aliases(raw_lines)

    entries: list[tuple[str, LineKind, str | None, int | None]] = []
    seen_paths: list[str] = []

    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped:
            continue

        # `#locN = loc(...)` definitions are debug metadata.
        if _LOC_ALIAS_DEF_RE.match(raw):
            if not filter_directives:
                entries.append((raw.rstrip(), "directive", None, None))
            continue

        # Line comments (`// ...`).
        if stripped.startswith("//"):
            if not filter_comments:
                entries.append((raw.rstrip(), "comment", None, None))
            continue

        # Extract trailing `loc(...)` before optionally stripping it from display text.
        loc_path: str | None = None
        loc_line: int | None = None
        display = raw.rstrip()
        loc_m = _TRAILING_LOC_RE.search(display)
        if loc_m is not None:
            loc_expr = loc_m.group(0).strip()
            if loc_expr.startswith("loc(") and loc_expr.endswith(")"):
                resolved = _resolve_loc_body(loc_expr[4:-1], aliases, raw_aliases)
                if resolved is not None:
                    loc_path = _normalize_mlir_file(resolved[0], source_path)
                    loc_line = resolved[1] if resolved[1] > 0 else None
                    if loc_path not in seen_paths:
                        seen_paths.append(loc_path)
            if filter_directives:
                display = display[: loc_m.start()].rstrip()

        if _FUNC_HEADER_RE.match(display) or _BLOCK_LABEL_RE.match(display):
            kind: LineKind = "label"
        elif _MODULE_WRAPPER_RE.match(display) or _ATTR_OR_TYPE_ALIAS_RE.match(display):
            kind = "directive"
        else:
            kind = "instruction"
        entries.append((display, kind, loc_path, loc_line))

    files, path_to_id = build_ordered_file_table(seen_paths, source_path)

    out_lines: list[AsmLine] = []
    for idx, (text, kind, loc_path, loc_line) in enumerate(entries[:max_lines], start=1):
        fid = path_to_id.get(loc_path) if loc_path is not None else None
        out_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=kind,
                source_file_id=fid if loc_line is not None else None,
                source_line=loc_line if fid is not None else None,
            )
        )

    return finalize_parsed_assembly(
        out_lines,
        files,
        max_lines=max_lines,
        already_truncated=len(entries) > max_lines,
    )
