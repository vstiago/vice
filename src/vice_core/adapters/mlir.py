"""MLIR compiler adapter (``mlir-opt --mlir-print-debuginfo``).

Runs ``mlir-opt`` safely via stdin/stdout (``shell=False``) to inspect dialect
lowering, canonicalization, CSE, and optimization passes with source-line
debug location tracking.

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import MLIR_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.mlir import parse_mlir
from vice_core.process_utils import probe_compiler_cached
from vice_core.schema import (
    CommandSpec,
    CompileRequest,
    CompilerInfo,
    Diagnostic,
)


def _discover_mlir_opt() -> str | None:
    """Locate ``mlir-opt`` on PATH (including versioned LLVM installs like ``mlir-opt-19``)."""
    direct = shutil.which("mlir-opt")
    if direct:
        return direct
    for ver in ("21", "20", "19", "18", "17", "16"):
        candidate = shutil.which(f"mlir-opt-{ver}")
        if candidate:
            return candidate
    return None


class MlirAdapter:
    """Runs ``mlir-opt`` on ``.mlir`` buffers and maps debug locations back to source lines."""

    def __init__(
        self,
        *,
        adapter_id: str = "mlir",
        executable_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._executable_override = executable_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "MLIR (mlir-opt)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("mlir",)

    def _resolve_driver(self) -> str | None:
        if self._executable_override:
            return self._executable_override
        return _discover_mlir_opt()

    def detect(self) -> CompilerDescriptor:
        exe = self._resolve_driver()
        version = ""
        if exe is not None:
            version, _ = probe_compiler_cached(exe, allow_dumpmachine=False)
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=exe or "mlir-opt",
            languages=self.languages,
            available=exe is not None,
            version=version,
            target="mlir",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return MLIR_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._resolve_driver() or "mlir-opt"
        combined: list[str] = [*project_args, *req.extra_args]
        argv: list[str] = [exe, "--mlir-print-debuginfo"]
        argv.extend(combined)
        argv.append("-")

        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd or source_dir,
            stdin_filename="<stdin>",
            target="mlir",
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_mlir(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0],
            version="",
            target=spec.target or "mlir",
            args=spec.argv[1:],
        )
