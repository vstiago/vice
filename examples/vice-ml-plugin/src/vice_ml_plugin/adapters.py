"""Trust-gated out-of-core adapters for Triton, TorchInductor, and JAX StableHLO/HLO.

Each adapter requires ``VICE_ML_TRUST_EXEC=1`` before spawning an isolated
``python -I`` subprocess (``shell=False``). Output is parsed with ``vice-core``'s
pure MLIR and PTX parsers so source-line sync works out of the box.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import FlagPolicy, ValueFlag, is_safe_value
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.mlir import parse_mlir
from vice_core.parsers.ptx import parse_ptx_assembly
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

TRUST_ENV_VAR = "VICE_ML_TRUST_EXEC"

ML_STAGE_POLICY = FlagPolicy(
    name="ml-plugin",
    style="gnu",
    exact=frozenset({"-ttir", "-ttgir", "-ptx", "-hlo", "-stablehlo"}),
    value_flags=(ValueFlag("-stage", is_safe_value, joiners=("=",)),),
)


def _is_ml_exec_trusted() -> bool:
    return os.environ.get(TRUST_ENV_VAR, "").strip() in ("1", "true", "yes")


class _BaseMlAdapter:
    _id: str
    _name: str
    _module_name: str
    _target: str
    _driver_snippet: str

    def __init__(self, *, python_override: str | None = None) -> None:
        self._python_override = python_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def languages(self) -> tuple[str, ...]:
        return ("python",)

    def detect(self) -> CompilerDescriptor:
        available = importlib.util.find_spec(self._module_name) is not None
        return CompilerDescriptor(
            id=self._id,
            name=self._name,
            executable=self._python_override or sys.executable,
            languages=self.languages,
            available=available,
            version="",
            target=self._target,
            source="plugin",
        )

    def flag_policy(self) -> FlagPolicy:
        return ML_STAGE_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._python_override or sys.executable
        argv = (exe, "-I", "-c", self._driver_snippet, *project_args, *req.extra_args)
        return CommandSpec(
            argv=argv,
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            target=self._target,
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        if not _is_ml_exec_trusted():
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=(
                    f"{self._name} executes Python code to trace/compile kernels. "
                    f"Set {TRUST_ENV_VAR}=1 to explicitly opt in."
                ),
                raw_bytes=0,
            )
        return run_command_spec(
            spec,
            req.source_text,
            timeout_ms=req.timeout_ms,
            max_output_bytes=req.max_output_bytes,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0],
            version="",
            target=self._target,
            args=spec.argv[1:],
        )


class TritonAdapter(_BaseMlAdapter):
    """Inspects Triton kernel TTIR/PTX output when ``triton`` is installed."""

    _id = "triton"
    _name = "Triton (TTIR / PTX)"
    _module_name = "triton"
    _target = "nvptx64"
    _driver_snippet = (
        "import sys, triton; "
        "src = sys.stdin.read(); "
        "ns = {}; exec(compile(src, '<vice-triton>', 'exec'), ns); "
        "print(ns.get('__vice_ir__', '// Define __vice_ir__ = compiled.asm[\"ptx\"]'))"
    )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        if "--ptx" in req.extra_args:
            return parse_ptx_assembly(
                raw_text,
                source_path=req.source_path,
                demangle=req.demangle,
                filter_directives=req.filter_directives,
                filter_comments=req.filter_comments,
                max_lines=req.max_lines,
            )
        return parse_mlir(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )


class TorchInductorAdapter(_BaseMlAdapter):
    """Inspects TorchInductor lowered IR/code when ``torch`` is installed."""

    _id = "torch-inductor"
    _name = "PyTorch TorchInductor"
    _module_name = "torch"
    _target = "mlir"
    _driver_snippet = (
        "import sys, torch; "
        "src = sys.stdin.read(); "
        "ns = {}; exec(compile(src, '<vice-torch>', 'exec'), ns); "
        "print(ns.get('__vice_ir__', '// Define __vice_ir__ with Inductor output'))"
    )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_mlir(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )


class JaxHloAdapter(_BaseMlAdapter):
    """Inspects JAX StableHLO/HLO lowering when ``jax`` is installed."""

    _id = "jax-hlo"
    _name = "JAX (StableHLO / HLO)"
    _module_name = "jax"
    _target = "mlir"
    _driver_snippet = (
        "import sys, jax; "
        "src = sys.stdin.read(); "
        "ns = {}; exec(compile(src, '<vice-jax>', 'exec'), ns); "
        "print(ns.get('__vice_ir__', '// Define __vice_ir__ = fn.lower(...).as_text()'))"
    )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_mlir(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )
