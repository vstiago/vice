"""Two-step binary disassembly adapter (compile to ``.o`` -> ``llvm-objdump``/``objdump``)."""

from __future__ import annotations

import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import (
    _find_compiler,
    _has_debug_flag,
    _probe_compiler,
    extract_explicit_target,
    infer_c_cpp_language,
    is_x86_target,
)
from vice_core.demangle import Demangler
from vice_core.flag_policy import GNU_CC_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.objdump import parse_objdump_disassembly
from vice_core.process_utils import find_llvm_tool
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _find_objdump() -> str | None:
    return find_llvm_tool(("llvm-objdump", "objdump"))


class ObjdumpAdapter:
    """Compiles C/C++ to an object file and disassembles opcodes, addresses & relocations."""

    def __init__(
        self,
        *,
        adapter_id: str = "objdump",
        compiler_override: str | None = None,
        objdump_override: str | None = None,
        target_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._compiler_override = compiler_override
        self._objdump_override = objdump_override
        self._target_override = target_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Binary Disassembly (objdump)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("c", "cpp")

    def _resolve_compiler(self, lang: str) -> str | None:
        if self._compiler_override:
            return self._compiler_override
        candidates = ("clang++", "g++", "clang", "gcc") if lang == "c++" else ("clang", "gcc")
        for cand in candidates:
            found = _find_compiler(cand)
            if found:
                return found
        return None

    def _resolve_objdump(self) -> str | None:
        if self._objdump_override:
            return self._objdump_override
        return _find_objdump()

    def detect(self) -> CompilerDescriptor:
        comp = self._resolve_compiler("c++")
        objd = self._resolve_objdump()
        available = comp is not None and objd is not None
        version, target = (
            ("", self._target_override or "")
            if self._target_override is not None
            else (_probe_compiler(comp) if comp is not None else ("", ""))
        )
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=objd or "llvm-objdump",
            languages=self.languages,
            available=available,
            version=version,
            target=target,
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return GNU_CC_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        """Build the primary compile-to-object step metadata."""
        lang = infer_c_cpp_language(filetype=req.filetype, source_path=req.source_path)
        comp = self._resolve_compiler(lang) or "clang++"
        _, default_target = (
            ("", self._target_override)
            if self._target_override is not None
            else _probe_compiler(comp)
        )
        combined = [*project_args, *req.extra_args]
        effective_target = extract_explicit_target(combined) or default_target

        argv: list[str] = [comp, "-c"]
        if not _has_debug_flag(combined):
            if "clang" in Path(comp).name.lower():
                # Emit DWARF line tables so llvm-objdump -l decodes lines even on Windows COFF.
                argv.extend(["-gdwarf", "-g1"])
            else:
                argv.append("-g1")
        if "clang" in Path(comp).name.lower():
            argv.append("-fno-color-diagnostics")
        else:
            argv.append("-fdiagnostics-color=never")

        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)
                argv.extend(["-iquote", source_dir])

        argv.extend(combined)
        if "-x" not in combined:
            argv.extend(["-x", lang])
        argv.extend(["-", "-o", "{output}"])

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="file",
            cwd=cwd_override or req.cwd or source_dir,
            target=effective_target,
            template_indices=(len(argv) - 1,),
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        """Two-step execution: compile source to ``.o``, then disassemble with objdump."""
        objd = self._resolve_objdump()
        if objd is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="llvm-objdump / objdump not found on PATH",
                raw_bytes=0,
                not_found=True,
            )

        with tempfile.TemporaryDirectory(prefix="vice_obj_", ignore_cleanup_errors=True) as td:
            obj_path = Path(td) / "unit.o"
            eligible = (
                frozenset(spec.template_indices) if spec.template_indices is not None else None
            )
            step1_argv = tuple(
                arg.replace(spec.output_placeholder, str(obj_path))
                if (eligible is None or i in eligible)
                else arg
                for i, arg in enumerate(spec.argv)
            )
            step1_spec = CommandSpec(
                argv=step1_argv,
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                env=spec.env,
                target=spec.target,
            )
            step1 = run_command_spec(
                step1_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if step1.exit_code != 0 or step1.not_found or step1.timed_out or step1.cancelled:
                return step1

            objd_argv: list[str] = [objd, "-d", "-l", "-r"]
            if req.demangle:
                objd_argv.append("--demangle")
            if req.syntax == "intel" and is_x86_target(spec.target):
                objd_argv.extend(["-M", "intel"])
            objd_argv.append(str(obj_path))

            step2_spec = CommandSpec(
                argv=tuple(objd_argv),
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                target=spec.target,
            )
            remaining_ms = max(1000, req.timeout_ms - step1.compile_ms)
            step2 = run_command_spec(
                step2_spec,
                "",
                timeout_ms=remaining_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            combined_stderr = "\n".join(s for s in (step1.stderr, step2.stderr) if s.strip())
            return RunResult(
                exit_code=step2.exit_code,
                stdout=step2.stdout,
                stderr=combined_stderr,
                raw_bytes=step2.raw_bytes,
                truncated=step2.truncated,
                timed_out=step2.timed_out,
                not_found=step2.not_found,
                cancelled=step2.cancelled,
                compile_ms=step1.compile_ms + step2.compile_ms,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_objdump_disassembly(
            raw_text,
            source_path="<stdin>",
            demangle=req.demangle,
            demangler=self._demangler,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=self._resolve_objdump() or "llvm-objdump",
            version="",
            target=spec.target,
            args=spec.argv[1:],
        )
