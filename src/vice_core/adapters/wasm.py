"""Two-step WebAssembly adapter (``clang --target=wasm32 -c`` -> ``llvm-objdump`` / ``wasm2wat``)."""

from __future__ import annotations

import shutil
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
    infer_c_cpp_language,
)
from vice_core.demangle import Demangler
from vice_core.flag_policy import GNU_CC_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.wasm import parse_wasm_disassembly
from vice_core.process_utils import find_llvm_tool
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _find_llvm_objdump() -> str | None:
    return find_llvm_tool(("llvm-objdump",))


class WasmAdapter:
    """Compiles C/C++ to a WebAssembly object and disassembles WASM instructions with source lines."""

    def __init__(
        self,
        *,
        adapter_id: str = "wasm",
        compiler_override: str | None = None,
        objdump_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._compiler_override = compiler_override
        self._objdump_override = objdump_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "WebAssembly (clang wasm32 + llvm-objdump)"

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

    def _resolve_disassembler(self) -> str | None:
        if self._objdump_override:
            return self._objdump_override
        return _find_llvm_objdump() or shutil.which("wasm2wat")

    def detect(self) -> CompilerDescriptor:
        comp = self._resolve_compiler("c++")
        dis = self._resolve_disassembler()
        available = comp is not None and dis is not None
        version = ""
        if comp is not None:
            version, _ = _probe_compiler(comp)
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=dis or "llvm-objdump",
            languages=self.languages,
            available=available,
            version=version,
            target="wasm32",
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
        lang = infer_c_cpp_language(filetype=req.filetype, source_path=req.source_path)
        comp = self._resolve_compiler(lang) or ("clang++" if lang == "c++" else "clang")
        combined = [*project_args, *req.extra_args]
        has_target = any(a == "-target" or a.startswith("--target=") for a in combined)
        has_opt = any(a.startswith("-O") for a in combined)

        argv: list[str] = [comp, "-c", "-nostdlib", "-x", lang]
        if not has_target:
            argv.append("--target=wasm32")
        if not has_opt:
            argv.append("-O2")
        if not _has_debug_flag(combined):
            argv.append("-g")
        if req.source_path:
            parent = str(Path(req.source_path).resolve().parent)
            argv.extend(["-iquote", parent])
        argv.extend(combined)
        argv.extend(["-", "-o", "{output}"])

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="file",
            cwd=cwd_override or req.cwd,
            stdin_filename=req.source_path or "<stdin>",
            temp_suffix=".cpp" if lang == "c++" else ".c",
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
        dis = self._resolve_disassembler()
        if dis is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="Neither llvm-objdump nor wasm2wat found on PATH",
                compile_ms=0,
                raw_bytes=0,
                not_found=True,
            )

        with tempfile.TemporaryDirectory(prefix="vice_wasm_", ignore_cleanup_errors=True) as tmp:
            obj_path = Path(tmp) / "module.wasm.o"
            eligible = (
                frozenset(spec.template_indices) if spec.template_indices is not None else None
            )
            compile_argv = tuple(
                str(obj_path) if (eligible is None or i in eligible) and tok == "{output}" else tok
                for i, tok in enumerate(spec.argv)
            )
            step1_spec = CommandSpec(
                argv=compile_argv,
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                env=dict(spec.env),
                stdin_filename=spec.stdin_filename,
                temp_suffix=spec.temp_suffix,
            )
            step1 = run_command_spec(
                step1_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if step1.not_found or step1.timed_out or step1.cancelled or step1.exit_code != 0:
                return step1

            if Path(dis).stem.lower().startswith("wasm2wat"):
                dis_argv: list[str] = [dis, str(obj_path)]
            else:
                dis_argv = [dis, "-d", "-l"]
                if req.demangle:
                    dis_argv.append("-C")
                dis_argv.append(str(obj_path))

            step2_spec = CommandSpec(
                argv=tuple(dis_argv),
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                stdin_filename=spec.stdin_filename,
                temp_suffix=".wasm",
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
            combined_stderr = "\n".join(
                s for s in (step1.stderr.strip(), step2.stderr.strip()) if s
            )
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
        return parse_wasm_disassembly(
            raw_text,
            primary_file=req.source_path,
            demangle=req.demangle,
            demangler=self._demangler,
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
            target="wasm32",
            args=tuple(spec.argv[1:]),
        )
