"""Built-in Rust compiler adapter (``rustc --emit=asm``)."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import extract_explicit_target, is_x86_target
from vice_core.demangle import Demangler
from vice_core.flag_policy import RUSTC_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.parsers.opt_remarks import MAX_REMARKS, RawRemark, parse_rustc_remarks
from vice_core.process_utils import probe_rustc_cached
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _probe_rustc(executable: str) -> tuple[str, str]:
    return probe_rustc_cached(executable)


class RustcAdapter:
    """Compiles Rust sources via ``rustc --emit=asm`` with DWARF/CodeView & Rust demangling."""

    def __init__(
        self,
        *,
        adapter_id: str = "rustc",
        executable_override: str | None = None,
        target_override: str | None = None,
        version_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._executable_override = executable_override
        self._target_override = target_override
        self._version_override = version_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Rust (rustc)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("rust", "rs")

    @property
    def demangler(self) -> Demangler | None:
        return self._demangler

    def _resolve_exe(self) -> str:
        if self._executable_override:
            return self._executable_override
        return shutil.which("rustc") or "rustc"

    def _get_version_and_target(self, executable: str) -> tuple[str, str]:
        if self._version_override is not None or self._target_override is not None:
            return (self._version_override or "", self._target_override or "")
        return _probe_rustc(executable)

    def detect(self) -> CompilerDescriptor:
        resolved = self._executable_override or shutil.which("rustc")
        exe = resolved or "rustc"
        available = resolved is not None
        version, target = self._get_version_and_target(exe) if available else ("", "")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=exe,
            languages=self.languages,
            available=available,
            version=version,
            target=target,
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return RUSTC_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._resolve_exe()
        _, default_target = self._get_version_and_target(exe)
        combined = [*project_args, *req.extra_args]
        effective_target = extract_explicit_target(combined) or default_target

        argv: list[str] = [
            exe,
            "--crate-type",
            "lib",
            "--emit=asm=-",
            "--color=never",
        ]
        if not any(arg.startswith("debuginfo=") or arg == "-g" for arg in combined):
            argv.extend(["-C", "debuginfo=1"])
        if req.syntax == "intel" and is_x86_target(effective_target):
            argv.extend(["-C", "llvm-args=-x86-asm-syntax=intel"])
        # Opt-in LLVM optimization remarks on stderr (stable, -Z-free).
        if req.remarks != "off" and not any(arg.startswith("remark=") for arg in combined):
            argv.extend(["-C", "remark=all"])

        argv.extend(combined)
        argv.append("-")

        cwd = cwd_override or req.cwd
        if cwd is None and req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                cwd = str(parent)

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd,
            stdin_filename="<anon>",
            target=effective_target,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(
            raw_text,
            source_path=req.source_path or "<anon>",
            demangle=req.demangle,
            abi="rust",
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def parse_remarks(self, remarks_text: str, stderr: str, req: CompileRequest) -> list[RawRemark]:
        """Parse ``-C remark=all`` notes from rustc stderr."""
        _ = remarks_text
        return parse_rustc_remarks(stderr, mode=req.remarks, limit=MAX_REMARKS + 1)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        exe = spec.argv[0]
        version, probed_target = self._get_version_and_target(exe)
        return CompilerInfo(
            id=self._id,
            executable=exe,
            version=version,
            target=spec.target or probed_target,
            args=spec.argv[1:],
        )
