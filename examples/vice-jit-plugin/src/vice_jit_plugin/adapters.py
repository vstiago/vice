"""Trust-gated runtime-JIT adapters for .NET (`DOTNET_JitDisasm`) & Julia (`code_native`) (#303).

Because JIT disassembly requires executing the runtime (and potentially user
code), BOTH adapters stay out-of-core under ``examples/`` and REFUSE to run
unless explicitly opted in via environment variables:

* ``VICE_DOTNET_TRUST_EXEC=1`` for :class:`DotNetJitAdapter`
* ``VICE_JULIA_TRUST_EXEC=1`` for :class:`JuliaNativeAdapter`
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

DOTNET_TRUST_ENV = "VICE_DOTNET_TRUST_EXEC"
JULIA_TRUST_ENV = "VICE_JULIA_TRUST_EXEC"

_EMPTY_POLICY = FlagPolicy(name="jit-plugin", style="gnu")


def _is_trusted(env_var: str) -> bool:
    return os.environ.get(env_var, "").strip() in ("1", "true", "yes")


class DotNetJitAdapter:
    """Out-of-core .NET RyuJIT disassembly adapter (``DOTNET_JitDisasm``)."""

    def __init__(self, *, executable_override: str | None = None) -> None:
        self._exe_override = executable_override

    @property
    def id(self) -> str:
        return "dotnet-jit"

    @property
    def name(self) -> str:
        return ".NET RyuJIT Disasm (trust-gated plugin)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("cs", "csharp")

    def flag_policy(self) -> FlagPolicy:
        return _EMPTY_POLICY

    def detect(self) -> CompilerDescriptor:
        exe = self._exe_override or shutil.which("dotnet")
        return CompilerDescriptor(
            id=self.id,
            name=self.name,
            executable=exe or "dotnet",
            languages=self.languages,
            available=exe is not None,
            target="dotnet-ryujit",
            source="plugin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("dotnet") or "dotnet"
        argv = (
            exe,
            "run",
            "-c",
            "Release",
            "--no-restore",
            *project_args,
        )
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            env={"DOTNET_JitDisasm": "*", "DOTNET_TieredCompilation": "0"},
            target="dotnet-ryujit",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        if not _is_trusted(DOTNET_TRUST_ENV):
            return RunResult(
                exit_code=1,
                stdout="",
                raw_bytes=0,
                stderr=(
                    f"dotnet-jit executes compiled .NET code. "
                    f"Set {DOTNET_TRUST_ENV}=1 to explicitly opt in."
                ),
            )
        exe = self._exe_override or shutil.which("dotnet") or "dotnet"
        # Forward any validated project/extra flags appended after "--no-restore".
        argv_list = list(spec.argv)
        try:
            nr_idx = argv_list.index("--no-restore")
            extra = tuple(argv_list[nr_idx + 1 :])
        except ValueError:
            extra = req.extra_args
        # Strip any conflicting --project flag so compilation stays in our temp dir.
        forwarded: list[str] = []
        skip_next = False
        for tok in extra:
            if skip_next:
                skip_next = False
                continue
            if tok == "--project":
                skip_next = True
                continue
            if tok.startswith("--project="):
                continue
            forwarded.append(tok)
        with tempfile.TemporaryDirectory(prefix="vice-dotnet-") as tmpdir:
            root = Path(tmpdir)
            (root / "Program.cs").write_text(req.source_text, encoding="utf-8")
            (root / "vice_jit.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                "<OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>"
                "</PropertyGroup></Project>\n",
                encoding="utf-8",
            )
            run_spec = CommandSpec(
                argv=(
                    exe,
                    "run",
                    "-c",
                    "Release",
                    "--no-restore",
                    *forwarded,
                    "--project",
                    str(root),
                ),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                env={"DOTNET_JitDisasm": "*", "DOTNET_TieredCompilation": "0"},
                target="dotnet-ryujit",
            )
            return run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(raw_text, primary_file=req.source_path or "Program.cs")

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self.id,
            executable=spec.argv[0] if spec.argv else "dotnet",
            target="dotnet-ryujit",
            args=spec.argv[1:],
        )


class JuliaNativeAdapter:
    """Out-of-core Julia ``code_native`` adapter (trust-gated).

    Expects the buffer to invoke ``@code_native`` / ``code_native(...)`` directly
    and print the resulting native assembly to stdout.
    """

    def __init__(self, *, executable_override: str | None = None) -> None:
        self._exe_override = executable_override

    @property
    def id(self) -> str:
        return "julia-native"

    @property
    def name(self) -> str:
        return "Julia code_native (trust-gated plugin)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("julia",)

    def flag_policy(self) -> FlagPolicy:
        return _EMPTY_POLICY

    def detect(self) -> CompilerDescriptor:
        exe = self._exe_override or shutil.which("julia")
        return CompilerDescriptor(
            id=self.id,
            name=self.name,
            executable=exe or "julia",
            languages=self.languages,
            available=exe is not None,
            target="julia-native",
            source="plugin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("julia") or "julia"
        return CommandSpec(
            argv=(exe, "--startup-file=no", "--history-file=no", *project_args, "--"),
            input_mode="file",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            target="julia-native",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        if not _is_trusted(JULIA_TRUST_ENV):
            return RunResult(
                exit_code=1,
                stdout="",
                raw_bytes=0,
                stderr=(
                    f"julia-native executes Julia code to emit code_native(). "
                    f"Set {JULIA_TRUST_ENV}=1 to explicitly opt in."
                ),
            )
        exe = self._exe_override or shutil.which("julia") or "julia"
        argv_list = list(spec.argv)
        try:
            hf_idx = argv_list.index("--history-file=no")
            dd_idx = argv_list.index("--", hf_idx + 1)
            extra = tuple(argv_list[hf_idx + 1 : dd_idx])
        except ValueError:
            extra = req.extra_args
        with tempfile.TemporaryDirectory(prefix="vice-julia-") as tmpdir:
            src = Path(tmpdir) / "snippet.jl"
            src.write_text(req.source_text, encoding="utf-8")
            run_spec = CommandSpec(
                argv=(exe, "--startup-file=no", "--history-file=no", *extra, "--", str(src)),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                target="julia-native",
            )
            return run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(raw_text, primary_file=req.source_path or "snippet.jl")

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self.id,
            executable=spec.argv[0] if spec.argv else "julia",
            target="julia-native",
            args=spec.argv[1:],
        )
