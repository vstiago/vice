"""Pure parser for GHC Core (``-ddump-simpl``) and ``-ddump-asm`` output (#311).

Zero runtime dependencies (stdlib only).
"""

from __future__ import annotations

import re

from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_BINDING_SIG_RE = re.compile(r"^(?P<name>[A-Za-z_][A-Za-z0-9_'.$]*)\s*(?:::|=)")


def _parse_banner(stripped: str) -> str | None:
    """Parse ``==== Title ====`` banners in linear O(n) time without backtracking."""
    if not (stripped.startswith("=") and stripped.endswith("=")):
        return None
    inner = stripped.strip("=").strip()
    return inner or None


def parse_ghc_core(raw_text: str, *, primary_file: str = "<stdin>") -> ParsedAssembly:
    """Parse GHC ``-ddump-simpl`` Core output into :class:`ParsedAssembly`."""
    files = (primary_file,)
    lines: list[AsmLine] = []
    for raw in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        title = _parse_banner(stripped)
        if title is not None:
            lines.append(
                AsmLine(
                    asm_line=len(lines) + 1,
                    text=f"-- {title}",
                    kind="comment",
                    source_file_id=None,
                    source_line=None,
                )
            )
            continue
        kind: LineKind
        if not raw[0].isspace() and _BINDING_SIG_RE.match(stripped):
            kind = "label"
            text = stripped
        else:
            kind = "instruction"
            text = f"  {stripped}" if not raw[0].isspace() else raw.rstrip()
        lines.append(
            AsmLine(
                asm_line=len(lines) + 1,
                text=text,
                kind=kind,
                source_file_id=None,
                source_line=None,
            )
        )
    out = tuple(lines)
    insns = sum(1 for ln in out if ln.kind == "instruction")
    return ParsedAssembly(
        files=files,
        lines=out,
        mappings=LineMappings.from_lines(out, primary_file_id=0),
        instruction_count=insns,
    )


def strip_ghc_asm_banner(raw_text: str) -> str:
    """Strip GHC ``==== Native code ====`` banners and return GAS-compatible assembly."""
    kept: list[str] = []
    in_asm = False
    saw_banner = False
    for raw in raw_text.replace("\r\n", "\n").splitlines():
        title = _parse_banner(raw.strip())
        if title is not None:
            saw_banner = True
            low = title.lower()
            in_asm = "native code" in low or "asm code" in low or "linear register allocator" in low
            continue
        if not saw_banner or in_asm:
            kept.append(raw)
    return "\n".join(kept)


def parse_ghc_asm(
    raw_text: str,
    *,
    source_path: str | None = None,
    filter_directives: bool = True,
    filter_comments: bool = True,
    filter_unused_labels: bool = True,
    max_lines: int = 20000,
) -> ParsedAssembly:
    """Parse GHC ``-ddump-asm`` (or ``-S``) output by stripping banners and reusing GAS parser."""
    cleaned = strip_ghc_asm_banner(raw_text)
    return parse_gas_assembly(
        cleaned,
        source_path=source_path,
        demangle=False,
        filter_directives=filter_directives,
        filter_comments=filter_comments,
        filter_unused_labels=filter_unused_labels,
        max_lines=max_lines,
    )
