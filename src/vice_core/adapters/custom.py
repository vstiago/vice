"""Declarative user-configured compiler adapter (from user-owned compilers.toml)."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.config import CustomCompilerConfig
from vice_core.demangle import Demangler
from vice_core.flag_policy import FlagPolicy, policy_from_user_allowlist
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.parsers.llvm_ir import parse_llvm_ir
from vice_core.schema import (
    AsmLine,
    CommandSpec,
    CompileRequest,
    CompilerInfo,
    Diagnostic,
    LineMappings,
)


def _parse_passthrough(raw_text: str, *, max_lines: int) -> ParsedAssembly:
    raw_lines = raw_text.replace("\r\n", "\n").splitlines()
    truncated = len(raw_lines) > max_lines
    sliced = raw_lines[:max_lines]
    asm_lines = tuple(
        AsmLine(asm_line=idx, text=line, kind="instruction")
        for idx, line in enumerate(sliced, start=1)
    )
    return ParsedAssembly(
        files=(),
        lines=asm_lines,
        mappings=LineMappings(),
        instruction_count=len(asm_lines),
        truncated=truncated,
    )


class CustomAdapter:
    """Adapter instantiated from a user-owned :class:`CustomCompilerConfig`."""

    def __init__(
        self,
        config: CustomCompilerConfig,
        *,
        demangler: Demangler | None = None,
    ) -> None:
        self._config = config
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._config.id

    @property
    def name(self) -> str:
        return self._config.name

    @property
    def languages(self) -> tuple[str, ...]:
        return self._config.languages

    def detect(self) -> CompilerDescriptor:
        exe = self._config.executable
        available = Path(exe).is_file() or shutil.which(exe) is not None
        return CompilerDescriptor(
            id=self._config.id,
            name=self._config.name,
            executable=exe,
            languages=self._config.languages,
            available=available,
            version="",
            target=self._config.target,
            source="user",
        )

    def flag_policy(self) -> FlagPolicy | None:
        """Flags untrusted callers may pass: only the user's ``mcp_allowed_args`` opt-in."""
        allowed = self._config.mcp_allowed_args
        if allowed is None:
            return None
        return policy_from_user_allowlist(f"{self._config.id} mcp_allowed_args", allowed)

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        source_dir = str(Path(req.source_path).parent) if req.source_path else ""
        rendered_args = [arg.replace("{source_dir}", source_dir) for arg in self._config.args]
        argv = (self._config.executable, *rendered_args, *project_args, *req.extra_args)
        cwd = cwd_override or req.cwd or (source_dir or None)
        return CommandSpec(
            argv=argv,
            input_mode=self._config.input_mode,
            output_mode=self._config.output_mode,
            cwd=cwd,
            temp_suffix=self._config.temp_suffix,
            target=self._config.target,
            template_indices=tuple(range(1, 1 + len(rendered_args))),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        if self._config.parser == "passthrough":
            return _parse_passthrough(raw_text, max_lines=req.max_lines)
        if self._config.parser == "llvm-ir":
            return parse_llvm_ir(
                raw_text,
                source_path=req.source_path or "<stdin>",
                demangle=req.demangle,
                demangler=self._demangler,
                filter_directives=req.filter_directives,
                filter_comments=req.filter_comments,
                max_lines=req.max_lines,
            )
        return parse_gas_assembly(
            raw_text,
            source_path=req.source_path or "<stdin>",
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
            id=self._config.id,
            executable=spec.argv[0],
            version="",
            target=spec.target,
            args=spec.argv[1:],
        )
