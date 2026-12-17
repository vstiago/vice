"""Unit tests for M4 language and binary adapters (Rust, MSVC, Zig, Go, Objdump)."""

from __future__ import annotations

from pathlib import Path

import pytest

from vice_core.adapters.rust import RustcAdapter
from vice_core.demangle import Demangler
from vice_core.schema import CompileRequest

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def test_rustc_adapter_command_arch_gating_and_parsing() -> None:
    dem = Demangler(auto_discover=False)
    dem._cache[("rust", "_RNvCs4demo_4math6square")] = "math::square"

    rust_x86 = RustcAdapter(
        executable_override="rustc",
        target_override="x86_64-unknown-linux-gnu",
        demangler=dem,
    )
    req = CompileRequest(
        source_text="pub fn square(x: i32) -> i32 { x * x }\n",
        source_path="math.rs",
        filetype="rust",
        syntax="intel",
    )
    spec_x86 = rust_x86.build_command(req)
    assert "--emit=asm=-" in spec_x86.argv
    assert "llvm-args=-x86-asm-syntax=intel" in spec_x86.argv

    # ARM64 target must NOT receive x86-asm-syntax=intel!
    req_arm = CompileRequest(
        source_text="pub fn square(x: i32) -> i32 { x * x }\n",
        filetype="rust",
        extra_args=("--target=aarch64-unknown-linux-gnu",),
    )
    spec_arm = rust_x86.build_command(req_arm)
    assert "llvm-args=-x86-asm-syntax=intel" not in spec_arm.argv

    raw = (FIXTURES_DIR / "rust/math_rs_O2.s").read_text(encoding="utf-8")
    parsed = rust_x86.parse_assembly(raw, req)
    assert any(line.text == "math::square:" for line in parsed.lines)
    assert 2 in parsed.mappings.source_to_asm

    stderr = (FIXTURES_DIR / "rust/rust_error.stderr.txt").read_text(encoding="utf-8")
    diags = rust_x86.parse_diagnostics(stderr, req)
    assert len(diags) == 2
    assert (diags[0].file, diags[0].line, diags[0].col, diags[0].severity) == (
        "math.rs",
        4,
        12,
        "error",
    )
    assert "[E0425]" in diags[0].message
    assert (diags[1].file, diags[1].line, diags[1].col, diags[1].severity) == (
        "math.rs",
        2,
        9,
        "warning",
    )


def test_msvc_adapter_and_masm_parser() -> None:
    from vice_core.adapters.msvc import MsvcAdapter

    dem = Demangler(auto_discover=False)
    dem._cache[("msvc", "?square@vice_demo@@YAHH@Z")] = "int vice_demo::square(int)"
    dem._cache[("msvc", "?compute@vice_demo@@YAHHH@Z")] = "int vice_demo::compute(int, int)"

    adapter = MsvcAdapter(executable_override=r"C:\VC\bin\cl.exe", demangler=dem)
    req = CompileRequest(
        source_text="int f() { return 1; }\n",
        source_path=r"C:\proj\math_cpp.cpp",
        filetype="cpp",
        extra_args=("/O2",),
    )
    spec = adapter.build_command(req)
    assert spec.input_mode == "file"
    assert spec.output_mode == "file"
    assert "/FAcs" in spec.argv
    assert "/Fa{output}" in spec.argv

    raw = (FIXTURES_DIR / "msvc/math_cpp_O2.cod").read_text(encoding="utf-8")
    parsed = adapter.parse_assembly(raw, req)
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "int vice_demo::square(int):" in labels
    assert "int vice_demo::compute(int, int):" in labels
    assert "$LN2@compute:" in labels
    assert "$LN4@square:" not in labels  # unreferenced local label stripped
    assert not any("pdata" in line.text for line in parsed.lines)
    assert 4 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert 11 in parsed.mappings.source_to_asm


