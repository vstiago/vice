"""Unit tests for compiler stderr diagnostics parser."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.diagnostics import parse_diagnostics

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def test_parse_clang_syntax_error_fixture() -> None:
    stderr = (FIXTURES_DIR / "diagnostics/clang_syntax_error.stderr.txt").read_text(
        encoding="utf-8"
    )
    diags = parse_diagnostics(stderr)
    assert len(diags) >= 2
    assert diags[0].file == "tests/fixtures/sources/syntax_error.cpp"
    assert diags[0].line == 2
    assert diags[0].col == 17
    assert diags[0].severity == "error"
    assert "expected expression" in diags[0].message

    assert diags[1].line == 3
    assert diags[1].severity == "error"
    assert "undeclared_var" in diags[1].message


def test_parse_windows_paths_fatal_warnings_notes_and_msvc() -> None:
    stderr = "\n".join(
        [
            r"C:\proj\src\app.cpp:10:5: warning: unused variable 'x' [-Wunused-variable]",
            r"<stdin>:4:1: fatal error: 'missing.h' file not found",
            r"C:\proj\src\app.cpp:3:1: note: declared here",
            r"C:\proj\src\win.cpp(12,8): error C2059: syntax error: ';'",
            r"win.cpp(20): warning C4101: 'y': unreferenced local variable",
        ]
    )
    diags = parse_diagnostics(stderr)
    assert len(diags) == 5

    assert diags[0].file == r"C:\proj\src\app.cpp"
    assert (diags[0].line, diags[0].col, diags[0].severity) == (10, 5, "warning")

    assert diags[1].file == "<stdin>"
    assert (diags[1].line, diags[1].col, diags[1].severity) == (4, 1, "error")

    assert diags[2].severity == "note"

    assert diags[3].file == r"C:\proj\src\win.cpp"
    assert (diags[3].line, diags[3].col, diags[3].severity) == (12, 8, "error")

    assert diags[4].file == "win.cpp"
    assert (diags[4].line, diags[4].col, diags[4].severity) == (20, None, "warning")
