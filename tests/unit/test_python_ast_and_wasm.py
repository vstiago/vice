"""Unit tests for static CPython AST (python-ast) and WebAssembly (wasm) adapters."""

from __future__ import annotations

import shutil
from pathlib import Path

from vice_core.adapters.wasm import WasmAdapter
from vice_core.parsers.python_ast import format_python_ast_to_text, parse_python_ast_text
from vice_core.parsers.wasm import parse_wasm_disassembly
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURES_PY = FIXTURES_ROOT / "python"
FIXTURES_WASM = FIXTURES_ROOT / "wasm"
SAMPLE_CPP = FIXTURES_ROOT / "sources" / "math_cpp.cpp"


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


def test_parse_wasm_objdump_and_wat_golden_fixtures() -> None:
    raw_obj = (FIXTURES_WASM / "math_cpp_O2.wasm.objdump.txt").read_text(encoding="utf-8")
    parsed = parse_wasm_disassembly(raw_obj)
    assert parsed.files == ("math_cpp.cpp",)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "vice_demo::square(int):" in labels
    assert "vice_demo::compute(int, int):" in labels
    assert parsed.instruction_count == 10
    assert 4 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert 12 in parsed.mappings.source_to_asm
    assert any("i32.mul" in ln.text and ln.source_line == 4 for ln in parsed.lines)

    raw_wat = (FIXTURES_WASM / "math_cpp.wat").read_text(encoding="utf-8")
    parsed_wat = parse_wasm_disassembly(raw_wat, primary_file="math_cpp.cpp")
    assert any("$square" in ln.text and ln.kind == "label" for ln in parsed_wat.lines)
    assert any("i32.mul" in ln.text and ln.kind == "instruction" for ln in parsed_wat.lines)


def test_wasm_adapter_command_and_live_clang_wasm32() -> None:
    reg = CompilerRegistry()
    assert reg.get("wasm") is not None
    assert reg.get("wat") is reg.get("wasm")

    adapter = WasmAdapter(compiler_override="/fake/clang++", objdump_override="/fake/llvm-objdump")
    req = CompileRequest(source_text="int f(int x) { return x * x; }\n", filetype="cpp")
    spec = adapter.build_command(req)
    assert "--target=wasm32" in spec.argv
    assert "-nostdlib" in spec.argv
    assert "-g" in spec.argv

    has_clang = shutil.which("clang++") or Path(r"C:\Program Files\LLVM\bin\clang++.exe").is_file()
    has_objdump = (
        shutil.which("llvm-objdump")
        or Path(r"C:\Program Files\LLVM\bin\llvm-objdump.exe").is_file()
    )
    if has_clang and has_objdump:
        src = SAMPLE_CPP.read_text(encoding="utf-8")
        res = compile_source(
            CompileRequest(
                source_text=src,
                source_path=str(SAMPLE_CPP),
                filetype="cpp",
                compiler_id="wasm",
                extra_args=("-O2",),
                timeout_ms=30_000,
            ),
            registry=reg,
        )
        assert res.ok, res.raw_stderr
        assert res.compiler.id == "wasm"
        assert res.compiler.target == "wasm32"
        assert any("i32.mul" in ln.text for ln in res.lines)
        assert 4 in res.mappings.source_to_asm