def test_go_adapter_and_plan9_parser() -> None:
    from vice_core.adapters.go import GoAdapter

    adapter = GoAdapter(executable_override="go")
    req = CompileRequest(
        source_text="package main\nfunc add(a, b int) int { return a + b }\n",
        source_path="main.go",
        filetype="go",
    )
    spec = adapter.build_command(req)
    assert spec.argv[:4] == ("go", "tool", "compile", "-S")
    assert spec.input_mode == "file"

    raw = (FIXTURES_DIR / "go/math_go.s").read_text(encoding="utf-8")
    parsed = adapter.parse_assembly(raw, req)
    assert parsed.lines[0].text == "main.add:"
    assert any("ADDQ" in line.text for line in parsed.lines)
    assert not any("FUNCDATA" in line.text for line in parsed.lines)
    assert 4 in parsed.mappings.source_to_asm

    diags = adapter.parse_diagnostics("main.go:4:12: undefined: missing\n", req)
    assert len(diags) == 1
    assert (diags[0].file, diags[0].line, diags[0].col) == ("main.go", 4, 12)


def test_zig_adapter_command_and_parsing() -> None:
    from vice_core.adapters.zig import ZigAdapter

    adapter = ZigAdapter(executable_override="zig")
    req = CompileRequest(
        source_text="export fn add(a: i32, b: i32) i32 { return a + b; }\n",
        source_path="math.zig",
        filetype="zig",
        extra_args=("-OReleaseFast",),
    )
    spec = adapter.build_command(req)
    assert "-femit-asm={output}" in spec.argv
    assert "-fllvm" in spec.argv
    assert spec.input_mode == "file"
    assert spec.output_mode == "file"

    no_llvm_req = CompileRequest(
        source_text="export fn add(a: i32, b: i32) i32 { return a + b; }\n",
        source_path="math.zig",
        filetype="zig",
        extra_args=("-fno-llvm",),
    )
    assert "-fllvm" not in adapter.build_command(no_llvm_req).argv

    raw = (FIXTURES_DIR / "zig/math_zig.s").read_text(encoding="utf-8")
    parsed = adapter.parse_assembly(raw, req)
    assert any(line.text == "add:" for line in parsed.lines)
    assert 2 in parsed.mappings.source_to_asm

    # Zig 0.17 emits stdlib/builtin .file entries before the vice runner temp file.
    zig_multi_file = (
        '\t.file 1 "/opt/zig/lib/std/lang.zig"\n'
        '\t.file 2 "/proj/.zig-cache/b/abc/builtin.zig"\n'
        '\t.file 3 "/tmp/vice_abc123/source.zig"\n'
        "\t.text\n"
        "source.vice_square:\n"
        "\t.loc 3 2 5\n"
        "\timul eax, eax\n"
        "\tret\n"
    )
    parsed_multi = adapter.parse_assembly(zig_multi_file, req)
    assert parsed_multi.files[0].endswith("vice_abc123/source.zig")
    assert 2 in parsed_multi.mappings.source_to_asm


def test_objdump_parser_golden_fixture() -> None:
    from vice_core.parsers.objdump import parse_objdump_disassembly

    raw = (FIXTURES_DIR / "objdump/math_cpp_O2.objdump.txt").read_text(encoding="utf-8")
    parsed = parse_objdump_disassembly(raw, source_path="math_cpp.cpp")
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "vice_demo::square(int):" in labels
    assert "vice_demo::compute(int, int):" in labels
    assert any("0f af c7" in line.text and "imul" in line.text for line in parsed.lines)
    assert 4 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert 12 in parsed.mappings.source_to_asm


@pytest.mark.requires_tool("clang", "llvm-objdump")
def test_objdump_live_two_step_disassembly(tmp_path: Path) -> None:
    from vice_core.config import WorkspaceTrustStore
    from vice_core.registry import CompilerRegistry, compile_source

    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml")
    obj_adapter = reg.get("objdump")
    assert obj_adapter is not None

    res = compile_source(
        CompileRequest(
            source_text="int double_it(int x) {\n    return x * 2;\n}\n",
            filetype="cpp",
            compiler_id="objdump",
            extra_args=("-O2",),
            timeout_ms=30_000,
        ),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    assert res.ok is True, res.raw_stderr
    assert res.stats.instruction_count > 0
    assert any("double_it" in line.text for line in res.lines)
    assert 2 in res.mappings.source_to_asm
