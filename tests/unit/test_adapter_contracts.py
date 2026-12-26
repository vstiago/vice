"""Parametrized compile_source() contract tests across all 28 built-in adapters (#347)."""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

from vice_core import process_utils, registry, runner
from vice_core.adapters import preprocess as preprocess_adapter
from vice_core.parsers import preprocess as preprocess_parser
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import SCHEMA_VERSION, CompileRequest

ALL_BUILTIN_IDS: tuple[str, ...] = (
    "amdgpu",
    "clang",
    "cuda-ptx",
    "cuda-sass",
    "gcc",
    "go",
    "haskell",
    "haskell-core",
    "java",
    "llvm-ir",
    "llvm-mca",
    "luajit",
    "mlir",
    "msvc",
    "nim",
    "node-v8",
    "objdump",
    "ocaml",
    "odin",
    "preprocess",
    "python-ast",
    "python-dis",
    "rustc",
    "spirv",
    "sqlite",
    "swift",
    "wasm",
    "zig",
)

IN_PROCESS_IDS: frozenset[str] = frozenset({"python-ast", "python-dis", "sqlite"})

# Synthetic outputs with >3 instruction lines (and line-0 markers where supported).
_SAMPLE_OUTPUTS: dict[str, str] = {
    "amdgpu": (
        '.file 1 "test.hip"\n'
        ".loc 1 0 0\n"
        "foo:\n"
        "  s_mov_b32 s0, 0\n"
        ".loc 1 2 1\n"
        "  v_add_f32_e32 v0, v1, v2\n"
        "  v_mul_f32_e32 v0, v0, v3\n"
        "  v_add_f32_e32 v0, v0, v4\n"
        "  s_endpgm\n"
    ),
    "clang": (
        '.file 1 "test.c"\n'
        "main:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "cuda-ptx": (
        '.file 1 "test.cu"\n'
        ".entry k() {\n"
        ".loc 1 0 0\n"
        "  mov.u32 %r1, 0;\n"
        ".loc 1 2 1\n"
        "  add.u32 %r2, %r1, 1;\n"
        "  add.u32 %r3, %r2, 2;\n"
        "  add.u32 %r4, %r3, 3;\n"
        "  ret;\n"
        "}\n"
    ),
    "cuda-sass": (
        "code for sm_80\n"
        "Function : k\n"
        '//## File "test.cu", line 0\n'
        "/*0000*/ MOV R1, c[0x0][0x28];\n"
        '//## File "test.cu", line 2\n'
        "/*0010*/ IADD3 R2, R1, 0x1, RZ;\n"
        "/*0020*/ IADD3 R3, R2, 0x2, RZ;\n"
        "/*0030*/ IADD3 R4, R3, 0x3, RZ;\n"
        "/*0040*/ EXIT;\n"
    ),
    "gcc": (
        '.file 1 "test.c"\n'
        "main:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "go": (
        '"".Main STEXT size=16\n'
        "\t0x0000 00000 (test.go:0)\tMOVQ\t$1, AX\n"
        "\t0x0001 00001 (test.go:2)\tADDQ\t$2, AX\n"
        "\t0x0002 00002 (test.go:3)\tADDQ\t$3, AX\n"
        "\t0x0003 00003 (test.go:4)\tADDQ\t$4, AX\n"
        "\t0x0004 00004 (test.go:5)\tRET\n"
    ),
    "haskell": (
        "==== Native code ====\n"
        '.file 1 "Main.hs"\n'
        "main:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "haskell-core": (
        "==== Tidy Core ====\n"
        "f :: Int -> Int\n"
        "f = \\ (x :: Int) ->\n"
        "  case x of {\n"
        "    I# y -> I# (+# y 1#)\n"
        "  }\n"
        "g :: Int\n"
        "g = I# 2#\n"
    ),
    "java": (
        'Compiled from "Main.java"\n'
        "public class Main {\n"
        "  public static int f(int);\n"
        "    Code:\n"
        "       0: iload_0\n"
        "       1: iconst_1\n"
        "       2: iadd\n"
        "       3: iconst_2\n"
        "       4: iadd\n"
        "       5: ireturn\n"
        "    LineNumberTable:\n"
        "      line 0: 0\n"
        "      line 2: 1\n"
        "}\n"
    ),
    "llvm-ir": (
        "define i32 @f(i32 %x) !dbg !1 {\n"
        "entry:\n"
        "  %a = add i32 %x, 1, !dbg !2\n"
        "  %b = add i32 %a, 2, !dbg !3\n"
        "  %c = add i32 %b, 3, !dbg !3\n"
        "  %d = add i32 %c, 4, !dbg !3\n"
        "  ret i32 %d\n"
        "}\n"
        '!1 = !DIFile(filename: "test.c", directory: "/src")\n'
        "!2 = !DILocation(line: 0, column: 1, scope: !1)\n"
        "!3 = !DILocation(line: 2, column: 1, scope: !1)\n"
    ),
    "llvm-mca": (
        "Iterations:        100\n"
        "Instructions:      400\n"
        "Total Cycles:      100\n"
        "IPC:               4.00\n"
        "Block RThroughput: 1.0\n"
        "Instruction Info:\n"
        "[1]  [2]  [3]  [4]  [5]  [6]  Instructions:\n"
        " 1    1    0.25 1    0    0    add eax, 1\n"
        " 1    1    0.25 1    0    0    add eax, 2\n"
        " 1    1    0.25 1    0    0    add eax, 3\n"
        " 1    1    0.25 1    0    0    ret\n"
    ),
    "luajit": (
        "-- BYTECODE -- test.lua:1-5\n"
        "0001 [0] KSHORT   1 1\n"
        "0002 [2] ADDVN    1 0 0\n"
        "0003 [3] ADDVN    1 1 0\n"
        "0004 [4] ADDVN    1 1 0\n"
        "0005 [5] RET1     1 2\n"
    ),
    "mlir": (
        "module {\n"
        "  func.func @f(%a: i32) -> i32 {\n"
        "    %0 = arith.addi %a, %a : i32 loc(#loc0)\n"
        "    %1 = arith.addi %0, %a : i32 loc(#loc1)\n"
        "    %2 = arith.addi %1, %a : i32 loc(#loc1)\n"
        "    %3 = arith.addi %2, %a : i32 loc(#loc1)\n"
        "    return %3 : i32\n"
        "  }\n"
        "}\n"
        '#loc0 = loc("test.mlir":0:1)\n'
        '#loc1 = loc("test.mlir":2:1)\n'
    ),
    "msvc": (
        "f\tPROC\n"
        "; File test.c\n"
        "; Line 0\n"
        "\tmov\teax, 1\n"
        "; Line 2\n"
        "\tadd\teax, 2\n"
        "\tadd\teax, 3\n"
        "\tadd\teax, 4\n"
        "\tret\t0\n"
        "f\tENDP\n"
    ),
    "nim": (
        '.file 1 "main.nim"\n'
        "main:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "node-v8": (
        "===VICE_V8_BEGIN===\n"
        "[generated bytecode for function: f (0x1234)]\n"
        "   0 S> 0x10 @    0 : 0b 03             Ldar a0\n"
        "   5 S> 0x12 @    2 : 0d 01             LdaSmi [1]\n"
        "   9 S> 0x14 @    4 : 39 03 00          Add a0, [0]\n"
        "  14 S> 0x17 @    7 : 39 03 01          Add a0, [1]\n"
        "  19 S> 0x1a @   10 : aa                Return\n"
        "===VICE_V8_END===\n"
    ),
    "objdump": (
        "0000000000000000 <f>:\n"
        "/src/test.c:0\n"
        "   0: b8 01 00 00 00  mov eax, 0x1\n"
        "/src/test.c:2\n"
        "   5: 83 c0 02        add eax, 0x2\n"
        "   8: 83 c0 03        add eax, 0x3\n"
        "   b: 83 c0 04        add eax, 0x4\n"
        "   e: c3              ret\n"
    ),
    "ocaml": (
        '.file 1 "module.ml"\n'
        "camlM__f:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "odin": (
        '.file 1 "main.odin"\n'
        "main:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "preprocess": (
        '# 0 "test.c"\nint a = 1;\n# 2 "test.c"\nint b = 2;\nint c = 3;\nint d = 4;\nint e = 5;\n'
    ),
    "python-ast": (
        "; file: test.py\n"
        "0 | L | Module:\n"
        "1:1 | I |   Assign(value=1)\n"
        "2:1 | I |   Assign(value=2)\n"
        "3:1 | I |   Assign(value=3)\n"
        "4:1 | I |   Assign(value=4)\n"
        "5:1 | I |   Assign(value=5)\n"
    ),
    "python-dis": (
        "; file: test.py\n"
        "; optimize: 0\n"
        "<module>:\n"
        "  0 |    0  LOAD_CONST               1\n"
        "  2 |    2  STORE_NAME               a\n"
        "  3 |    4  LOAD_CONST               2\n"
        "  4 |    6  STORE_NAME               b\n"
        "  5 |    8  RETURN_VALUE\n"
    ),
    "rustc": (
        '.file 1 "lib.rs"\n'
        "f:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "spirv": (
        '%1 = OpString "shader.comp"\n'
        "OpLine %1 0 0\n"
        "%main = OpFunction %void None %fn\n"
        "OpLine %1 2 1\n"
        "%2 = OpIAdd %int %a %b\n"
        "%3 = OpIAdd %int %2 %b\n"
        "%4 = OpIAdd %int %3 %b\n"
        "OpReturn\n"
        "OpFunctionEnd\n"
    ),
    "sqlite": (
        "; SQLite 3.45.0 VDBE bytecode (:memory:)\n"
        "-- stmt@1: SELECT 1\n"
        "  0     Init             0     1     0\n"
        "  1     Integer          1     1     0\n"
        "  2     ResultRow        1     1     0\n"
        "  3     Integer          2     1     0\n"
        "  4     Halt             0     0     0\n"
    ),
    "swift": (
        '.file 1 "main.swift"\n'
        "f:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
    "wasm": (
        "module.wasm.o:\tfile format wasm\n"
        "Disassembly of section CODE:\n"
        "00000001 <f>:\n"
        "; test.c:0\n"
        "       3: 20 00        \tlocal.get\t0\n"
        "; test.c:2\n"
        "       5: 41 01        \ti32.const\t1\n"
        "       7: 6a           \ti32.add\n"
        "       8: 41 02        \ti32.const\t2\n"
        "      10: 6a           \ti32.add\n"
        "      11: 0b           \tend\n"
    ),
    "zig": (
        '.file 1 "main.zig"\n'
        "f:\n"
        "  .loc 1 0 0\n"
        "  mov eax, 1\n"
        "  .loc 1 2 1\n"
        "  add eax, 2\n"
        "  add eax, 3\n"
        "  add eax, 4\n"
        "  ret\n"
    ),
}

_SAMPLE_SOURCE: dict[str, str] = {
    "python-ast": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n",
    "python-dis": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n",
    "sqlite": "CREATE TABLE t(x INT);\nSELECT x FROM t;\n",
}


def _make_reg() -> CompilerRegistry:
    return CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)


