"""Two-step LLVM Machine Code Analyzer adapter (``clang -S`` -> ``llvm-mca``)."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import (
    _find_compiler,
    _probe_compiler,
    extract_explicit_target,
    infer_c_cpp_language,
    is_x86_target,
)
from vice_core.flag_policy import LLVM_MCA_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.llvm_mca import parse_llvm_mca_report
from vice_core.process_utils import find_llvm_tool
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_MCA_FLAG_PREFIXES: tuple[str, ...] = (
    "-mcpu=",
    "--mcpu=",
    "-mtriple=",
    "--mtriple=",
    "-iterations=",
    "--iterations=",
    "-output-asm-variant=",
    "--output-asm-variant=",
    "-skip-unsupported-instructions=",
    "--skip-unsupported-instructions=",
    "-timeline-max-iterations=",
    "-timeline-max-cycles=",
)
_MCA_EXACT_FLAGS: frozenset[str] = frozenset(
    {
        "-timeline",
        "--timeline",
        "-bottleneck-analysis",
        "--bottleneck-analysis",
        "-dispatch-stats",
        "--dispatch-stats",
        "-register-file-stats",
        "--register-file-stats",
        "-scheduler-stats",
        "--scheduler-stats",
        "-retire-stats",
        "--retire-stats",
        "-instruction-info",
        "--instruction-info",
        "-instruction-tables",
        "--instruction-tables",
        "-resource-pressure",
        "--resource-pressure",
        "-all-views",
        "--all-views",
        "-all-stats",
        "--all-stats",
    }
)


def _find_llvm_mca() -> str | None:
    return find_llvm_tool(("llvm-mca",))


def split_mca_args(args: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split user/project flags into ``(compiler_args, llvm_mca_args)``."""
    comp_args: list[str] = []
    mca_args: list[str] = []
    idx = 0
    n = len(args)
    while idx < n:
        tok = args[idx]
        if tok in ("-mcpu", "--mcpu", "-mtriple", "--mtriple", "-iterations", "--iterations"):
            mca_args.append(tok)
            if idx + 1 < n:
                mca_args.append(args[idx + 1])
                idx += 2
                continue
        elif tok in _MCA_EXACT_FLAGS or tok.startswith(_MCA_FLAG_PREFIXES):
            mca_args.append(tok)
        else:
            comp_args.append(tok)
        idx += 1
    return comp_args, mca_args


class LlvmMcaAdapter:
    """Compiles C/C++ with Clang to assembly and runs ``llvm-mca`` cycle/pressure analysis."""

    def __init__(
        self,
        *,
        adapter_id: str = "llvm-mca",
        compiler_override: str | None = None,
        mca_override: str | None = None,
        target_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._compiler_override = compiler_override
        self._mca_override = mca_override
        self._target_override = target_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "LLVM Machine Code Analyzer (llvm-mca)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("c", "cpp")

    def _resolve_compiler(self, lang: str) -> str | None:
        if self._compiler_override:
            return self._compiler_override
        candidates = ("clang++", "clang") if lang == "c++" else ("clang", "clang++")
        for cand in candidates:
            found = _find_compiler(cand)
            if found:
                return found
        return None

    def _resolve_mca(self) -> str | None:
        if self._mca_override:
            return self._mca_override
        return _find_llvm_mca()

    def detect(self) -> CompilerDescriptor:
        comp = self._resolve_compiler("c++")
        mca = self._resolve_mca()
        available = comp is not None and mca is not None
        version, target = (
            ("", self._target_override or "")
            if self._target_override is not None
            else (_probe_compiler(comp) if comp is not None else ("", ""))
        )
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=mca or "llvm-mca",
            languages=self.languages,
            available=available,
            version=version,
            target=target,
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return LLVM_MCA_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        lang = infer_c_cpp_language(filetype=req.filetype, source_path=req.source_path)
        comp = self._resolve_compiler(lang) or ("clang++" if lang == "c++" else "clang")
        comp_args, _ = split_mca_args([*project_args, *req.extra_args])

        has_opt = any(a.startswith("-O") for a in comp_args)
        argv: list[str] = [comp, "-S", "-x", lang]
        if not has_opt:
            argv.append("-O2")
        if req.source_path:
            parent = str(Path(req.source_path).resolve().parent)
            argv.extend(["-iquote", parent])
        argv.extend(comp_args)
        argv.extend(["-", "-o", "-"])

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            stdin_filename=req.source_path or "<stdin>",
            temp_suffix=".cpp" if lang == "c++" else ".c",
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
        mca = self._resolve_mca()
        if mca is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="llvm-mca not found on PATH",
                compile_ms=0,
                raw_bytes=0,
                not_found=True,
            )

        step1 = run_command_spec(
            spec,
            req.source_text,
            timeout_ms=req.timeout_ms,
            max_output_bytes=req.max_output_bytes,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )
        if step1.not_found or step1.timed_out or step1.cancelled or step1.exit_code != 0:
            return step1

        _, mca_extra = split_mca_args([*project_args, *req.extra_args])
        explicit_target = extract_explicit_target(spec.argv)
        if self._target_override is not None:
            eff_target = explicit_target or self._target_override
        else:
            _, default_target = _probe_compiler(spec.argv[0]) if spec.argv else ("", "")
            eff_target = explicit_target or default_target

        mca_argv: list[str] = [mca, "-instruction-info", "-resource-pressure"]
        has_variant = any(
            a.startswith(("-output-asm-variant", "--output-asm-variant")) for a in mca_extra
        )
        if not has_variant and req.syntax == "intel" and is_x86_target(eff_target):
            mca_argv.append("-output-asm-variant=1")
        if explicit_target and not any(a.startswith(("-mtriple", "--mtriple")) for a in mca_extra):
            mca_argv.append(f"-mtriple={explicit_target}")
        mca_argv.extend(mca_extra)

        mca_spec = CommandSpec(
            argv=tuple(mca_argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=spec.cwd,
            stdin_filename=spec.stdin_filename,
            temp_suffix=".s",
        )
        remaining_ms = max(1000, req.timeout_ms - step1.compile_ms)
        step2 = run_command_spec(
            mca_spec,
            step1.stdout,
            timeout_ms=remaining_ms,
            max_output_bytes=req.max_output_bytes,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )
        combined_stderr = "\n".join(s for s in (step1.stderr.strip(), step2.stderr.strip()) if s)
        return RunResult(
            exit_code=step2.exit_code,
            stdout=step2.stdout,
            stderr=combined_stderr,
            compile_ms=step1.compile_ms + step2.compile_ms,
            raw_bytes=step2.raw_bytes,
            timed_out=step2.timed_out,
            cancelled=step2.cancelled,
            truncated=step2.truncated,
            not_found=step2.not_found,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_llvm_mca_report(
            raw_text,
            source_file=req.source_path or "<stdin>",
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self._id,
            executable=desc.executable,
            version=desc.version,
            target=desc.target,
            args=tuple(spec.argv[1:]),
        )
