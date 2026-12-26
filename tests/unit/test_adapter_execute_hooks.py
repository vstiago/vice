"""Regression tests for ``on_process_start`` forwarding and adapter hook protocols."""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from vice_core.adapters.base import (
    CompilerAdapter,
    CompilerDescriptor,
    DemanglerAware,
    ExecutableAdapter,
    FlagPolicyAdapter,
    ProjectArgsExecutableAdapter,
    ProjectNoticesAdapter,
    RemarksAdapter,
    RemarksUnsupportedInfo,
    SupportsRemarksFlag,
    TrustedRootBuildCommand,
)
from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter
from vice_core.adapters.haskell import HaskellAsmAdapter, HaskellCoreAdapter
from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.llvm_ir import LlvmIrAdapter
from vice_core.adapters.llvm_mca import LlvmMcaAdapter
from vice_core.adapters.luajit import LuaJitAdapter
from vice_core.adapters.nim_odin import NimAdapter
from vice_core.adapters.node_v8 import NodeV8Adapter
from vice_core.adapters.ocaml import OcamlAdapter
from vice_core.adapters.preprocess import PreprocessAdapter
from vice_core.adapters.rust import RustcAdapter
from vice_core.adapters.spirv import SpirvAdapter
from vice_core.adapters.zig import ZigAdapter
from vice_core.config import WorkspaceTrustStore
from vice_core.flag_policy import adapter_flag_policy
from vice_core.parsers._common import ParsedAssembly
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic, LineMappings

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


def _build_single_step_adapter(adapter_id: str) -> CompilerAdapter:
    if adapter_id == "haskell":
        return HaskellAsmAdapter(executable_override="/nonexistent/ghc")
    if adapter_id == "haskell-core":
        return HaskellCoreAdapter(executable_override="/nonexistent/ghc")
    if adapter_id == "luajit":
        return LuaJitAdapter(executable_override="/nonexistent/luajit")
    if adapter_id == "nim":
        return NimAdapter(executable_override="/nonexistent/nim")
    if adapter_id == "node-v8":
        return NodeV8Adapter(executable_override="/nonexistent/node")
    if adapter_id == "ocaml":
        return OcamlAdapter(executable_override="/nonexistent/ocamlopt")
    dotnet_cls, julia_cls = _import_jit_plugin()
    if adapter_id == "dotnet-jit":
        return dotnet_cls(executable_override="/nonexistent/dotnet")  # type: ignore[no-any-return]
    return julia_cls(executable_override="/nonexistent/julia")  # type: ignore[no-any-return]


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
    monkeypatch.setenv("VICE_DOTNET_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_JULIA_TRUST_EXEC", "1")

    adapter = _build_single_step_adapter(adapter_id)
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
    tmp_path: Path,
) -> None:
    seen: list[tuple[str, object, int]] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        on_process_start: object = None,
        **kwargs: object,
    ) -> RunResult:
        _ = (source_text, kwargs)
        exe = Path(spec.argv[0]).name
        seen.append((exe, on_process_start, timeout_ms))
        if "-o" in spec.argv:
            out_path = Path(spec.argv[spec.argv.index("-o") + 1])
            out_path.write_bytes(b"\x03\x02\x23\x07")
            return RunResult(
                exit_code=0, stdout="", stderr="fe-warn\n", raw_bytes=0, compile_ms=120
            )
        return RunResult(
            exit_code=0,
            stdout="; SPIR-V\nOpCapability Shader\n",
            stderr="dis-warn\n",
            raw_bytes=30,
            compile_ms=30,
        )

    def _on_start(proc: subprocess.Popen[bytes]) -> None:
        _ = proc

    monkeypatch.setattr("vice_core.adapters.spirv.run_command_spec", _fake_run)
    adapter = SpirvAdapter(
        frontend_override="/nonexistent/glslangValidator",
        disassembler_override="/nonexistent/spirv-dis",
    )
    reg = _make_registry(adapter)
    src_path = tmp_path / "s.comp"
    res = compile_source(
        CompileRequest(
            source_text="void main() {}\n",
            compiler_id="spirv",
            source_path=str(src_path),
            timeout_ms=5000,
        ),
        registry=reg,
        on_process_start=_on_start,
    )
    assert res.ok, res.raw_stderr
    assert seen == [
        ("glslangValidator", _on_start, 5000),
        ("spirv-dis", _on_start, 4880),
    ]
    assert res.raw_stderr == "fe-warn\ndis-warn"
    assert res.stats.compile_ms == 150


def test_spirv_step1_cancelled_with_zero_exit_skips_step2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[str] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        on_process_start: object = None,
        **kwargs: object,
    ) -> RunResult:
        _ = (source_text, on_process_start, kwargs)
        calls.append(Path(spec.argv[0]).name)
        if "-o" in spec.argv:
            out_path = Path(spec.argv[spec.argv.index("-o") + 1])
            out_path.write_bytes(b"\x03\x02\x23\x07")
        return RunResult(exit_code=0, stdout="", stderr="cancelled", raw_bytes=0, cancelled=True)

    monkeypatch.setattr("vice_core.adapters.spirv.run_command_spec", _fake_run)
    adapter = SpirvAdapter(
        frontend_override="/nonexistent/glslangValidator",
        disassembler_override="/nonexistent/spirv-dis",
    )
    reg = _make_registry(adapter)
    res = compile_source(
        CompileRequest(
            source_text="void main() {}\n",
            compiler_id="spirv",
            source_path=str(tmp_path / "s.comp"),
        ),
        registry=reg,
    )
    assert not res.ok
    assert res.error_kind == "cancelled"
    assert calls == ["glslangValidator"]