def test_builtin_registry_has_all_28_ids() -> None:
    reg = _make_reg()
    ids = tuple(sorted(d.id for d in reg.list_compilers()))
    assert ids == ALL_BUILTIN_IDS
    assert len(ids) == 28


@pytest.mark.parametrize("compiler_id", ALL_BUILTIN_IDS)
def test_adapter_compile_source_contract(
    compiler_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = _make_reg()
    adapter = reg.get(compiler_id)
    assert adapter is not None

    hook_seen: list[bool] = []
    sample_out = _SAMPLE_OUTPUTS[compiler_id]

    def _fake_run(
        spec: Any,
        _source_text: str,
        *,
        timeout_ms: int = 10_000,
        max_output_bytes: int = 4 * 1024 * 1024,
        max_stderr_bytes: int | None = None,
        cancel_event: Any = None,
        on_process_start: Any = None,
    ) -> runner.RunResult:
        _ = (timeout_ms, max_output_bytes, max_stderr_bytes, cancel_event)
        hook_seen.append(on_process_start is not None)
        # Write dummy output artifacts expected by multi-step adapters.
        if compiler_id == "cuda-sass" and "-o" in spec.argv:
            idx = spec.argv.index("-o")
            if idx + 1 < len(spec.argv):
                Path(spec.argv[idx + 1]).write_bytes(b"CUBIN")
        elif compiler_id == "java":
            for arg in spec.argv:
                if arg == "-d":
                    idx = spec.argv.index("-d")
                    out_dir = Path(spec.argv[idx + 1])
                    (out_dir / "Main.class").write_bytes(b"\xca\xfe\xba\xbe")
                    break
        elif compiler_id == "spirv" and "-o" in spec.argv:
            idx = spec.argv.index("-o")
            Path(spec.argv[idx + 1]).write_bytes(b"SPV")
        elif compiler_id == "wasm":
            for idx, arg in enumerate(spec.argv):
                if arg == "-o" and idx + 1 < len(spec.argv):
                    Path(spec.argv[idx + 1]).write_bytes(b"\x00asm")
                    break
        return runner.RunResult(
            exit_code=0,
            stdout=sample_out,
            stderr="",
            raw_bytes=len(sample_out.encode("utf-8")),
        )

    # Patch run_command_spec in registry and every adapter module referencing it.
    monkeypatch.setattr(registry, "run_command_spec", _fake_run)
    monkeypatch.setattr(runner, "run_command_spec", _fake_run)
    mod = importlib.import_module(type(adapter).__module__)
    if hasattr(mod, "run_command_spec"):
        monkeypatch.setattr(mod, "run_command_spec", _fake_run)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(process_utils, "find_llvm_tool", lambda names: f"/usr/bin/{names[0]}")
    if hasattr(mod, "find_llvm_tool"):
        monkeypatch.setattr(mod, "find_llvm_tool", lambda names: f"/usr/bin/{names[0]}")
    if hasattr(mod, "probe_compiler_cached"):
        monkeypatch.setattr(mod, "probe_compiler_cached", lambda *_a, **_k: ("", ""))
    if hasattr(mod, "probe_rustc_cached"):
        monkeypatch.setattr(mod, "probe_rustc_cached", lambda *_a, **_k: ("", ""))
    if hasattr(mod, "probe_tool_version_cached"):
        monkeypatch.setattr(mod, "probe_tool_version_cached", lambda *_a, **_k: "")
    if hasattr(mod, "_probe_compiler"):
        monkeypatch.setattr(mod, "_probe_compiler", lambda *_a, **_k: ("", ""))

    if compiler_id == "spirv":
        monkeypatch.setattr(
            adapter,
            "_resolve_tools",
            lambda *_a, **_k: ("glslang", "/usr/bin/glslangValidator", "/usr/bin/spirv-dis"),
        )
    req = CompileRequest(
        source_text=_SAMPLE_SOURCE.get(compiler_id, "int main(void) { return 0; }\n"),
        source_path=f"test.{compiler_id}",
        compiler_id=compiler_id,
    )
    res = compile_source(req, registry=reg, on_process_start=lambda _p: None)

    assert res.schema_version == SCHEMA_VERSION
    assert res.ok is True
    assert len(res.lines) > 0
    assert bool(res.files)
    for idx, ln in enumerate(res.lines, start=1):
        assert ln.asm_line == idx
        assert ln.source_line is None or ln.source_line >= 1
        if ln.source_file_id is not None:
            assert 0 <= ln.source_file_id < len(res.files)
    assert res.files[0] != ""
    assert "\\" not in res.files[0]

    if compiler_id not in IN_PROCESS_IDS:
        assert hook_seen and all(hook_seen)


@pytest.mark.parametrize("compiler_id", ALL_BUILTIN_IDS)
def test_adapter_parse_line_zero_resilience_and_truncation(compiler_id: str) -> None:
    reg = _make_reg()
    adapter = reg.get(compiler_id)
    assert adapter is not None
    raw = _SAMPLE_OUTPUTS[compiler_id]

    req_full = CompileRequest(source_text="a = 1\n", source_path="test.src", max_lines=100)
    parsed_full = adapter.parse_assembly(raw, req_full)
    for idx, ln in enumerate(parsed_full.lines, start=1):
        assert ln.asm_line == idx
        assert ln.source_line is None or ln.source_line >= 1
        if ln.source_file_id is not None:
            assert 0 <= ln.source_file_id < len(parsed_full.files)

    req_cap = CompileRequest(source_text="a = 1\n", source_path="test.src", max_lines=3)
    parsed_cap = adapter.parse_assembly(raw, req_cap)
    assert parsed_cap.truncated is True
    assert len(parsed_cap.lines) <= 3


def test_preprocess_parser_reexport_and_runner_skips_unused_tempdir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (
        preprocess_adapter.parse_preprocessed_output is preprocess_parser.parse_preprocessed_output
    )

    tmp_calls: list[str] = []
    real_tmpdir = tempfile.TemporaryDirectory

    def _spy_tmpdir(*args: Any, **kwargs: Any) -> Any:
        tmp_calls.append(kwargs.get("prefix", ""))
        return real_tmpdir(*args, **kwargs)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", _spy_tmpdir)
    monkeypatch.setattr(
        runner,
        "run_captured_subprocess",
        lambda *_a, **_k: runner.CapturedRun(exit_code=0, stdout_bytes=b"ok", stderr_bytes=b""),
    )
    from vice_core.schema import CommandSpec

    spec = CommandSpec(
        argv=("fake", "already_written.txt"), input_mode="file", output_mode="stdout"
    )
    res = runner.run_command_spec(spec, "ignored")
    assert res.exit_code == 0
    assert tmp_calls == []


def test_probe_tool_version_cached_reuses_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process_utils.clear_probe_cache()
    exe = tmp_path / "fake_tool"
    exe.write_text("", encoding="utf-8")
    calls: list[list[str]] = []

    def _fake_run(argv: list[str], **_k: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout=b"v1.2.3\nextra\n", stderr=b"")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    assert process_utils.probe_tool_version_cached(str(exe), version_flag="-v") == "v1.2.3"
    assert process_utils.probe_tool_version_cached(str(exe), version_flag="-v") == "v1.2.3"
    assert len(calls) == 1
    assert calls[0] == [str(exe), "-v"]
    process_utils.clear_probe_cache()


def test_accepts_kwarg_invalidates_on_method_change(monkeypatch: pytest.MonkeyPatch) -> None:
    from vice_core.registry import _accepts_kwarg

    class _Dummy:
        def execute(self, x: int, *, project_args: tuple[str, ...] = ()) -> int:
            return x

    assert _accepts_kwarg(_Dummy, "execute", "project_args") is True

    def _without_kwarg(self: Any, x: int) -> int:
        return x

    monkeypatch.setattr(_Dummy, "execute", _without_kwarg)
    assert _accepts_kwarg(_Dummy, "execute", "project_args") is False

    def _with_kwargs(self: Any, x: int, **kwargs: Any) -> int:
        return x

    monkeypatch.setattr(_Dummy, "execute", _with_kwargs)
    assert _accepts_kwarg(_Dummy, "execute", "project_args") is True

    # Non-weakrefable callable must still work without raising.
    class _Unweakrefable:
        __slots__ = ()

        def __call__(self, x: int, *, project_args: tuple[str, ...] = ()) -> int:
            return x

    monkeypatch.setattr(_Dummy, "execute", _Unweakrefable())
    assert _accepts_kwarg(_Dummy, "execute", "project_args") is True

    monkeypatch.undo()
    assert _accepts_kwarg(_Dummy, "execute", "project_args") is True


def test_preprocess_parser_normalizes_primary_and_secondary_paths() -> None:
    raw = '# 1 "dir\\\\sub.h"\nint h = 1;\n# 2 "src\\\\main.c"\nint m = 2;\n'
    parsed = preprocess_parser.parse_preprocessed_output(raw, primary_file="src\\main.c")
    assert parsed.files == ("src/main.c", "dir/sub.h")
    assert all("\\" not in f for f in parsed.files)
    assert parsed.lines[0].source_file_id == 1
    assert parsed.lines[1].source_file_id == 0


@pytest.mark.parametrize("compiler_id", ["haskell", "haskell-core"])
def test_haskell_default_o2_preserved_and_overridable(
    compiler_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = _make_reg()
    adapter = reg.get(compiler_id)
    assert adapter is not None
    mod = importlib.import_module(type(adapter).__module__)
    seen_argvs: list[tuple[str, ...]] = []

    def _fake_run(spec: Any, _src: str, **_k: Any) -> runner.RunResult:
        seen_argvs.append(tuple(spec.argv))
        out = _SAMPLE_OUTPUTS[compiler_id]
        return runner.RunResult(exit_code=0, stdout=out, stderr="", raw_bytes=len(out))

    monkeypatch.setattr(mod, "run_command_spec", _fake_run)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    res_default = compile_source(
        CompileRequest(source_text="module Main where\n", compiler_id=compiler_id),
        registry=reg,
    )
    assert res_default.ok is True
    assert "-O2" in seen_argvs[-1]

    res_override = compile_source(
        CompileRequest(
            source_text="module Main where\n",
            compiler_id=compiler_id,
            extra_args=("-O1",),
        ),
        registry=reg,
    )
    assert res_override.ok is True
    assert "-O1" in seen_argvs[-1]
    assert "-O2" not in seen_argvs[-1]


@pytest.mark.parametrize(
    ("compiler_id", "ext", "sentinel_flag"),
    [
        ("haskell", ".hs", "-XBangPatterns"),
        ("haskell-core", ".hs", "-XBangPatterns"),
        ("luajit", ".lua", "-s"),
        ("nim", ".nim", "-d:danger"),
        ("node-v8", ".js", "--harmony"),
        ("ocaml", ".ml", "-inline"),
        ("spirv", ".comp", "-DVICE_PROJ=1"),
    ],
)
def test_execute_forwards_project_args_to_final_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compiler_id: str,
    ext: str,
    sentinel_flag: str,
) -> None:
    from vice_core.config import WorkspaceTrustStore

    cfg = tmp_path / ".vice.toml"
    cfg.write_text(f'flags = ["{sentinel_flag}"]\n', encoding="utf-8")
    src = tmp_path / f"sample{ext}"
    src.write_text("x\n", encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(cfg)

    reg = _make_reg()
    adapter = reg.get(compiler_id)
    assert adapter is not None
    mod = importlib.import_module(type(adapter).__module__)
    seen_argvs: list[tuple[str, ...]] = []

    def _fake_run(spec: Any, _src: str, **_k: Any) -> runner.RunResult:
        seen_argvs.append(tuple(spec.argv))
        if compiler_id == "spirv" and "-o" in spec.argv:
            Path(spec.argv[spec.argv.index("-o") + 1]).write_bytes(b"SPV")
        out = _SAMPLE_OUTPUTS[compiler_id]
        return runner.RunResult(exit_code=0, stdout=out, stderr="", raw_bytes=len(out))

    monkeypatch.setattr(mod, "run_command_spec", _fake_run)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    if compiler_id == "spirv":
        monkeypatch.setattr(
            adapter,
            "_resolve_tools",
            lambda *_a, **_k: ("glslang", "/usr/bin/glslangValidator", "/usr/bin/spirv-dis"),
        )

    res = compile_source(
        CompileRequest(
            source_text="x\n",
            source_path=str(src),
            cwd=str(tmp_path),
            compiler_id=compiler_id,
        ),
        registry=reg,
        trust_store=store,
    )
    assert res.ok is True
    assert any(sentinel_flag in argv for argv in seen_argvs), seen_argvs
