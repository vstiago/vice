"""Pure parser for LLVM ``-mllvm -print-after-all`` optimization pass dumps.

Parses stderr dumps from Clang/LLVM into ordered :class:`OptPass` snapshots,
optionally filters out no-op passes that left the IR unchanged, strips verbose
module metadata/attributes, demangles C++ symbols, and computes per-pass
semantic diffs (``+``/``-``/``~``) relative to the preceding pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.diff import DiffCue, semantic_diff

# Matches both modern LLVM (`; *** IR Dump After SROAPass on foo ***`)
# and older LLVM (`*** IR Dump After SROAPass ***`).
_PASS_HEADER_RE = re.compile(r"^\s*;?\s*\*\*\*\s+IR Dump After\s+(.+?)\s*\*\*\*\s*$")
# Matches MLIR (`// -----// IR Dump After Canonicalizer (canonicalize) //----- //`).
_MLIR_PASS_HEADER_RE = re.compile(r"^\s*//\s*-+//\s*IR Dump After\s+(.+?)\s*//-+\s*//\s*$")
_PASS_SCOPE_RE = re.compile(r"^(?P<name>.+?)\s+on\s+(?P<scope>.+?)\s*$")
_MLIR_OP_SCOPE_RE = re.compile(
    r"^(?P<name>.+?)\s+\((?:'[^']+'\s+operation:\s*(?P<scope>[^)]+))\)\s*$"
)
_IR_SYMBOL_RE = re.compile(r'@(?:"(?P<quoted>(?:[^"\\]|\\.)+)"|(?P<bare>[A-Za-z0-9_.$-]+))')

_METADATA_PREFIXES: tuple[str, ...] = (
    "; ModuleID =",
    "source_filename =",
    "target datalayout =",
    "target triple =",
    "attributes #",
    "!",
)


@dataclass(frozen=True)
class OptPass:
    """Single LLVM or MLIR optimization pass snapshot and diff against the previous pass."""

    index: int
    raw_index: int
    name: str
    scope: str
    changed: bool
    ir_lines: tuple[str, ...]
    diff_cues: dict[int, DiffCue]
    added: int
    removed: int
    modified: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "raw_index": self.raw_index,
            "name": self.name,
            "scope": self.scope,
            "changed": self.changed,
            "ir_lines": list(self.ir_lines),
            "diff_cues": {str(k): v for k, v in self.diff_cues.items()},
            "added": self.added,
            "removed": self.removed,
            "modified": self.modified,
        }


@dataclass(frozen=True)
class OptPipelineResult:
    """Structured result for ``vice passes`` CLI and ``opt_pipeline`` JSON-RPC."""

    ok: bool
    passes: tuple[OptPass, ...] = ()
    total_raw_passes: int = 0
    changed_only: bool = True
    truncated: bool = False
    compile_ms: int = 0
    compiler: str = ""
    args: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "passes": [p.to_dict() for p in self.passes],
            "total_raw_passes": self.total_raw_passes,
            "changed_only": self.changed_only,
            "truncated": self.truncated,
            "compile_ms": self.compile_ms,
            "compiler": self.compiler,
            "args": list(self.args),
            "error": self.error,
        }


def _split_pass_header(header_body: str) -> tuple[str, str]:
    body = header_body.strip()
    m = _PASS_SCOPE_RE.match(body)
    if m is not None:
        return m.group("name").strip(), m.group("scope").strip()
    mlir_m = _MLIR_OP_SCOPE_RE.match(body)
    if mlir_m is not None:
        return mlir_m.group("name").strip(), mlir_m.group("scope").strip()
    return body, "[module]"


def _clean_pass_lines(raw_lines: list[str], *, strip_metadata: bool) -> list[str]:
    out: list[str] = []
    for raw in raw_lines:
        stripped = raw.strip()
        if strip_metadata:
            if not stripped:
                # Collapse multiple consecutive blank lines to at most one.
                if out and out[-1] != "":
                    out.append("")
                continue
            if stripped.startswith(_METADATA_PREFIXES):
                continue
            if stripped.startswith("; Function Attrs:"):
                continue
            if stripped.startswith("declare "):
                continue
        out.append(raw.rstrip())

    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    return out


def _demangle_blocks(
    blocks: list[tuple[str, str, list[str]]],
    demangler: Demangler,
) -> list[tuple[str, str, list[str]]]:
    mangled: set[str] = set()
    for _, scope, lines in blocks:
        clean_scope = scope.strip("() ")
        if is_mangled(clean_scope):
            mangled.add(clean_scope)
        for line in lines:
            for match in _IR_SYMBOL_RE.finditer(line):
                sym = match.group("quoted") or match.group("bare") or ""
                if is_mangled(sym):
                    mangled.add(sym)

    if not mangled:
        return blocks

    resolved = demangler.demangle_many(sorted(mangled))
    if not resolved:
        return blocks

    def _sub_sym(match: re.Match[str]) -> str:
        quoted = match.group("quoted")
        bare = match.group("bare")
        sym = quoted if quoted is not None else (bare or "")
        dem = resolved.get(sym)
        if not dem or dem == sym:
            return match.group(0)
        return f'@"{dem}"'

    out: list[tuple[str, str, list[str]]] = []
    for name, scope, lines in blocks:
        clean_scope = scope.strip("() ")
        dem_scope = resolved.get(clean_scope, clean_scope)
        new_scope = f"({dem_scope})" if scope.startswith("(") and scope.endswith(")") else dem_scope
        new_lines = [_IR_SYMBOL_RE.sub(_sub_sym, ln) for ln in lines]
        out.append((name, new_scope, new_lines))
    return out


def parse_opt_pipeline(
    raw_stderr: str,
    *,
    changed_only: bool = True,
    strip_metadata: bool = True,
    demangle: bool = True,
    demangler: Demangler | None = None,
    max_passes: int = 200,
) -> tuple[list[OptPass], int, bool]:
    """Parse Clang/LLVM ``-print-after-all`` output into ordered :class:`OptPass` items.

    Returns ``(passes, total_raw_passes, truncated)``.
    """
    raw_blocks: list[tuple[str, str, list[str]]] = []
    cur_name: str | None = None
    cur_scope = "[module]"
    cur_lines: list[str] = []

    for line in raw_stderr.replace("\r\n", "\n").splitlines():
        m = _PASS_HEADER_RE.match(line) or _MLIR_PASS_HEADER_RE.match(line)
        if m is not None:
            if cur_name is not None:
                cleaned = _clean_pass_lines(cur_lines, strip_metadata=strip_metadata)
                raw_blocks.append((cur_name, cur_scope, cleaned))
            cur_name, cur_scope = _split_pass_header(m.group(1))
            cur_lines = []
        elif cur_name is not None:
            cur_lines.append(line)

    if cur_name is not None:
        cleaned = _clean_pass_lines(cur_lines, strip_metadata=strip_metadata)
        raw_blocks.append((cur_name, cur_scope, cleaned))

    total_raw = len(raw_blocks)
    if not raw_blocks:
        return [], 0, False

    if demangle:
        raw_blocks = _demangle_blocks(raw_blocks, demangler or get_default_demangler())

    passes: list[OptPass] = []
    prev_lines: list[str] | None = None
    truncated = False

    for raw_idx, (name, scope, lines) in enumerate(raw_blocks, start=1):
        if prev_lines is None:
            is_changed = True
            diff_cues: dict[int, DiffCue] = {}
            added = 0
            removed = 0
            modified = 0
        elif lines == prev_lines:
            is_changed = False
            diff_cues = {}
            added = 0
            removed = 0
            modified = 0
        else:
            diff_res = semantic_diff(prev_lines, lines)
            added = diff_res.summary.added
            removed = diff_res.summary.removed
            modified = diff_res.summary.changed
            is_changed = (added + removed + modified) > 0
            diff_cues = dict(diff_res.right_cues)

        prev_lines = lines

        if changed_only and not is_changed:
            continue

        if len(passes) >= max_passes:
            truncated = True
            break

        passes.append(
            OptPass(
                index=len(passes) + 1,
                raw_index=raw_idx,
                name=name,
                scope=scope,
                changed=is_changed,
                ir_lines=tuple(lines),
                diff_cues=diff_cues,
                added=added,
                removed=removed,
                modified=modified,
            )
        )

    return passes, total_raw, truncated
