"""Built-in Zig compiler adapter (``zig build-obj -femit-asm``)."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import ZIG_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


class ZigAdapter:
    """Compiles Zig sources via ``zig build-obj -femit-asm={output} -fno-emit-bin``."""

    #: ``zig build-obj`` exposes no optimization-remark flags and rejects ``-mllvm``.
    supports_remarks = False
    remarks_unsupported_reason = (
        "zig build-obj has no optimization-remark flags (-mllvm/-pass-remarks are rejected)"
    )

    def __init__(
        self,
        *,
        adapter_id: str = "zig",
        executable_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._executable_override = executable_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Zig (zig build-obj)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("zig",)

    def detect(self) -> CompilerDescriptor:
        resolved = self._executable_override or shutil.which("zig")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "zig",
            languages=self.languages,
            available=resolved is not None,
            version="",
            target="",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return ZIG_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._executable_override or shutil.which("zig") or "zig"
        # Zig 0.14+ defaults to its self-hosted x86_64 backend in Debug mode,
        # which silently writes an empty file for ``-femit-asm``. Request the
        # LLVM backend unless the caller explicitly chose one.
        user_args = (*project_args, *req.extra_args)
        llvm_flag = () if any(a in ("-fllvm", "-fno-llvm") for a in user_args) else ("-fllvm",)
        argv = (
            exe,
            "build-obj",
            "-femit-asm={output}",
            "-fno-emit-bin",
            *llvm_flag,
            *project_args,
            *req.extra_args,
            "{input}",
        )
        cwd = cwd_override or req.cwd
        if cwd is None and req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                cwd = str(parent)
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="file",
            cwd=cwd,
            temp_suffix=".zig",
            template_indices=(2, len(argv) - 1),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(
            raw_text,
            source_path=req.source_path,
            demangle=req.demangle,
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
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
            target=spec.target,
            args=spec.argv[1:],
        )
