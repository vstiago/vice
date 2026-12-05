"""Unit tests for static CPython AST (python-ast) and WebAssembly (wasm) adapters."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.python_ast import format_python_ast_to_text, parse_python_ast_text
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

FIXTURES_PY = Path(__file__).resolve().parents[1] / "fixtures" / "python"


def test_parse_python_ast_golden_fixture() -> None:
    raw = (FIXTURES_PY / "math_py.pyast").read_text(encoding="utf-8")
    parsed = parse_python_ast_text(raw)
    assert parsed.files == ("math_py.py",)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "Module:" in labels
    assert "FunctionDef(square):" in labels
    assert parsed.instruction_count == 9
    assert 6 in parsed.mappings.source_to_asm
    assert 7 in parsed.mappings.source_to_asm


def test_python_ast_live_never_executes_and_reports_syntax_errors(tmp_path: Path) -> None:
    reg = CompilerRegistry()
    assert reg.get("python-ast") is not None
    assert reg.get("ast") is reg.get("python-ast")
    # auto on .py must still resolve to python-dis (not auxiliary python-ast)
    auto_py = reg.resolve("auto", filetype="python", source_path="demo.py")
    assert auto_py is not None and auto_py.id == "python-dis"

    sentinel = tmp_path / "never_created.txt"
    dangerous = (
        f"import pathlib\n"
        f"pathlib.Path({str(sentinel)!r}).write_text('no')\n"
        f"def cube(n):\n"
        f"    return n * n * n\n"
    )
    res = compile_source(
        CompileRequest(
            source_text=dangerous,
            source_path="cube.py",
            filetype="python",
            compiler_id="python-ast",
        ),
        registry=reg,
    )
    assert res.ok
    assert not sentinel.exists()
    assert any(ln.text == "FunctionDef(cube):" and ln.kind == "label" for ln in res.lines)
    assert 4 in res.mappings.source_to_asm

    bad = compile_source(
        CompileRequest(
            source_text="def bad(:\n    pass\n",
            source_path="bad.py",
            filetype="python",
            compiler_id="python-ast",
        ),
        registry=reg,
    )
    assert not bad.ok
    assert bad.error_kind == "compile_error"
    assert len(bad.diagnostics) == 1
    assert bad.diagnostics[0].line == 1

    raw = format_python_ast_to_text("x = 1 + 2\n", filename="expr.py")
    parsed = parse_python_ast_text(raw)
    assert parsed.files == ("expr.py",)
    assert any("BinOp" in ln.text for ln in parsed.lines)
