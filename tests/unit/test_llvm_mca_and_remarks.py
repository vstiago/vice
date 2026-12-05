"""Unit tests for llvm-mca report parser, LlvmMcaAdapter, and Clang optimization remarks."""

from __future__ import annotations

import shutil
from pathlib import Path

from vice_core.adapters.llvm_mca import LlvmMcaAdapter, split_mca_args
from vice_core.parsers.diagnostics import parse_diagnostics
from vice_core.parsers.llvm_mca import parse_llvm_mca_report
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURES_MCA = FIXTURES_ROOT / "llvm_mca"
SAMPLE_CPP = FIXTURES_ROOT / "sources" / "math_cpp.cpp"


def test_parse_llvm_mca_golden_fixture() -> None:
    raw = (FIXTURES_MCA / "math_cpp_O2.mca.txt").read_text(encoding="utf-8")
    parsed = parse_llvm_mca_report(raw, source_file="math_cpp.cpp")

    assert parsed.files == ("math_cpp.cpp",)
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "Instruction Info:" in labels
    assert "Resources:" in labels
    assert "Resource pressure per iteration:" in labels
    assert parsed.instruction_count == 3
    assert any("IPC:" in line.text for line in parsed.lines)
    assert any("imul" in line.text and line.kind == "instruction" for line in parsed.lines)


def test_split_mca_args_separates_compiler_and_mca_flags() -> None:
    comp, mca = split_mca_args(
        ["-O3", "-mcpu=skylake", "-std=c++20", "-iterations", "200", "-timeline"]
    )
    assert comp == ["-O3", "-std=c++20"]
    assert mca == ["-mcpu=skylake", "-iterations", "200", "-timeline"]


def test_llvm_mca_adapter_command_and_live_execution() -> None:
    reg = CompilerRegistry()
    assert reg.get("llvm-mca") is not None
    assert reg.get("mca") is reg.get("llvm-mca")

    adapter = LlvmMcaAdapter(
        compiler_override="/fake/clang++",
        mca_override="/fake/llvm-mca",
        target_override="x86_64-pc-linux-gnu",
    )
    req = CompileRequest(
        source_text="int f(int x) { return x * x; }\n",
        source_path="f.cpp",
        filetype="cpp",
        extra_args=("-mcpu=skylake",),
    )
    spec = adapter.build_command(req)
    assert spec.argv[0] == "/fake/clang++"
    assert "-O2" in spec.argv
    assert "-mcpu=skylake" not in spec.argv

    has_clang = shutil.which("clang++") or Path(r"C:\Program Files\LLVM\bin\clang++.exe").is_file()
    has_mca = shutil.which("llvm-mca") or Path(r"C:\Program Files\LLVM\bin\llvm-mca.exe").is_file()
    if has_clang and has_mca:
        src = SAMPLE_CPP.read_text(encoding="utf-8")
        res = compile_source(
            CompileRequest(
                source_text=src,
                source_path=str(SAMPLE_CPP),
                filetype="cpp",
                compiler_id="llvm-mca",
                extra_args=("-O2",),
                timeout_ms=30_000,
            ),
            registry=reg,
        )
        assert res.ok, res.raw_stderr
        assert res.compiler.id == "llvm-mca"
        assert res.stats.instruction_count >= 3
        assert any("IPC:" in line.text for line in res.lines)
        assert any(line.text == "Instruction Info:" and line.kind == "label" for line in res.lines)


def test_clang_optimization_remarks_fixture_and_live() -> None:
    raw = (FIXTURES_ROOT / "diagnostics" / "clang_remarks.stderr.txt").read_text(encoding="utf-8")
    diags = parse_diagnostics(raw)
    assert len(diags) == 3
    assert all(d.severity == "note" for d in diags)
    assert diags[0].line == 5
    assert diags[0].col == 5
    assert "vectorized loop" in diags[0].message
    assert diags[1].line == 12
    assert "loop-vectorize" in diags[1].message

    has_clang = shutil.which("clang++") or Path(r"C:\Program Files\LLVM\bin\clang++.exe").is_file()
    if has_clang:
        loop_src = (
            "int helper(int x) { return x * 3 + 1; }\n"
            "int call_helper(int x) { return helper(x) + helper(x + 1); }\n"
        )
        res = compile_source(
            CompileRequest(
                source_text=loop_src,
                source_path="inline_demo.cpp",
                filetype="cpp",
                compiler_id="clang",
                extra_args=("-O2", "-Rpass=inline"),
                timeout_ms=30_000,
            )
        )
        assert res.ok
        assert any(d.severity == "note" and "inline" in d.message.lower() for d in res.diagnostics)
