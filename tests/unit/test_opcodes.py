"""Unit tests for offline opcode database, RPC explain_opcode, and CLI vice explain."""

from __future__ import annotations

import io
import json

from vice_core.cli import main as cli_main
from vice_core.opcodes import _reset_cache, explain_opcode, extract_mnemonic_from_line, is_loaded
from vice_core.rpc import RpcServer


def test_opcodes_lazy_loaded_and_expanded_isa_coverage() -> None:
    _reset_cache()
    assert is_loaded() is False
    # Pure line parsing does NOT load the JSON database
    assert extract_mnemonic_from_line("  vfmadd213ps ymm0, ymm1, ymm2") == "vfmadd213ps"
    assert is_loaded() is False

    # First explain_opcode() lazily loads packaged opcodes.json
    fma = explain_opcode("vfmadd213ps")
    assert is_loaded() is True
    assert fma is not None
    assert fma.arch == "x86-64"
    assert fma.category == "simd"

    for mnem, arch in [
        ("movabs", "x86-64"),
        ("sete", "x86-64"),
        ("vaddps", "x86-64"),
        ("sdiv", "arm64"),
        ("eor", "arm64"),
        ("tst", "arm64"),
        ("i64.mul", "wasm"),
        ("f64.add", "wasm"),
        ("i32.load", "wasm"),
        ("br_if", "wasm"),
    ]:
        info = explain_opcode(mnem, arch=arch)
        assert info is not None, f"Missing expanded opcode {mnem} ({arch})"
        assert info.arch == arch


def test_extract_mnemonic_across_output_formats() -> None:
    assert extract_mnemonic_from_line("  imul eax, ecx") == "imul"
    assert extract_mnemonic_from_line("  401004: 0f af c1  imul eax, ecx") == "imul"
    assert extract_mnemonic_from_line("  >> 14  LOAD_FAST 0 (x)") == "LOAD_FAST"
    assert extract_mnemonic_from_line("     2: imul") == "imul"
    assert (
        extract_mnemonic_from_line(" 1      3     1.00                        imul eax, ecx")
        == "imul"
    )
    assert extract_mnemonic_from_line("  (i32.mul)") == "i32.mul"
    assert extract_mnemonic_from_line("square(int):") is None


def test_explain_opcode_across_isas_and_att_suffixes() -> None:
    # x86 Intel & AT&T suffix normalization
    info_imul = explain_opcode("imull")
    assert info_imul is not None
    assert info_imul.mnemonic == "imul"
    assert info_imul.arch == "x86-64"

    info_cmov = explain_opcode("  cmovgl %r8d, %eax")
    assert info_cmov is not None
    assert info_cmov.mnemonic == "cmovg"
    assert info_cmov.category == "branchless"

    # ARM64 (both explicit arch and target triple hint for clang on aarch64)
    info_csel = explain_opcode("csel", arch="arm64")
    assert info_csel is not None
    assert info_csel.arch == "arm64"
    info_arm_ret = explain_opcode("  ret", compiler_id="clang", target="aarch64-linux-gnu")
    assert info_arm_ret is not None
    assert info_arm_ret.arch == "arm64"
    assert "X30" in info_arm_ret.effect
    info_beq = explain_opcode("b.ne", arch="arm64")
    assert info_beq is not None
    assert "NE" in info_beq.summary

    # Python bytecode
    info_py = explain_opcode("  18  BINARY_OP 5 (*)", compiler_id="python-dis")
    assert info_py is not None
    assert info_py.arch == "python-dis"

    # JVM bytecode (compact iload_0 -> iload)
    info_jvm = explain_opcode("   0: iload_0", compiler_id="java")
    assert info_jvm is not None
    assert info_jvm.arch == "jvm"
    assert info_jvm.mnemonic == "iload"

    # WebAssembly
    info_wasm = explain_opcode("local.get", compiler_id="wasm")
    assert info_wasm is not None
    assert info_wasm.arch == "wasm"

    # Unknown
    assert explain_opcode("not_a_real_opcode_xyz") is None


def test_rpc_explain_opcode_and_cli_explain(capsys: object) -> None:
    srv = RpcServer()
    out = io.BytesIO()
    req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "explain_opcode",
                "params": {"line": "  xor eax, eax"},
            }
        ).encode("utf-8")
        + b"\n"
    )
    srv.handle_line(req, out)
    resp = json.loads(out.getvalue().decode("utf-8"))
    assert resp["id"] == 7
    assert resp["result"]["found"] is True
    assert resp["result"]["mnemonic"] == "xor"
    assert len(resp["result"]["lines"]) >= 3

    rc = cli_main(["explain", "lea", "--format", "json"])
    assert rc == 0
    _ = capsys
    rc_missing = cli_main(["explain", "totally_unknown_insn"])
    assert rc_missing == 1
