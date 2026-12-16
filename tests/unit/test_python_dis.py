"""Unit tests for Python bytecode parser and PythonDisAdapter."""

from __future__ import annotations

from pathlib import Path

from vice_core.adapters.python_dis import PythonDisAdapter
from vice_core.parsers.python_dis import (
    disassemble_python_to_text,
    parse_optimize_level,
    parse_python_bytecode,
)
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

FIXTURES_PY = Path(__file__).resolve().parents[1] / "fixtures" / "python"


def test_parse_python_bytecode_golden_fixture() -> None:
    raw = (FIXTURES_PY / "math_py.pydis").read_text(encoding="utf-8")
    parsed = parse_python_bytecode(raw)

    assert parsed.files == ("math_py.py",)
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "<module>:" in labels
    assert "square:" in labels
    assert parsed.instruction_count == 16
    assert 6 in parsed.mappings.source_to_asm
    assert 7 in parsed.mappings.source_to_asm
    assert any("BINARY_OP" in line.text and line.source_line == 7 for line in parsed.lines)
    assert any(line.source_col == 12 for line in parsed.lines if line.source_line == 7)


def test_parse_optimize_level() -> None:
    assert parse_optimize_level([]) == 0
    assert parse_optimize_level(["-O"]) == 1
    assert parse_optimize_level(["-O1"]) == 1
    assert parse_optimize_level(["-OO"]) == 2
    assert parse_optimize_level(["-O2"]) == 2
    assert parse_optimize_level(["-O2", "-O0"]) == 0


def test_python_dis_adapter_live_nested_and_optimizations() -> None:
    src = (FIXTURES_PY / "math_py.py").read_text(encoding="utf-8")
    reg = CompilerRegistry()
    assert reg.get("python-dis") is not None
    assert reg.get("python") is reg.get("python-dis")
    assert reg.get("py") is reg.get("python-dis")

    res_o0 = compile_source(
        CompileRequest(
            source_text=src,
            source_path=str(FIXTURES_PY / "math_py.py"),
            filetype="python",
            compiler_id="python-dis",
            extra_args=("-O0",),
        ),
        registry=reg,
    )
    assert res_o0.ok
    assert res_o0.compiler.id == "python-dis"
    labels = [line.text for line in res_o0.lines if line.kind == "label"]
    assert "<module>:" in labels
    assert "square:" in labels
    assert any("Accumulator" in lbl for lbl in labels)
    assert any("total" in lbl for lbl in labels)
    assert any(
        "LOAD_ASSERTION_ERROR" in line.text or "AssertionError" in line.text
        for line in res_o0.lines
    )
    assert 6 in res_o0.mappings.source_to_asm
    assert 7 in res_o0.mappings.source_to_asm

    # -O1 strips assert statements -> fewer instructions and no LOAD_ASSERTION_ERROR
    res_o1 = compile_source(
        CompileRequest(
            source_text=src,
            source_path=str(FIXTURES_PY / "math_py.py"),
            filetype="python",
            compiler_id="python-dis",
            extra_args=("-O1",),
        ),
        registry=reg,
    )
    assert res_o1.ok
    assert not any("LOAD_ASSERTION_ERROR" in line.text for line in res_o1.lines)
    assert res_o1.stats.instruction_count < res_o0.stats.instruction_count

    # -O2 strips docstrings too
    res_o2 = compile_source(
        CompileRequest(
            source_text=src,
            source_path=str(FIXTURES_PY / "math_py.py"),
            filetype="python",
            compiler_id="python-dis",
            extra_args=("-O2",),
        ),
        registry=reg,
    )
    assert res_o2.ok
    assert not any("Return x squared." in line.text for line in res_o2.lines)


def test_python_dis_adapter_never_executes_user_code(tmp_path: Path) -> None:
    """Security invariant: top-level side effects MUST NOT run during disassembly."""
    sentinel = tmp_path / "must_not_exist.txt"
    dangerous_source = (
        f"import pathlib\n"
        f"pathlib.Path({str(sentinel)!r}).write_text('pwned')\n"
        f"raise RuntimeError('must not execute')\n"
    )
    result = compile_source(
        CompileRequest(
            source_text=dangerous_source,
            source_path="danger.py",
            filetype="python",
            compiler_id="python-dis",
        )
    )
    assert result.ok
    assert not sentinel.exists()


def test_python_dis_syntax_error_produces_diagnostic() -> None:
    bad_src = "def broken(x):\n    return x +\n"
    result = compile_source(
        CompileRequest(
            source_text=bad_src,
            source_path="broken.py",
            filetype="python",
            compiler_id="python-dis",
        )
    )
    assert not result.ok
    assert result.error_kind == "compile_error"
    assert len(result.diagnostics) == 1
    diag = result.diagnostics[0]
    assert diag.severity == "error"
    assert diag.line == 2
    assert "SyntaxError" in diag.message


def test_disassemble_python_to_text_roundtrip() -> None:
    adapter = PythonDisAdapter()
    desc = adapter.detect()
    assert desc.available
    assert "python" in desc.languages
    raw = disassemble_python_to_text("def add(a, b):\n    return a + b\n", filename="add.py")
    parsed = parse_python_bytecode(raw)
    assert parsed.files == ("add.py",)
    assert parsed.instruction_count > 0
    assert 2 in parsed.mappings.source_to_asm
