"""Unit tests for M4 language and binary adapters (Rust, MSVC, Zig, Go, Objdump)."""

from __future__ import annotations

from pathlib import Path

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
