"""Unit tests for vice_core.symbols, vice_core.opt_level, and their RPC methods (#411)."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core.flag_policy import adapter_flag_policy, is_allowed
from vice_core.opt_level import (
    VALID_OPT_LEVELS,
    _canonical_compiler_id,
    normalize_opt_level,
    rewrite_opt_level,
    supports_opt_level,
)
from vice_core.parsers import (
    amdgpu,
    gas,
    ghc,
    javap,
    llvm_ir,
    luajit,
    masm,
    mlir,
    objdump,
    plan9,
    ptx,
    python_ast,
    python_dis,
    sass,
    spirv,
    v8_bytecode,
    wasm,
)
from vice_core.registry import _BUILTIN_ADAPTER_SPECS, _BUILTIN_ALIASES, CompilerRegistry
from vice_core.rpc import ERR_INVALID_PARAMS, RpcServer
from vice_core.schema import AsmLine, CompilationResult, CompilerInfo
from vice_core.symbols import (
    MAX_FUNCTIONS,
    MAX_LABEL_REFS,
    MAX_LABELS,
    MAX_SYMBOL_LINES,
    extract_pane_symbols,
    extract_pane_symbols_from_result,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _rpc_call(srv: RpcServer, method: str, params: dict[str, Any]) -> dict[str, Any]:
    out = io.BytesIO()
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(
        "utf-8"
    )
    srv.handle_line(req + b"\n", out)
    payload: dict[str, Any] = json.loads(out.getvalue().decode("utf-8"))
    return payload


def _make_result(
    compiler_id: str, lines: tuple[AsmLine, ...], files: tuple[str, ...] = ("a.cpp",)
) -> CompilationResult:
    return CompilationResult(
        compiler=CompilerInfo(id=compiler_id, executable="fake"),
        ok=True,
        files=files,
        lines=lines,
    )


def test_symbols_elf_x86_64_fixture_norm_and_raw() -> None:
    raw = (FIXTURES / "linux_elf_x86_64/math_cpp_dwarf5_O2.s").read_text(encoding="utf-8")
    parsed = gas.parse_gas_assembly(raw, demangle=False)

    norm = extract_pane_symbols(parsed.lines, compiler_id="clang").to_dict()
    assert norm["ok"] is True
    assert norm["functions"] == [
        {
            "name": "_ZN9vice_demo6squareEi",
            "asm_start": 1,
            "asm_end": 4,
            "source_line": 3,
            "source_line_kind": "first_insn",
            "insn_count": 3,
            "byte_count": 0,
            "labels": {},
        },
        {
            "name": "_ZN9vice_demo7computeEii",
            "asm_start": 5,
            "asm_end": 14,
            "source_line": 8,
            "source_line_kind": "first_insn",
            "insn_count": 9,
            "byte_count": 0,
            "labels": {},
        },
    ]

    raw_sym = extract_pane_symbols(raw.splitlines(), compiler_id="clang").to_dict()
    assert [f["name"] for f in raw_sym["functions"]] == [
        "_ZN9vice_demo6squareEi",
        "_ZN9vice_demo7computeEii",
    ]
    assert raw_sym["functions"][0]["source_line"] == 3
    assert raw_sym["functions"][0]["source_line_kind"] == "first_insn"
    assert raw_sym["functions"][0]["insn_count"] == 3
    assert raw_sym["functions"][1]["source_line"] == 8
    assert raw_sym["functions"][1]["insn_count"] == 9


def test_symbols_coff_msvc_quoted_and_masm_cod() -> None:
    coff_raw = (FIXTURES / "windows_msvc_clang/math_cpp_O2.s").read_text(encoding="utf-8")
    coff_parsed = gas.parse_gas_assembly(coff_raw, demangle=False)
    coff_norm = extract_pane_symbols(coff_parsed.lines, compiler_id="clang").to_dict()
    assert [f["name"] for f in coff_norm["functions"]] == [
        "?square@vice_demo@@YAHH@Z",
        "?compute@vice_demo@@YAHHH@Z",
    ]
    assert coff_norm["functions"][0]["source_line"] == 4
    assert coff_norm["functions"][1]["source_line"] == 8

    # Raw quoted COFF label strips quotes cleanly and tracks primary .cv_file.
    coff_raw_sym = extract_pane_symbols(coff_raw.splitlines(), compiler_id="clang").to_dict()
    assert [f["name"] for f in coff_raw_sym["functions"]] == [
        "?square@vice_demo@@YAHH@Z",
        "?compute@vice_demo@@YAHHH@Z",
    ]
    assert coff_raw_sym["functions"][0]["source_line"] == 4
    assert coff_raw_sym["functions"][1]["source_line"] == 8

    masm_raw = (FIXTURES / "msvc/math_cpp_O2.cod").read_text(encoding="utf-8")
    masm_parsed = masm.parse_masm_assembly(masm_raw, demangle=False)
    masm_norm = extract_pane_symbols(masm_parsed.lines, compiler_id="msvc").to_dict()
    assert masm_norm["functions"] == [
        {
            "name": "?square@vice_demo@@YAHH@Z",
            "asm_start": 1,
            "asm_end": 4,
            "source_line": 4,
            "source_line_kind": "first_insn",
            "insn_count": 3,
            "byte_count": 0,
            "labels": {},
        },
        {
            "name": "?compute@vice_demo@@YAHHH@Z",
            "asm_start": 5,
            "asm_end": 15,
            "source_line": 7,
            "source_line_kind": "first_insn",
            "insn_count": 9,
            "byte_count": 0,
            "labels": {"$LN2@compute": {"def_line": 11, "ref_lines": [7]}},
        },
    ]
    assert masm_norm["labels"] == {
        "$LN2@compute": {"def_line": 11, "ref_lines": [7], "func_index": 1}
    }

    masm_raw_sym = extract_pane_symbols(masm_raw.splitlines(), compiler_id="msvc").to_dict()
    assert masm_raw_sym["functions"][0]["byte_count"] == 6
    assert masm_raw_sym["functions"][0]["insn_count"] == 3
    assert masm_raw_sym["functions"][0]["labels"] == {
        "$LN4@square": {"def_line": 14, "ref_lines": []}
    }
    assert masm_raw_sym["functions"][1]["byte_count"] == 19
    assert masm_raw_sym["functions"][1]["insn_count"] == 9
    assert masm_raw_sym["functions"][1]["labels"] == {
        "$LN2@compute": {"def_line": 32, "ref_lines": [27]}
    }
    assert masm_raw_sym["labels"] == {
        "$LN4@square": {"def_line": 14, "ref_lines": [], "func_index": 0},
        "$LN2@compute": {"def_line": 32, "ref_lines": [27], "func_index": 1},
    }


def test_symbols_macho_aarch64_and_arm32() -> None:
    macho_raw = (FIXTURES / "macos_macho/macho_switch_x86_64.s").read_text(encoding="utf-8")
    macho_parsed = gas.parse_gas_assembly(macho_raw, demangle=False)
    macho_norm = extract_pane_symbols(macho_parsed.lines, compiler_id="clang").to_dict()
    assert [f["name"] for f in macho_norm["functions"]] == [
        "__ZN9vice_demo4nameEi",
        "__ZN9vice_demo8dispatchEiii",
    ]
    assert macho_norm["functions"][1]["labels"]["LBB1_1"] == {"def_line": 56, "ref_lines": [14]}
    assert macho_norm["labels"]["LBB1_1"] == {"def_line": 56, "ref_lines": [14], "func_index": 1}

    macho_raw_sym = extract_pane_symbols(macho_raw.splitlines(), compiler_id="clang").to_dict()
    assert [f["name"] for f in macho_raw_sym["functions"]] == [
        "__ZN9vice_demo4nameEi",
        "__ZN9vice_demo8dispatchEiii",
    ]
    assert macho_raw_sym["labels"]["LBB1_1"] == {
        "def_line": 173,
        "ref_lines": [50],
        "func_index": 1,
    }

    arm64_raw = (FIXTURES / "linux_elf_aarch64/math_cpp_O2.s").read_text(encoding="utf-8")
    arm64_norm = extract_pane_symbols(
        gas.parse_gas_assembly(arm64_raw, demangle=False).lines, compiler_id="clang"
    ).to_dict()
    assert arm64_norm["functions"] == [
        {
            "name": "_ZN9vice_demo6squareEi",
            "asm_start": 1,
            "asm_end": 3,
            "source_line": 4,
            "source_line_kind": "first_insn",
            "insn_count": 2,
            "byte_count": 0,
            "labels": {},
        },
        {
            "name": "_ZN9vice_demo7computeEii",
            "asm_start": 4,
            "asm_end": 10,
            "source_line": 8,
            "source_line_kind": "first_insn",
            "insn_count": 6,
            "byte_count": 0,
            "labels": {},
        },
    ]

    arm32_raw = (FIXTURES / "linux_elf_arm32/gas_arm32.s").read_text(encoding="utf-8")
    arm32_norm = extract_pane_symbols(
        gas.parse_gas_assembly(arm32_raw, demangle=False).lines, compiler_id="gcc"
    ).to_dict()
    assert [f["name"] for f in arm32_norm["functions"]] == ["load_field", "describe"]


def test_symbols_gpu_and_ir_fixtures() -> None:
    ptx_raw = (FIXTURES / "cuda/saxpy.ptx").read_text(encoding="utf-8")
    ptx_norm = extract_pane_symbols(
        ptx.parse_ptx_assembly(ptx_raw, demangle=False).lines, compiler_id="cuda-ptx"
    ).to_dict()
    assert ptx_norm["functions"] == [
        {
            "name": "_Z5saxpyifPKfPf",
            "asm_start": 1,
            "asm_end": 22,
            "source_line": 3,
            "source_line_kind": "first_insn",
            "insn_count": 20,
            "byte_count": 0,
            "labels": {"$L__BB0_2": {"def_line": 21, "ref_lines": [11]}},
        }
    ]
    assert ptx_norm["labels"] == {"$L__BB0_2": {"def_line": 21, "ref_lines": [11], "func_index": 0}}

    sass_raw = (FIXTURES / "cuda/saxpy.sass").read_text(encoding="utf-8")
    sass_norm = extract_pane_symbols(
        sass.parse_sass_disassembly(sass_raw, demangle=False).lines, compiler_id="cuda-sass"
    ).to_dict()
    assert sass_norm["functions"][0]["name"] == "_Z5saxpyifPKfPf"
    assert sass_norm["functions"][0]["insn_count"] == 11
    sass_raw_sym = extract_pane_symbols(sass_raw.splitlines(), compiler_id="cuda-sass").to_dict()
    assert sass_raw_sym["functions"] == [
        {
            "name": "_Z5saxpyifPKfPf",
            "asm_start": 9,
            "asm_end": 25,
            "source_line": 3,
            "source_line_kind": "first_insn",
            "insn_count": 11,
            "byte_count": 0,
            "labels": {},
        }
    ]

    amdgpu_raw = (FIXTURES / "amdgpu/sample.s").read_text(encoding="utf-8")
    amdgpu_norm = extract_pane_symbols(
        amdgpu.parse_amdgpu_assembly(amdgpu_raw, demangle=False).lines, compiler_id="amdgpu"
    ).to_dict()
    assert amdgpu_norm["functions"][0]["name"] == "_Z5saxpyifPKfPf"
    assert amdgpu_norm["functions"][0]["insn_count"] == 10
    amdgpu_sym = extract_pane_symbols(amdgpu_raw.splitlines(), compiler_id="amdgpu").to_dict()
    assert [f["name"] for f in amdgpu_sym["functions"]] == ["_Z5saxpyifPKfPf"]
    assert amdgpu_sym["functions"][0]["asm_end"] == 22

    spv_raw = (FIXTURES / "spirv/sample.spvasm").read_text(encoding="utf-8")
    spv_norm = extract_pane_symbols(
        spirv.parse_spirv_disassembly(spv_raw).lines, compiler_id="spirv"
    ).to_dict()
    assert spv_norm["functions"] == [
        {
            "name": "%main",
            "asm_start": 5,
            "asm_end": 12,
            "source_line": 4,
            "source_line_kind": "first_insn",
            "insn_count": 6,
            "byte_count": 0,
            "labels": {"%5": {"def_line": 6, "ref_lines": []}},
        }
    ]
    assert spv_norm["labels"] == {"%5": {"def_line": 6, "ref_lines": [], "func_index": 0}}

    ll_raw = (FIXTURES / "llvm_ir/math_cpp_O1.ll").read_text(encoding="utf-8")
    ll_norm = extract_pane_symbols(
        llvm_ir.parse_llvm_ir(ll_raw, demangle=False).lines, compiler_id="llvm-ir"
    ).to_dict()
    assert ll_norm["functions"] == [
        {
            "name": "_ZN9vice_demo6squareEi",
            "asm_start": 1,
            "asm_end": 4,
            "source_line": 4,
            "source_line_kind": "first_insn",
            "insn_count": 2,
            "byte_count": 0,
            "labels": {},
        },
        {
            "name": "_ZN9vice_demo7computeEii",
            "asm_start": 5,
            "asm_end": 13,
            "source_line": 8,
            "source_line_kind": "first_insn",
            "insn_count": 7,
            "byte_count": 0,
            "labels": {},
        },
    ]

    mlir_raw = (FIXTURES / "mlir/matmul_lowered.mlir").read_text(encoding="utf-8")
    mlir_norm = extract_pane_symbols(mlir.parse_mlir(mlir_raw).lines, compiler_id="mlir").to_dict()
    assert mlir_norm["functions"] == [
        {
            "name": "add_vec",
            "asm_start": 3,
            "asm_end": 14,
            "source_line": 3,
            "source_line_kind": "first_insn",
            "insn_count": 9,
            "byte_count": 0,
            "labels": {},
        }
    ]


def test_symbols_bytecode_wasm_objdump_and_other_languages() -> None:
    py_raw = (FIXTURES / "python/math_py.pydis").read_text(encoding="utf-8")
    py_norm = extract_pane_symbols(
        python_dis.parse_python_bytecode(py_raw).lines, compiler_id="python-dis"
    ).to_dict()
    assert [f["name"] for f in py_norm["functions"]] == ["<module>", "square"]
    assert py_norm["functions"][0]["source_line"] == 1
    assert py_norm["functions"][0]["source_line_kind"] == "first_insn"
    assert py_norm["functions"][1]["source_line"] == 4
    assert py_norm["functions"][1]["source_line_kind"] == "header"
    assert py_norm["functions"][1]["labels"] == {"14": {"def_line": 15, "ref_lines": [12]}}
    assert py_norm["labels"] == {"14": {"def_line": 15, "ref_lines": [12], "func_index": 1}}

    py_ast_raw = (FIXTURES / "python/math_py.pyast").read_text(encoding="utf-8")
    py_ast_norm = extract_pane_symbols(
        python_ast.parse_python_ast_text(py_ast_raw).lines, compiler_id="python-ast"
    ).to_dict()
    assert [f["name"] for f in py_ast_norm["functions"]] == ["Module", "FunctionDef(square)"]

    javap_raw = (FIXTURES / "java/MathDemo.javap.txt").read_text(encoding="utf-8")
    javap_norm = extract_pane_symbols(
        javap.parse_javap_bytecode(javap_raw).lines, compiler_id="java"
    ).to_dict()
    assert [f["name"] for f in javap_norm["functions"]] == [
        "public MathDemo()",
        "public static int square(int)",
        "public static int sumLoop(int)",
    ]
    assert javap_norm["functions"][1]["source_line_kind"] == "header"
    assert javap_norm["functions"][2]["labels"] == {
        "19": {"def_line": 25, "ref_lines": [18]},
        "4": {"def_line": 16, "ref_lines": [24]},
    }
    assert javap_norm["labels"] == {
        "19": {"def_line": 25, "ref_lines": [18], "func_index": 2},
        "4": {"def_line": 16, "ref_lines": [24], "func_index": 2},
    }

    wat_raw = (FIXTURES / "wasm/math_cpp.wat").read_text(encoding="utf-8")
    assert (
        extract_pane_symbols(
            wasm.parse_wasm_disassembly(wat_raw, demangle=False).lines, compiler_id="wasm"
        ).to_dict()["functions"][0]["name"]
        == "$square"
    )
    assert extract_pane_symbols(wat_raw.splitlines(), compiler_id="wasm").to_dict()[
        "functions"
    ] == [
        {
            "name": "$square",
            "asm_start": 2,
            "asm_end": 6,
            "source_line": None,
            "source_line_kind": None,
            "insn_count": 3,
            "byte_count": 0,
            "labels": {},
        }
    ]

    wasm_obj_raw = (FIXTURES / "wasm/math_cpp_O2.wasm.objdump.txt").read_text(encoding="utf-8")
    wasm_obj_norm = extract_pane_symbols(
        objdump.parse_objdump_disassembly(wasm_obj_raw, demangle=False).lines, compiler_id="wasm"
    ).to_dict()
    assert [f["name"] for f in wasm_obj_norm["functions"]] == [
        "vice_demo::square(int)",
        "vice_demo::compute(int, int)",
    ]
    assert wasm_obj_norm["functions"][0]["byte_count"] == 6
    assert wasm_obj_norm["functions"][1]["byte_count"] == 9

    obj_raw = (FIXTURES / "objdump/math_cpp_O2.objdump.txt").read_text(encoding="utf-8")
    obj_norm = extract_pane_symbols(
        objdump.parse_objdump_disassembly(obj_raw, demangle=False).lines, compiler_id="objdump"
    ).to_dict()
    assert obj_norm["functions"][0]["byte_count"] == 16
    assert obj_norm["functions"][1]["byte_count"] == 20

    other_cases = [
        ("go", plan9.parse_plan9_assembly, "go/math_go.s", "main.add", False),
        ("haskell", ghc.parse_ghc_asm, "haskell/sample.s", "Main_add_info", False),
        ("haskell-core", ghc.parse_ghc_core, "haskell/sample.core", "add", False),
        ("luajit", luajit.parse_luajit_bytecode, "luajit/sample.txt", "math.lua:1-3", False),
        ("node-v8", v8_bytecode.parse_v8_bytecode, "v8_bytecode/sample.txt", "add", False),
        ("rustc", gas.parse_gas_assembly, "rust/math_rs_O2.s", "_RNvCs4demo_4math6square", True),
        ("zig", gas.parse_gas_assembly, "zig/math_zig.s", "add", True),
        ("swift", gas.parse_gas_assembly, "swift/sample.s", "$s4math3addyS2i_SitF", True),
        ("ocaml", gas.parse_gas_assembly, "ocaml/sample.s", "camlMath__add_123", True),
        ("nim", gas.parse_gas_assembly, "nim/sample.s", "add__math_u1", True),
        ("odin", gas.parse_gas_assembly, "odin/sample.s", "math.add", True),
    ]
    for cid, parser_fn, rel_path, expected_first, supports_demangle in other_cases:
        text = (FIXTURES / rel_path).read_text(encoding="utf-8")
        parsed_other = parser_fn(text, demangle=False) if supports_demangle else parser_fn(text)
        sym = extract_pane_symbols(parsed_other.lines, compiler_id=cid).to_dict()
        assert sym["functions"], f"Expected at least one function for {cid}"
        assert sym["functions"][0]["name"] == expected_first, cid


def test_symbols_demangled_cpp_msvc_rust_and_swift_labels() -> None:
    lines = [
        "vice_demo::square(int):",
        "\timul eax, edi",
        "\tret",
        "int __cdecl vice_demo::square(int):",
        "\timul eax, ecx",
        "\tret",
        "int vice_demo::compute(int, int):",
        "\tadd ecx, edx",
        "\tret",
        "math::square:",
        "\timul eax, edi",
        "\tret",
        "math[3b5fe7e]::square:",
        "\timul eax, edi",
        "\tret",
        "math.add(Swift.Int, Swift.Int) -> Swift.Int:",
        "\tlea rax, [rdi + rsi]",
        "\tret",
    ]
    expected = [
        "vice_demo::square(int)",
        "int __cdecl vice_demo::square(int)",
        "int vice_demo::compute(int, int)",
        "math::square",
        "math[3b5fe7e]::square",
        "math.add(Swift.Int, Swift.Int) -> Swift.Int",
    ]
    sym = extract_pane_symbols(lines, compiler_id="clang").to_dict()
    assert [f["name"] for f in sym["functions"]] == expected

    asm_lines = tuple(
        AsmLine(
            asm_line=i,
            text=text,
            kind="label" if text.endswith(":") else "instruction",
        )
        for i, text in enumerate(lines, start=1)
    )
    norm_sym = extract_pane_symbols(asm_lines, compiler_id="clang").to_dict()
    assert [f["name"] for f in norm_sym["functions"]] == expected


def test_symbols_per_function_label_collisions() -> None:
    # RISC-V colliding local label `.LBB0_1` across two functions.
    rv_lines = [
        "loop_a:",
        ".LBB0_1:",
        "\tbne a0, a1, .LBB0_1",
        "\tret",
        "loop_b:",
        ".LBB0_1:",
        "\tbeq a0, a1, .LBB0_1",
        "\tret",
    ]
    rv_sym = extract_pane_symbols(rv_lines).to_dict()
    assert rv_sym["functions"][0]["labels"] == {".LBB0_1": {"def_line": 2, "ref_lines": [3]}}
    assert rv_sym["functions"][1]["labels"] == {".LBB0_1": {"def_line": 6, "ref_lines": [7]}}
    assert rv_sym["labels"] == {}  # colliding name omitted from top-level map

    # LLVM IR colliding `entry`/`then`/`else` labels across two functions.
    llvm_lines = [
        "define i32 @f1(i1 %c) {",
        "entry:",
        "  br i1 %c, label %then, label %else",
        "then:",
        "  ret i32 1",
        "else:",
        "  ret i32 0",
        "}",
        "define i32 @f2(i1 %c) {",
        "entry:",
        "  br i1 %c, label %then, label %else",
        "then:",
        "  ret i32 2",
        "else:",
        "  ret i32 3",
        "}",
    ]
    ll_sym = extract_pane_symbols(llvm_lines, compiler_id="llvm-ir").to_dict()
    assert ll_sym["functions"][0]["labels"] == {
        "entry": {"def_line": 2, "ref_lines": []},
        "then": {"def_line": 4, "ref_lines": [3]},
        "else": {"def_line": 6, "ref_lines": [3]},
    }
    assert ll_sym["functions"][1]["labels"] == {
        "entry": {"def_line": 10, "ref_lines": []},
        "then": {"def_line": 12, "ref_lines": [11]},
        "else": {"def_line": 14, "ref_lines": [11]},
    }
    assert ll_sym["labels"] == {}

    # MLIR colliding `^bb1` / `^bb2` across two functions.
    mlir_lines = [
        "func.func @m1(%c: i1) {",
        "  cf.cond_br %c, ^bb1, ^bb2",
        "^bb1:",
        "  return",
        "^bb2:",
        "  return",
        "}",
        "func.func @m2(%c: i1) {",
        "  cf.cond_br %c, ^bb1, ^bb2",
        "^bb1:",
        "  return",
        "^bb2:",
        "  return",
        "}",
    ]
    ml_sym = extract_pane_symbols(mlir_lines, compiler_id="mlir").to_dict()
    assert ml_sym["functions"][0]["labels"] == {
        "bb1": {"def_line": 3, "ref_lines": [2]},
        "bb2": {"def_line": 5, "ref_lines": [2]},
    }
    assert ml_sym["functions"][1]["labels"] == {
        "bb1": {"def_line": 10, "ref_lines": [9]},
        "bb2": {"def_line": 12, "ref_lines": [9]},
    }
    assert ml_sym["labels"] == {}

    # Python colliding offset `14` across two functions.
    py_lines = [
        "f1: ; @line 1",
        "  1:1 |    8  POP_JUMP_IF_TRUE 2 (to 14)",
        "  2:1 | >> 14 RETURN_CONST 0 (None)",
        "f2: ; @line 10",
        "  10:1 |   8  POP_JUMP_IF_TRUE 2 (to 14)",
        "  11:1 | >> 14 RETURN_CONST 1 (None)",
    ]
    py_sym = extract_pane_symbols(py_lines, compiler_id="python-dis").to_dict()
    assert py_sym["functions"][0]["labels"] == {"14": {"def_line": 3, "ref_lines": [2]}}
    assert py_sym["functions"][1]["labels"] == {"14": {"def_line": 6, "ref_lines": [5]}}
    assert py_sym["labels"] == {}

    # JVM javap colliding offset `4` across two methods.
    jv_lines = [
        "public static void j1();",
        "    Code:",
        "       0: goto 4",
        "       4: return",
        "public static void j2();",
        "    Code:",
        "       0: goto 4",
        "       4: return",
    ]
    jv_sym = extract_pane_symbols(jv_lines, compiler_id="java").to_dict()
    assert jv_sym["functions"][0]["labels"] == {"4": {"def_line": 4, "ref_lines": [3]}}
    assert jv_sym["functions"][1]["labels"] == {"4": {"def_line": 8, "ref_lines": [7]}}
    assert jv_sym["labels"] == {}


def test_symbols_python_nested_mlir_wat_and_source_line_rules() -> None:
    # Python lambdas, comprehensions, and `<locals>` nested names.
    py_nested = [
        "<module>:",
        "  1:1 | 0 RETURN_CONST 0 (None)",
        "<module>.<locals>.outer.<locals>.<lambda>: ; @line 3",
        "  3:1 | 0 RETURN_CONST 0 (None)",
        "<listcomp>: ; @line 4",
        "  4:1 | 0 RETURN_CONST 0 (None)",
        "<dictcomp>: ; @line 5",
        "  5:1 | 0 RETURN_CONST 0 (None)",
        "<setcomp>: ; @line 6",
        "  6:1 | 0 RETURN_CONST 0 (None)",
        "<genexpr>: ; @line 7",
        "  7:1 | 0 RETURN_CONST 0 (None)",
        "Disassembly of <code object <lambda> at 0x1, file 'a.py', line 9>:",
        "  9     0  RETURN_CONST 0 (None)",
        "Disassembly of <code object <module>.<locals>.<lambda> at 0x2, file 'a.py', line 10>:",
        "  10    0  RETURN_CONST 0 (None)",
    ]
    py_sym = extract_pane_symbols(py_nested, compiler_id="python-dis").to_dict()
    assert [f["name"] for f in py_sym["functions"]] == [
        "<module>",
        "<module>.<locals>.outer.<locals>.<lambda>",
        "<listcomp>",
        "<dictcomp>",
        "<setcomp>",
        "<genexpr>",
        "<lambda>",
        "<module>.<locals>.<lambda>",
    ]
    assert py_sym["functions"][1]["source_line_kind"] == "header"

    # Multi-line MLIR signature, body-less forward decl, single-line MLIR, and single-line WAT.
    mlir_shapes = [
        "module {",
        "  func.func private @ext(i32)",
        "  func.func @multiline(",
        "      %a: tensor<4xf32>,",
        "      %b: tensor<4xf32>) -> tensor<4xf32> {",
        "    return %a : tensor<4xf32>",
        "  }",
        "  func.func @one_liner(%x: i32) -> i32 { return %x : i32 }",
        "  func.func @after(%x: i32) -> i32 {",
        "    return %x : i32",
        "  }",
        "}",
    ]
    ml_sym = extract_pane_symbols(mlir_shapes, compiler_id="mlir").to_dict()
    assert [(f["name"], f["asm_start"], f["asm_end"]) for f in ml_sym["functions"]] == [
        ("ext", 2, 2),
        ("multiline", 3, 7),
        ("one_liner", 8, 8),
        ("after", 9, 11),
    ]

    wat_single = [
        "(module",
        "  (func $id (param i32) (result i32) (local.get 0))",
        "  (func $other (result i32)",
        "    i32.const 1",
        "  )",
        ")",
    ]
    wat_sym = extract_pane_symbols(wat_single, compiler_id="wasm").to_dict()
    assert [(f["name"], f["asm_start"], f["asm_end"]) for f in wat_sym["functions"]] == [
        ("$id", 2, 2),
        ("$other", 3, 5),
    ]

    # Secondary file `.loc 2 99` never leaks into source_line, and `.loc 1 0` clears stale hints.
    raw_secondary = [
        '\t.file 1 "main.c"',
        '\t.file 2 "header.h"',
        "sec_only:",
        "\t.loc 2 99 0",
        "\tret",
        "reset_zero:",
        "\t.loc 1 12 0",
        "\t.loc 1 0 0",
        "\tret",
    ]
    sec_sym = extract_pane_symbols(raw_secondary).to_dict()
    assert sec_sym["functions"][0]["source_line"] is None
    assert sec_sym["functions"][0]["source_line_kind"] is None
    assert sec_sym["functions"][1]["source_line"] is None

    # Line 0 / unmapped / header-only (source_file_id=1) never become source_line=0.
    # Reordered function selects min primary-file line rather than first instruction's line.
    result = _make_result(
        "clang",
        (
            AsmLine(1, "foo(int, int):", "label"),
            AsmLine(2, "# comment", "comment"),
            AsmLine(3, ".p2align 4", "directive"),
            AsmLine(4, "\tmov eax, edi", "instruction", source_file_id=1, source_line=99),
            AsmLine(5, "\tret", "instruction"),
            AsmLine(6, "reordered():", "label"),
            AsmLine(7, "\tmov eax, 1", "instruction", source_file_id=0, source_line=20),
            AsmLine(8, "\tadd eax, 2", "instruction", source_file_id=0, source_line=7),
        ),
        files=("main.cpp", "helper.h"),
    )
    res_sym = extract_pane_symbols_from_result(result).to_dict()
    assert res_sym["functions"][0]["source_line"] is None
    assert res_sym["functions"][0]["insn_count"] == 2
    assert res_sym["functions"][1]["source_line"] == 7
    assert res_sym["functions"][1]["source_line_kind"] == "first_insn"

    # Generic assembly comments mentioning `(to 14)` must NOT produce Python offset labels.
    asm_with_comment = [
        "fn:",
        "\tmov eax, edi  # jump (to 14)",
        "\tret",
    ]
    assert extract_pane_symbols(asm_with_comment).to_dict()["functions"][0]["labels"] == {}

    # Empty input and bounded refs/jump_target_offsets.
    assert extract_pane_symbols([]).to_dict() == {
        "ok": True,
        "functions": [],
        "labels": {},
        "truncated": False,
    }
    huge = ["big:", ".L1:", *["\tjmp .L1" for _ in range(MAX_LABEL_REFS + 50)]]
    huge_sym = extract_pane_symbols(huge).to_dict()
    huge_refs = huge_sym["functions"][0]["labels"][".L1"]["ref_lines"]
    assert len(huge_refs) == MAX_LABEL_REFS
    assert huge_sym["truncated"] is True

    many_py_targets = [
        "big_py: ; @line 1",
        *[f"  1:1 | {i * 2} POP_JUMP_IF_TRUE 0 (to {i * 2})" for i in range(MAX_LABELS + 20)],
    ]
    py_big = extract_pane_symbols(many_py_targets, compiler_id="python-dis").to_dict()
    assert len(py_big["functions"][0]["labels"]) == MAX_LABELS
    assert py_big["truncated"] is True

    many_funcs: list[str] = []
    for i in range(MAX_FUNCTIONS + 2):
        many_funcs.extend([f"f_{i}:", f".L_u_{i}:", "\tret"])
    capped = extract_pane_symbols(many_funcs).to_dict()
    assert len(capped["functions"]) == MAX_FUNCTIONS
    assert capped["truncated"] is True
    assert all(
        0 <= info["func_index"] < len(capped["functions"]) for info in capped["labels"].values()
    )
    assert f".L_u_{MAX_FUNCTIONS}" not in capped["labels"]


def test_symbols_redos_regression_under_50ms() -> None:
    adversarial_cases = [
        ("clang", ["fn:", "\tmov eax, " + "$LN" * 1365]),
        ("java", ["public " * 585 + "();"]),
        ("java", ["(" * 2048 + "):"]),
        ("java", ["a(" * 1365 + "):"]),
    ]
    for cid, lines in adversarial_cases:
        t0 = time.perf_counter()
        extract_pane_symbols(lines, compiler_id=cid)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 50.0, f"ReDoS regression for {cid}: {elapsed_ms:.2f}ms"


def test_rewrite_opt_level_across_toolchains_and_policy_parity(tmp_path: Path) -> None:
    # Single-source alias parity with registry._BUILTIN_ALIASES.
    for alias, target in _BUILTIN_ALIASES.items():
        assert _canonical_compiler_id(alias) == target

    # Every built-in adapter supporting opt levels emits FlagPolicy-valid flags for all 7 levels.
    registry = CompilerRegistry(load_plugins=False, user_config_path=tmp_path / "missing.toml")
    checked = 0
    for spec in _BUILTIN_ADAPTER_SPECS:
        if not supports_opt_level(spec.id):
            continue
        adapter = registry.get(spec.id)
        assert adapter is not None
        policy = adapter_flag_policy(adapter)
        assert policy is not None, spec.id
        for lvl in VALID_OPT_LEVELS:
            args = rewrite_opt_level(spec.id, [], lvl)
            assert is_allowed(args, policy), f"{spec.id} level={lvl!r} emitted disallowed {args!r}"
            checked += 1
    assert checked == 23 * len(VALID_OPT_LEVELS)

    # Normalization accepts optional -O / /O prefixes.
    assert normalize_opt_level("2") == "2"
    assert normalize_opt_level("-Os") == "s"
    assert normalize_opt_level("/Og") == "g"
    for bad in ("", "4", "fast", "S", "d", "-Od", "99", " 2", "2\n", "\n-O2\n", "-O2 ", "\t/Os"):
        with pytest.raises(ValueError, match="Invalid optimization level"):
            normalize_opt_level(bad)
    with pytest.raises(ValueError, match="compiler_id"):
        rewrite_opt_level(123, [], "2")  # type: ignore[arg-type]

    # Non-mutation + GNU/Clang family (collapses multiple -O flags, preserves others and `--`).
    original = ["-std=c++20", "-O0", "-march=native", "-Ofast", "-DFOO=1", "-Iinc", "--", "-O2"]
    snapshot = list(original)
    rewritten = rewrite_opt_level("clang", original, "3")
    assert original == snapshot
    assert rewritten == ["-std=c++20", "-O3", "-march=native", "-DFOO=1", "-Iinc", "--", "-O2"]
    assert rewrite_opt_level("gcc", ["-Wall"], "s") == ["-Wall", "-Os"]
    assert rewrite_opt_level("cuda-ptx", ["-O1", "-arch=sm_80"], "z") == ["-Os", "-arch=sm_80"]
    assert rewrite_opt_level("amdgpu", ["-O1"], "g") == ["-O0"]
    assert rewrite_opt_level("luajit", ["-O3", "-jon"], "s") == ["-O2", "-jon"]
    assert rewrite_opt_level("spirv", ["-Od", "-V"], "2") == ["-O2", "-V"]
    assert rewrite_opt_level("spirv", ["-O2", "-V"], "g") == ["-Od", "-V"]
    assert rewrite_opt_level("llvm-ir", ["-O", "-fno-exceptions"], "z") == [
        "-Oz",
        "-fno-exceptions",
    ]
    assert rewrite_opt_level("preprocess", ["-DFOO"], "g") == ["-DFOO", "-Og"]
    assert rewrite_opt_level("custom-cc", ["-O2"], "0") == ["-O0"]

    # MSVC mappings & preservation of /Oi, /Oy-, /Ob2, /std:, /arch:, /D.
    msvc_expected = {
        "0": "/Od",
        "1": "/O1",
        "2": "/O2",
        "3": "/O2",
        "s": "/O1",
        "z": "/O1",
        "g": "/Od",
    }
    for lvl, flag in msvc_expected.items():
        assert rewrite_opt_level(
            "msvc",
            ["/std:c++20", "-O2", "/O1", "/Oi", "/Oy-", "/Ob2", "/arch:AVX2", "/DWIN32"],
            lvl,
        ) == ["/std:c++20", flag, "/Oi", "/Oy-", "/Ob2", "/arch:AVX2", "/DWIN32"]
    assert rewrite_opt_level("cl", ["/W4"], "2") == ["/W4", "/O2"]
    assert rewrite_opt_level("msvc", ["/Os", "/Ot", "/Og", "/W4"], "2") == ["/O2", "/W4"]
    assert rewrite_opt_level("msvc", ["/Os"], "0") == ["/Od"]
    assert rewrite_opt_level("msvc", ["/Ot"], "1") == ["/O1"]
    assert rewrite_opt_level("msvc", ["/Og"], "2") == ["/O2"]

    # Rust separate, joined, --codegen, standalone -O, and duplicate collapsing.
    assert rewrite_opt_level(
        "rustc", ["-C", "debuginfo=1", "-C", "opt-level=2", "-Copt-level=3", "--edition=2021"], "s"
    ) == ["-C", "debuginfo=1", "-C", "opt-level=s", "--edition=2021"]
    assert rewrite_opt_level("rustc", ["--codegen=opt-level=1", "-O"], "g") == [
        "-C",
        "opt-level=0",
    ]
    assert rewrite_opt_level("rustc", ["--crate-name", "demo"], "3") == [
        "--crate-name",
        "demo",
        "-C",
        "opt-level=3",
    ]

    # Python bytecode / AST.
    assert rewrite_opt_level("python-dis", ["-O", "-OO", "--optimize=1"], "0") == []
    assert rewrite_opt_level("python-dis", ["-O0"], "0") == []
    assert rewrite_opt_level("python-dis", ["-OO"], "1") == ["-O"]
    assert rewrite_opt_level("python-ast", [], "2") == ["-OO"]
    assert rewrite_opt_level("py", ["-O"], "3") == ["-OO"]
    assert rewrite_opt_level("python-dis", ["-O"], "g") == []

    # Zig, Swift, OCaml, Haskell, Nim (`--opt:*`), Odin, and no-opt compilers.
    assert rewrite_opt_level("zig", ["-O", "ReleaseFast", "-fllvm"], "0") == ["-ODebug", "-fllvm"]
    assert rewrite_opt_level("zig", ["-ODebug"], "1") == ["-OReleaseSafe"]
    assert rewrite_opt_level("zig", ["-OReleaseSafe"], "2") == ["-OReleaseFast"]
    assert rewrite_opt_level("zig", ["-O2"], "s") == ["-OReleaseSmall"]
    assert rewrite_opt_level("swift", ["-Onone"], "2") == ["-O"]
    assert rewrite_opt_level("swift", ["-O"], "s") == ["-Osize"]
    assert rewrite_opt_level("ocaml", ["-O2"], "0") == ["-Oclassic"]
    assert rewrite_opt_level("haskell", ["-O2"], "1") == ["-O1"]
    assert rewrite_opt_level("nim", ["-d:release", "-opt:speed"], "s") == [
        "-d:release",
        "--opt:size",
    ]
    assert rewrite_opt_level("odin", ["-debug", "-o:none"], "3") == ["-debug", "-o:aggressive"]
    for cid in ("go", "golang", "java", "node-v8", "sqlite", "mlir"):
        assert supports_opt_level(cid) is False
        assert rewrite_opt_level(cid, ["-DFOO"], "2") == ["-DFOO"]
    assert _canonical_compiler_id("golang") == "go"


def test_rpc_pane_symbols_and_rewrite_opt_level() -> None:
    srv = RpcServer()
    cached = _make_result(
        "clang",
        (
            AsmLine(1, "foo(int):", "label"),
            AsmLine(2, "\tcmp edi, 0", "instruction", source_file_id=0, source_line=4),
            AsmLine(3, "\tje .LBB0_1", "instruction", source_file_id=0, source_line=4),
            AsmLine(4, "\tret", "instruction", source_file_id=0, source_line=5),
            AsmLine(5, ".LBB0_1:", "label"),
            AsmLine(6, "\txor eax, eax", "instruction", source_file_id=0, source_line=6),
            AsmLine(7, "\tret", "instruction", source_file_id=0, source_line=6),
        ),
    )
    srv._cache_pane_result("p1", cached)

    # Cached pane_id.
    res = _rpc_call(srv, "pane_symbols", {"pane_id": "p1"})["result"]
    assert res["ok"] is True
    assert res["functions"] == [
        {
            "name": "foo(int)",
            "asm_start": 1,
            "asm_end": 7,
            "source_line": 4,
            "source_line_kind": "first_insn",
            "insn_count": 5,
            "byte_count": 0,
            "labels": {".LBB0_1": {"def_line": 5, "ref_lines": [3]}},
        }
    ]
    assert res["labels"] == {".LBB0_1": {"def_line": 5, "ref_lines": [3], "func_index": 0}}

    # Explicit string lines + fallback when pane_id is missing.
    res_str = _rpc_call(
        srv,
        "pane_symbols",
        {"pane_id": "missing", "compiler_id": "clang", "lines": ["bar:", "\tret"]},
    )["result"]
    assert res_str["functions"][0]["name"] == "bar"

    # Explicit AsmLine dicts.
    res_dicts = _rpc_call(
        srv,
        "pane_symbols",
        {
            "compiler_id": "clang",
            "lines": [
                {"asm_line": 1, "text": "baz:", "kind": "label"},
                {
                    "asm_line": 2,
                    "text": "\tret",
                    "kind": "instruction",
                    "source_file_id": 0,
                    "source_line": 10,
                },
            ],
        },
    )["result"]
    assert res_dicts["functions"][0]["source_line"] == 10

    # Oversized lines list is sliced to MAX_SYMBOL_LINES before AsmLine.from_dict.
    oversized = _rpc_call(
        srv,
        "pane_symbols",
        {"lines": ["f:", *["\tnop" for _ in range(MAX_SYMBOL_LINES + 5)]]},
    )["result"]
    assert oversized["functions"][0]["insn_count"] == MAX_SYMBOL_LINES - 1
    assert oversized["truncated"] is True

    # Invalid dict past MAX_SYMBOL_LINES is never parsed because raw_lines is pre-sliced.
    oversized_dicts = _rpc_call(
        srv,
        "pane_symbols",
        {
            "lines": [
                {"asm_line": 1, "text": "f:", "kind": "label"},
                *[
                    {"asm_line": i, "text": "\tnop", "kind": "instruction"}
                    for i in range(2, MAX_SYMBOL_LINES + 1)
                ],
                {"not": "valid-asmline"},
            ]
        },
    )["result"]
    assert oversized_dicts["truncated"] is True
    assert oversized_dicts["functions"][0]["insn_count"] == MAX_SYMBOL_LINES - 1

    # Invalid pane_symbols params.
    for bad_params in (
        {"pane_id": "missing"},
        {"pane_id": ""},
        {"pane_id": 123},
        {"compiler_id": 42, "lines": ["ret"]},
        {"lines": "not-a-list"},
        {"lines": ["foo:", {"asm_line": 1, "text": "ret", "kind": "instruction"}]},
        {"lines": [{"asm_line": 1, "text": "ret", "kind": "instruction", "source_line": 0}]},
    ):
        err = _rpc_call(srv, "pane_symbols", bad_params)["error"]
        assert err["code"] == ERR_INVALID_PARAMS, bad_params

    # rewrite_opt_level happy path (changed=True, changed=False, supported=False).
    opt_changed = _rpc_call(
        srv, "rewrite_opt_level", {"compiler_id": "clang", "args": ["-O0", "-Wall"], "level": "2"}
    )["result"]
    assert opt_changed == {
        "ok": True,
        "args": ["-O2", "-Wall"],
        "changed": True,
        "supported": True,
    }
    opt_py_strip = _rpc_call(
        srv, "rewrite_opt_level", {"compiler_id": "python-dis", "args": ["-O0"], "level": "0"}
    )["result"]
    assert opt_py_strip == {
        "ok": True,
        "args": [],
        "changed": True,
        "supported": True,
    }
    opt_same = _rpc_call(
        srv, "rewrite_opt_level", {"compiler_id": "clang", "args": ["-O2", "-Wall"], "level": "2"}
    )["result"]
    assert opt_same == {
        "ok": True,
        "args": ["-O2", "-Wall"],
        "changed": False,
        "supported": True,
    }
    for no_opt_id in ("go", "java", "node-v8", "sqlite", "mlir"):
        opt_unsup = _rpc_call(
            srv, "rewrite_opt_level", {"compiler_id": no_opt_id, "args": ["-DFOO"], "level": "2"}
        )["result"]
        assert opt_unsup == {
            "ok": True,
            "args": ["-DFOO"],
            "changed": False,
            "supported": False,
        }

    # Invalid rewrite_opt_level params (including oversized per-arg string).
    for bad_opt in (
        {"compiler_id": "", "args": [], "level": "2"},
        {"compiler_id": 1, "args": [], "level": "2"},
        {"compiler_id": "clang", "args": "-O2", "level": "2"},
        {"compiler_id": "clang", "args": [123], "level": "2"},
        {"compiler_id": "clang", "args": ["-x"] * 1025, "level": "2"},
        {"compiler_id": "clang", "args": ["-D" + "A" * 4095], "level": "2"},
        {"compiler_id": "clang", "args": [], "level": 2},
        {"compiler_id": "clang", "args": [], "level": "invalid"},
        {"compiler_id": "clang", "args": [], "level": "\nO2\n"},
    ):
        err = _rpc_call(srv, "rewrite_opt_level", bad_opt)["error"]
        assert err["code"] == ERR_INVALID_PARAMS, bad_opt


def test_symbols_degenerate_colons_and_untracked_fid_cap() -> None:
    from vice_core.symbols import _RawFileTracker

    # M-20 & M-21: `::` in inline comments or degenerate trailing `::` must not produce bad labels.
    lines = [
        "::",
        "foo::",
        "bar::: // trailing colons",
        "baz: // ns::comment",
        "\tret",
    ]
    sym = extract_pane_symbols(lines, compiler_id="clang").to_dict()
    assert [f["name"] for f in sym["functions"]] == ["baz"]

    # M-16: untracked_loc_fids stays capped at length 2 for O(1) space.
    tracker = _RawFileTracker()
    assert tracker.handle_line("\t.loc 1 10 0") is True
    assert tracker.current_hint == 10
    assert tracker.handle_line("\t.loc 2 20 0") is True
    assert tracker.current_hint is None
    assert tracker.handle_line("\t.loc 3 30 0") is True
    assert tracker.current_hint is None
    assert len(tracker.untracked_loc_fids) == 2


def test_symbols_m18_polish_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    import vice_core.symbols as sym_mod
    from vice_core.symbols import _infer_label_flavor

    # M-04 & M-18: MLIR spirv.func / tt.func, ^bb comments, multi-line sig insn_count, string literals.
    mlir_lines = [
        "module {",
        "  spirv.func @spv_add(",
        "      %a: i32,",
        "      %b: i32) -> i32 {",
        '    %s = "dialect.op"() {attr = "not { a // brace"} : () -> i32',
        "  ^bb1(%0: i32): // trailing block comment",
        "    spirv.ReturnValue %0 : i32",
        "  }",
        "  tt.func public @triton_k(%p: i32) { tt.return }",
        "  func.func @empty() {}",
        "}",
    ]
    ml = extract_pane_symbols(mlir_lines, compiler_id="mlir").to_dict()
    assert [
        (f["name"], f["asm_start"], f["asm_end"], f["insn_count"]) for f in ml["functions"]
    ] == [
        ("spv_add", 2, 8, 2),
        ("triton_k", 9, 9, 1),
        ("empty", 10, 10, 0),
    ]
    assert ml["functions"][0]["labels"] == {"bb1": {"def_line": 6, "ref_lines": []}}

    # M-05: Go TEXT pseudo-op is excluded from insn_count, real CALL to symbol containing TEXT is kept.
    go_raw = (FIXTURES / "go/math_go.s").read_text(encoding="utf-8")
    go_sym = extract_pane_symbols(go_raw.splitlines(), compiler_id="go").to_dict()
    assert go_sym["functions"][0]["insn_count"] == 2
    go_call_sym = extract_pane_symbols(
        [
            "main.caller STEXT nosplit size=8",
            "\t0x0000 00000 (main.go:1)\tTEXT\tmain.caller(SB), NOSPLIT, $0-0",
            "\t0x0000 00000 (main.go:2)\tCALL\tmain.TEXT(SB)",
            "\t0x0004 00004 (main.go:3)\tRET",
        ],
        compiler_id="go",
    ).to_dict()
    assert go_call_sym["functions"][0]["insn_count"] == 2

    # M-06: Data/rodata/bss/rdata/tdata/tbss/__cstring sections never emit fake functions.
    sec_lines = [
        ".text",
        "real_fn:",
        "\tret",
        ".data",
        "g_var:",
        "\t.long 42",
        '.section .rodata.str1.1,"aMS",@progbits,1',
        "msg:",
        '\t.asciz "hi"',
        ".bss",
        "buf:",
        "\t.zero 16",
        '.section .rdata,"dr"',
        "r_const:",
        "\t.long 1",
        ".tdata",
        "tls_var:",
        "\t.long 2",
        ".tbss",
        "tls_buf:",
        "\t.zero 4",
        ".section __TEXT,__cstring,cstring_literals",
        "cstr:",
        '\t.asciz "hello"',
        ".section __TEXT,__text,regular,pure_instructions",
        "after_fn:",
        "\tret",
    ]
    sec_sym = extract_pane_symbols(sec_lines).to_dict()
    assert [f["name"] for f in sec_sym["functions"]] == ["real_fn", "after_fn"]

    # M-07: javap `throws ...` and `static {};` in raw & normalized modes, including compiler_id=None.
    javap_raw = [
        'Compiled from "Demo.java"',
        "public class Demo {",
        "  static {};",
        "    Code:",
        "       0: goto 4",
        "       4: return",
        "  public void run() throws java.io.IOException, java.lang.RuntimeException;",
        "    Code:",
        "       0: goto 4",
        "       4: return",
        "}",
    ]
    jr = extract_pane_symbols(javap_raw).to_dict()
    assert [f["name"] for f in jr["functions"]] == [
        "static {}",
        "public void run() throws java.io.IOException, java.lang.RuntimeException",
    ]
    assert jr["functions"][0]["labels"] == {"4": {"def_line": 6, "ref_lines": [5]}}
    assert jr["functions"][1]["labels"] == {"4": {"def_line": 10, "ref_lines": [9]}}

    javap_norm_lines = [
        AsmLine(1, "public class Demo:", "label"),
        AsmLine(2, "static {}:", "label"),
        AsmLine(3, "     0: goto 4", "instruction", source_file_id=0, source_line=2),
        AsmLine(4, "     4: return", "instruction", source_file_id=0, source_line=3),
        AsmLine(5, "public void run() throws java.io.IOException:", "label"),
        AsmLine(6, "     0: goto 4", "instruction", source_file_id=0, source_line=5),
        AsmLine(7, "     4: return", "instruction", source_file_id=0, source_line=6),
    ]
    jn = extract_pane_symbols(javap_norm_lines, compiler_id=None).to_dict()
    assert [f["name"] for f in jn["functions"]] == [
        "static {}",
        "public void run() throws java.io.IOException",
    ]
    assert jn["functions"][0]["labels"] == {"4": {"def_line": 4, "ref_lines": [3]}}
    assert jn["functions"][1]["labels"] == {"4": {"def_line": 7, "ref_lines": [6]}}

    # M-09 & M-18: indented PTX `}`, WAT source_line & single-line insn_count, string parens, aliases.
    ptx_sym = extract_pane_symbols(
        ["    .visible .entry k() {", "        ret;", "    }", "after_ptx:", "    ret"],
        compiler_id="ptx",
    ).to_dict()
    assert [(f["name"], f["asm_start"], f["asm_end"]) for f in ptx_sym["functions"]] == [
        ("k", 1, 3),
        ("after_ptx", 4, 5),
    ]
    wat_lines = [
        AsmLine(1, "(module", "directive"),
        AsmLine(2, "  (func $id (param i32) (result i32) (local.get 0))", "label"),
        AsmLine(3, "  (func $empty (param i32) (result i32))", "label"),
        AsmLine(4, "  (func $multi (result i32)", "label"),
        AsmLine(
            5,
            "    (i32.const 1)",
            "instruction",
            source_file_id=0,
            source_line=12,
        ),
        AsmLine(6, '    ;; (string "(" ignored', "comment"),
        AsmLine(7, "  )", "directive"),
        AsmLine(8, ")", "directive"),
    ]
    wat_sym = extract_pane_symbols(wat_lines, compiler_id="wasm").to_dict()
    assert [(f["name"], f["insn_count"], f["source_line"]) for f in wat_sym["functions"]] == [
        ("$id", 1, None),
        ("$empty", 0, None),
        ("$multi", 1, 12),
    ]
    wat_str_raw = [
        "(module",
        "  (func $s (result i32)",
        '    (data (i32.const 0) "unbalanced (")',
        "    i32.const 0",
        "  )",
        "  (func $next (nop))",
        ")",
    ]
    assert [
        f["name"]
        for f in extract_pane_symbols(wat_str_raw, compiler_id="wat").to_dict()["functions"]
    ] == ["$s", "$next"]
    assert _infer_label_flavor("ptx", "k") == "ptx"
    assert _infer_label_flavor("spv", "%f") == "spirv"
    assert _infer_label_flavor("cl", "f") == "masm"
    assert _infer_label_flavor("golang", "main.f") == "go"

    # M-11: ARM32 `@` inline comments stripped on labels/branches; LuaJIT raw start line.
    arm32_lines = [
        "arm_fn: @ entry point",
        "\tbeq .L1 @ jump",
        "\tmov r0, r1 @ fake .L99 ref",
        ".L1: @ %bb.1",
        "\tbx lr",
    ]
    arm_sym = extract_pane_symbols(arm32_lines).to_dict()
    assert [f["name"] for f in arm_sym["functions"]] == ["arm_fn"]
    assert arm_sym["functions"][0]["labels"] == {".L1": {"def_line": 4, "ref_lines": [2]}}

    lua_raw = (FIXTURES / "luajit/sample.txt").read_text(encoding="utf-8")
    lua_sym = extract_pane_symbols(lua_raw.splitlines(), compiler_id="luajit").to_dict()
    assert lua_sym["functions"][0]["source_line"] == 1
    assert lua_sym["functions"][0]["source_line_kind"] == "header"
    assert lua_sym["functions"][1]["source_line"] is None
    assert lua_sym["functions"][1]["source_line_kind"] is None

    # M-15: After colliding_labels saturates (MAX_LABELS * 2), a 3rd occurrence cannot re-enter top-level labels.
    collide_lines = [
        "f0:",
        ".La:",
        "f1:",
        ".La:",
        "f2:",
        ".Lb:",
        "f3:",
        ".Lb:",
        "f4:",
        ".Lc:",
        "f5:",
        ".Lc:",
        "f6:",
        ".Lc:",
    ]
    # MAX_LABELS=1 => colliding_labels cap is 2 (holds .La, .Lb); .Lc overflows colliding_labels in f5,
    # so f6's 3rd occurrence of .Lc must NOT re-enter top-level labels.
    with monkeypatch.context() as mp:
        mp.setattr(sym_mod, "MAX_LABELS", 1)
        c_sym = sym_mod.extract_pane_symbols(collide_lines).to_dict()
    assert ".Lc" not in c_sym["labels"]
    assert c_sym["labels"] == {}
    assert c_sym["truncated"] is True

    # Review fix 1: MLIR `@symbol` must not trigger ARM32 `@` comment stripping.
    mlir_invoke = [
        "module {",
        "  llvm.func @invoker(%0: i32) {",
        "    llvm.invoke @might_throw(%0) to ^bb1 unwind ^bb2 : (i32) -> ()",
        "  ^bb1:",
        "    llvm.return",
        "  ^bb2:",
        "    llvm.unreachable",
        "  }",
        "}",
    ]
    inv_sym = extract_pane_symbols(mlir_invoke, compiler_id="mlir").to_dict()
    assert inv_sym["functions"][0]["labels"] == {
        "bb1": {"def_line": 4, "ref_lines": [3]},
        "bb2": {"def_line": 6, "ref_lines": [3]},
    }

    # Review fix 2: MLIR `attributes { ... }` dicts are never miscounted as function bodies.
    mlir_attrs = [
        "module {",
        "  func.func private @ext(i32) attributes {no_unwind}",
        "  func.func @foo(%a: i32) -> i32 attributes {llvm.emit_c_interface} {",
        "    return %a : i32",
        "  }",
        "  func.func @one(%a: i32) -> i32 attributes {no_inline} { return %a : i32 }",
        "  func.func @multi_attr(",
        "      %a: i32) -> i32 attributes {",
        "    no_inline,",
        "    llvm.emit_c_interface",
        "  } {",
        "    return %a : i32",
        "  }",
        "}",
    ]
    attr_sym = extract_pane_symbols(mlir_attrs, compiler_id="mlir").to_dict()
    assert [
        (f["name"], f["asm_start"], f["asm_end"], f["insn_count"]) for f in attr_sym["functions"]
    ] == [
        ("ext", 2, 2, 0),
        ("foo", 3, 5, 1),
        ("one", 6, 6, 1),
        ("multi_attr", 7, 13, 1),
    ]

    # Review fix 3: Quoted Mach-O `.section "__TEXT","__cstring",cstring_literals`.
    quoted_sec = [
        ".text",
        "before:",
        "\tret",
        '.section "__TEXT","__cstring",cstring_literals',
        "fake_cstr:",
        '\t.asciz "hello"',
        '.section "__TEXT","__text",regular,pure_instructions',
        "after:",
        "\tret",
    ]
    q_sym = extract_pane_symbols(quoted_sec).to_dict()
    assert [f["name"] for f in q_sym["functions"]] == ["before", "after"]