def test_plugin_adapter_receives_trusted_root_and_project_args(tmp_path: Path) -> None:
    """Third-party plugins need not subclass JavaAdapter/LlvmMcaAdapter."""
    seen: dict[str, object] = {}

    class _FakePlugin:
        @property
        def id(self) -> str:
            return "fake-plugin"

        @property
        def name(self) -> str:
            return "Fake Plugin"

        @property
        def languages(self) -> tuple[str, ...]:
            return ("fake",)

        def detect(self) -> CompilerDescriptor:
            return CompilerDescriptor(
                id=self.id,
                name=self.name,
                executable="/nonexistent/fake",
                languages=self.languages,
                available=True,
                source="plugin",
            )

        def build_command(
            self,
            req: CompileRequest,
            *,
            project_args: Sequence[str] = (),
            cwd_override: str | None = None,
            trusted_root: Path | None = None,
        ) -> CommandSpec:
            _ = (req, cwd_override)
            seen["build_project_args"] = tuple(project_args)
            seen["trusted_root"] = trusted_root
            return CommandSpec(
                argv=("/nonexistent/fake",), input_mode="stdin", output_mode="stdout"
            )

        def execute(
            self,
            req: CompileRequest,
            spec: CommandSpec,
            *,
            project_args: Sequence[str] = (),
            cancel_event: threading.Event | None = None,
            on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
        ) -> RunResult:
            _ = (req, spec, cancel_event)
            seen["exec_project_args"] = tuple(project_args)
            seen["on_process_start"] = on_process_start
            return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

        def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
            _ = (raw_text, req)
            return ParsedAssembly(
                files=("<stdin>",), lines=(), mappings=LineMappings(), instruction_count=0
            )

        def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
            _ = (stderr, req)
            return ()

        def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
            _ = spec
            return CompilerInfo(id=self.id, executable="/nonexistent/fake")

    cfg = tmp_path / ".vice.toml"
    cfg.write_text('default_compiler = "fake-plugin"\nflags = ["-O2"]\n', encoding="utf-8")
    src = tmp_path / "main.fake"
    src.write_text("noop\n", encoding="utf-8")

    store = WorkspaceTrustStore(store_path=tmp_path / "trust.json")
    store.trust(cfg)

    def _on_start(proc: subprocess.Popen[bytes]) -> None:
        _ = proc

    reg = _make_registry(_FakePlugin())
    res = compile_source(
        CompileRequest(source_text="noop\n", source_path=str(src), compiler_id="fake-plugin"),
        registry=reg,
        trust_store=store,
        on_process_start=_on_start,
    )
    assert res.ok, res.raw_stderr
    assert seen == {
        "build_project_args": ("-O2",),
        "trusted_root": tmp_path.resolve(),
        "exec_project_args": ("-O2",),
        "on_process_start": _on_start,
    }


def test_runtime_checkable_and_static_hook_protocols() -> None:
    dotnet_cls, julia_cls = _import_jit_plugin()
    for adapter in (
        HaskellAsmAdapter(executable_override="/nonexistent/ghc"),
        HaskellCoreAdapter(executable_override="/nonexistent/ghc"),
        LuaJitAdapter(executable_override="/nonexistent/luajit"),
        NimAdapter(executable_override="/nonexistent/nim"),
        NodeV8Adapter(executable_override="/nonexistent/node"),
        OcamlAdapter(executable_override="/nonexistent/ocamlopt"),
        SpirvAdapter(
            frontend_override="/nonexistent/glslangValidator",
            disassembler_override="/nonexistent/spirv-dis",
        ),
        dotnet_cls(executable_override="/nonexistent/dotnet"),
        julia_cls(executable_override="/nonexistent/julia"),
    ):
        assert isinstance(adapter, ExecutableAdapter)
        assert isinstance(adapter, FlagPolicyAdapter)

    for remarks_adapter in (ClangAdapter(), GccAdapter(), RustcAdapter()):
        assert isinstance(remarks_adapter, RemarksAdapter)
        assert isinstance(remarks_adapter, DemanglerAware)

    clang = ClangAdapter()
    assert isinstance(clang, SupportsRemarksFlag)
    assert clang.supports_remarks is True

    rustc = RustcAdapter()
    assert not isinstance(rustc, SupportsRemarksFlag)

    for no_remarks in (ZigAdapter(), PreprocessAdapter(), LlvmIrAdapter()):
        assert isinstance(no_remarks, SupportsRemarksFlag)
        assert no_remarks.supports_remarks is False
        assert isinstance(no_remarks, RemarksUnsupportedInfo)
        assert no_remarks.remarks_unsupported_reason

    assert isinstance(JavaAdapter(), ProjectNoticesAdapter)

    # Static protocol conformance verified by mypy --strict.
    _mca_exec: ProjectArgsExecutableAdapter = LlvmMcaAdapter()
    _java_build: TrustedRootBuildCommand = JavaAdapter()
    _ = (_mca_exec, _java_build)


def test_adapter_flag_policy_guards_non_callable_attribute() -> None:
    class _BadPolicyAdapter:
        flag_policy = "not-callable"

    assert adapter_flag_policy(_BadPolicyAdapter()) is None
