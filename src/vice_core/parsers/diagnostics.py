"""Pure compiler stderr diagnostic parser (GCC, Clang, MSVC formats)."""

from __future__ import annotations

import re

from vice_core.schema import Diagnostic, Severity

# Matches Linux/Windows paths + optional :line:col: + severity: message
# Examples:
#   tests/fixtures/sources/syntax_error.cpp:2:17: error: expected expression
#   C:\proj\main.cpp:10:5: warning: unused variable 'x' [-Wunused-variable]
#   <stdin>:4:1: fatal error: 'missing.h' file not found
_GCC_CLANG_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\r\n]+?)"
    r"(?::(?P<line>\d+)(?::(?P<col>\d+))?)?"
    r":\s*(?P<severity>fatal error|error|warning|remark|note):\s*(?P<message>.+?)\s*$"
)

# Matches MSVC cl.exe diagnostics:
#   C:\proj\main.cpp(12,5): error C2059: syntax error
#   main.cpp(12): warning C4101: 'x': unreferenced local variable
_MSVC_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^(\r\n]+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)"
    r"\s*:\s*(?P<severity>fatal error|error|warning|note)\s+(?P<message>.+?)\s*$"
)

# Matches Rustc header + location lines:
#   error[E0425]: cannot find value `y` in this scope
#    --> src/main.rs:4:12
_RUST_HDR_RE = re.compile(
    r"^(?P<severity>error|warning|note)(?:\[(?P<code>[A-Za-z0-9_]+)\])?:\s*(?P<message>.+?)\s*$"
)
_RUST_LOC_RE = re.compile(
    r"^-->\s+(?P<file>(?:[A-Za-z]:)?[^:\r\n]+?):(?P<line>\d+):(?P<col>\d+)\s*$"
)


def _normalize_severity(raw: str) -> Severity:
    lowered = raw.lower()
    if lowered in ("fatal error", "error"):
        return "error"
    if lowered == "warning":
        return "warning"
    return "note"


def parse_diagnostics(stderr: str) -> tuple[Diagnostic, ...]:
    """Parse structured diagnostics from GCC, Clang, MSVC, or Rustc stderr text."""
    diagnostics: list[Diagnostic] = []
    lines = stderr.replace("\r\n", "\n").splitlines()
    idx = 0
    n = len(lines)
    while idx < n:
        line_text = lines[idx].strip()
        idx += 1
        if not line_text:
            continue

        match = _GCC_CLANG_RE.match(line_text) or _MSVC_RE.match(line_text)
        if match:
            line_str = match.group("line")
            col_str = match.group("col")
            line_num = int(line_str) if line_str is not None else None
            col_num = int(col_str) if col_str is not None else None

            if line_num is not None and line_num < 1:
                line_num = None
            if col_num is not None and col_num < 1:
                col_num = None

            diagnostics.append(
                Diagnostic(
                    file=match.group("file").strip(),
                    line=line_num,
                    col=col_num,
                    severity=_normalize_severity(match.group("severity")),
                    message=match.group("message").strip(),
                )
            )
            continue

        rust_hdr = _RUST_HDR_RE.match(line_text)
        if rust_hdr and idx < n:
            rust_loc = _RUST_LOC_RE.match(lines[idx].strip())
            if rust_loc:
                idx += 1
                code = rust_hdr.group("code")
                msg = rust_hdr.group("message").strip()
                full_msg = f"[{code}] {msg}" if code else msg
                rline = int(rust_loc.group("line"))
                rcol = int(rust_loc.group("col"))
                diagnostics.append(
                    Diagnostic(
                        file=rust_loc.group("file").strip(),
                        line=rline if rline >= 1 else None,
                        col=rcol if rcol >= 1 else None,
                        severity=_normalize_severity(rust_hdr.group("severity")),
                        message=full_msg,
                    )
                )
    return tuple(diagnostics)
