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
    r":\s*(?P<severity>fatal error|error|warning|note):\s*(?P<message>.+?)\s*$"
)

# Matches MSVC cl.exe diagnostics:
#   C:\proj\main.cpp(12,5): error C2059: syntax error
#   main.cpp(12): warning C4101: 'x': unreferenced local variable
_MSVC_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^(\r\n]+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)"
    r"\s*:\s*(?P<severity>fatal error|error|warning|note)\s+(?P<message>.+?)\s*$"
)


def _normalize_severity(raw: str) -> Severity:
    lowered = raw.lower()
    if lowered in ("fatal error", "error"):
        return "error"
    if lowered == "warning":
        return "warning"
    return "note"


def parse_diagnostics(stderr: str) -> tuple[Diagnostic, ...]:
    """Parse structured diagnostics from GCC, Clang, or MSVC stderr text."""
    diagnostics: list[Diagnostic] = []
    for raw_line in stderr.replace("\r\n", "\n").splitlines():
        line_text = raw_line.strip()
        if not line_text:
            continue

        match = _GCC_CLANG_RE.match(line_text) or _MSVC_RE.match(line_text)
        if not match:
            continue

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
    return tuple(diagnostics)
