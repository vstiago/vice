"""Regression tests for ``on_process_start`` forwarding through ``compile_source()``."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from vice_core.adapters.base import (
    CompilerAdapter,
    ExecutableAdapter,
    FlagPolicyAdapter,
    ProjectNoticesAdapter,
    RemarksAdapter,
    RemarksUnsupportedInfo,
    SupportsRemarksFlag,
)
from vice_core.adapters.c_cpp import ClangAdapter
from vice_core.adapters.haskell import HaskellAsmAdapter, HaskellCoreAdapter
from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.llvm_ir import LlvmIrAdapter
from vice_core.adapters.luajit import LuaJitAdapter
from vice_core.adapters.nim_odin import NimAdapter
from vice_core.adapters.node_v8 import NodeV8Adapter
from vice_core.adapters.ocaml import OcamlAdapter
from vice_core.adapters.preprocess import PreprocessAdapter
from vice_core.adapters.rust import RustcAdapter
from vice_core.adapters.spirv import SpirvAdapter
from vice_core.adapters.zig import ZigAdapter
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

JIT_PLUGIN_SRC = Path(__file__).resolve().parents[2] / "examples" / "vice-jit-plugin" / "src"


def _import_jit_plugin() -> tuple[type[Any], type[Any]]:
    if str(JIT_PLUGIN_SRC) not in sys.path:
        sys.path.insert(0, str(JIT_PLUGIN_SRC))
    from vice_jit_plugin.adapters import DotNetJitAdapter, JuliaNativeAdapter

    return DotNetJitAdapter, JuliaNativeAdapter


def _make_registry(adapter: CompilerAdapter) -> CompilerRegistry:
    reg = CompilerRegistry(load_defaults=False, load_plugins=False)
    reg.register(adapter)
    return reg


@pytest.mark.parametrize(
    ("module_name", "adapter_id", "source"),
    [
        ("vice_core.adapters.haskell", "haskell", "f x = x\n"),
        ("vice_core.adapters.haskell", "haskell-core", "f x = x\n"),
        ("vice_core.adapters.luajit", "luajit", "return 1\n"),
        ("vice_core.adapters.nim_odin", "nim", "echo 1\n"),
        ("vice_core.adapters.node_v8", "node-v8", "function f(){}\n"),
        ("vice_core.adapters.ocaml", "ocaml", "let f x = x\n"),
        ("vice_jit_plugin.adapters", "dotnet-jit", "class P {}\n"),
        ("vice_jit_plugin.adapters", "julia-native", "1 + 1\n"),
    ],
)
def test_compile_source_forwards_on_process_start_single_step(
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
    adapter_id: str,
    source: str,
) -> None:
    dotnet_cls, julia_cls = _import_jit_plugin()
    monkeypatch.setenv("VICE_DOTNET_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_JULIA_TRUST_EXEC", "1")

    adapters: dict[str, CompilerAdapter] = {
        "haskell": HaskellAsmAdapter(executable_override="/bin/ghc"),
        "haskell-core": HaskellCoreAdapter(executable_override="/bin/ghc"),
        "luajit": LuaJitAdapter(executable_override="/bin/luajit"),
        "nim": NimAdapter(executable_override="/bin/nim"),
        "node-v8": NodeV8Adapter(executable_override="/bin/node"),
        "ocaml": OcamlAdapter(executable_override="/bin/ocamlopt"),
        "dotnet-jit": dotnet_cls(executable_override="/bin/dotnet"),
        "julia-native": julia_cls(executable_override="/bin/julia"),
    }
    adapter = adapters[adapter_id]
    seen: list[object] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        on_process_start: object = None,
        **kwargs: object,
    ) -> RunResult:
        _ = (spec, source_text, kwargs)
        seen.append(on_process_start)
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    def _on_start(proc: subprocess.Popen[bytes]) -> None:
        _ = proc

    monkeypatch.setattr(f"{module_name}.run_command_spec", _fake_run)
    reg = _make_registry(adapter)
    res = compile_source(
        CompileRequest(source_text=source, compiler_id=adapter_id),
        registry=reg,
        on_process_start=_on_start,
    )
    assert res.ok, f"{adapter_id} failed: {res.raw_stderr}"
    assert seen == [_on_start], f"{adapter_id} did not forward on_process_start"


def test_compile_source_forwards_on_process_start_spirv_both_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, object]] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        on_process_start: object = None,
        **kwargs: object,
    ) -> RunResult:
        _ = (source_text, kwargs)
        exe = Path(spec.argv[0]).name
        seen.append((exe, on_process_start))
        if "-o" in spec.argv:
            out_path = Path(spec.argv[spec.argv.index("-o") + 1])
            out_path.write_bytes(b"\x03\x02\x23\x07")
            return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)
        return RunResult(
            exit_code=0, stdout="; SPIR-V\nOpCapability Shader\n", stderr="", raw_bytes=30
        )

    def _on_start(proc: subprocess.Popen[bytes]) -> None:
        _ = proc

    monkeypatch.setattr("vice_core.adapters.spirv.run_command_spec", _fake_run)
    adapter = SpirvAdapter(
        frontend_override="/bin/glslangValidator",
        disassembler_override="/bin/spirv-dis",
    )
    reg = _make_registry(adapter)
    res = compile_source(
        CompileRequest(source_text="void main() {}\n", compiler_id="spirv", source_path="s.comp"),
        registry=reg,
        on_process_start=_on_start,
    )
    assert res.ok, res.raw_stderr
    assert seen == [
        ("glslangValidator", _on_start),
        ("spirv-dis", _on_start),
    ]


def test_runtime_checkable_hook_protocols() -> None:
    dotnet_cls, julia_cls = _import_jit_plugin()
    for adapter in (
        HaskellAsmAdapter(),
        HaskellCoreAdapter(),
        LuaJitAdapter(),
        NimAdapter(),
        NodeV8Adapter(),
        OcamlAdapter(),
        SpirvAdapter(),
        dotnet_cls(),
        julia_cls(),
    ):
        assert isinstance(adapter, ExecutableAdapter)
        assert isinstance(adapter, FlagPolicyAdapter)

    clang = ClangAdapter()
    assert isinstance(clang, RemarksAdapter)
    assert isinstance(clang, SupportsRemarksFlag)
    assert clang.supports_remarks is True

    rustc = RustcAdapter()
    assert isinstance(rustc, RemarksAdapter)
    assert not isinstance(rustc, SupportsRemarksFlag)

    for no_remarks in (ZigAdapter(), PreprocessAdapter(), LlvmIrAdapter()):
        assert isinstance(no_remarks, SupportsRemarksFlag)
        assert no_remarks.supports_remarks is False
        assert isinstance(no_remarks, RemarksUnsupportedInfo)
        assert no_remarks.remarks_unsupported_reason

    assert isinstance(JavaAdapter(), ProjectNoticesAdapter)
