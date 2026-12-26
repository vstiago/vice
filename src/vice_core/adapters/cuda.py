"""Built-in NVIDIA CUDA adapters: PTX (``cuda-ptx``) and SASS (``cuda-sass``).

- ``CudaPtxAdapter`` compiles ``.cu`` sources to PTX using ``nvcc -ptx -lineinfo``
  (with automatic fallback to ``clang --cuda-device-only -S -g`` when ``nvcc``
  is unavailable). Passes ``--ptxas-options=-v`` to ``nvcc`` so register count,
  shared-memory usage, and local-memory spills surface as diagnostics.
- ``CudaSassAdapter`` compiles ``.cu`` sources to a cubin via ``nvcc -cubin -lineinfo``
  and disassembles real GPU machine instructions via ``cuobjdump --dump-sass --dump-lineinfo``
  (or ``nvdisasm``).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import CUDA_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.ptx import parse_ptx_assembly, parse_ptxas_info
from vice_core.parsers.sass import parse_sass_disassembly
from vice_core.process_utils import find_llvm_tool, probe_compiler_cached
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _discover_nvcc() -> str | None:
    return shutil.which("nvcc")


def _discover_clang_cuda() -> str | None:
    return find_llvm_tool(("clang++", "clang"))


def _discover_sass_disassembler() -> tuple[str, str] | None:
    """Return ``(tool_kind, executable_path)`` for ``cuobjdump`` or ``nvdisasm``."""
    cuobjdump = shutil.which("cuobjdump")
    if cuobjdump:
        return ("cuobjdump", cuobjdump)
    nvdisasm = shutil.which("nvdisasm")
    if nvdisasm:
        return ("nvdisasm", nvdisasm)
    return None


def _is_nvcc_executable(exe: str) -> bool:
    return Path(exe).stem.lower().startswith("nvcc")


def _has_opt_flag(args: Sequence[str]) -> bool:
    return any(a.startswith("-O") for a in args)


def _has_arch_flag(args: Sequence[str]) -> bool:
    return any(
        a in ("-arch", "--gpu-architecture", "-gencode")
        or a.startswith(("-arch=", "--gpu-architecture=", "-gencode=", "--cuda-gpu-arch="))
        for a in args
    )


class CudaPtxAdapter:
    """Compiles CUDA ``.cu`` buffers to PTX via ``nvcc -ptx`` or ``clang --cuda-device-only``."""

    def __init__(
        self,
        *,
        adapter_id: str = "cuda-ptx",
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
        return "CUDA PTX (nvcc / clang)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("cuda",)

    def _resolve_driver(self) -> str | None:
        if self._executable_override:
            return self._executable_override
        return _discover_nvcc() or _discover_clang_cuda()

    def detect(self) -> CompilerDescriptor:
        resolved = self._resolve_driver()
        exe = resolved or "nvcc"
        version = ""
        if resolved is not None:
            version, _ = probe_compiler_cached(resolved, allow_dumpmachine=False)
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=exe,
            languages=self.languages,
            available=resolved is not None,
            version=version,
            target="nvptx64",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return CUDA_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._resolve_driver() or "nvcc"
        combined = (*project_args, *req.extra_args)

        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)

        if _is_nvcc_executable(exe):
            argv: list[str] = [exe, "-ptx", "-lineinfo", "--ptxas-options=-v"]
            if not _has_opt_flag(combined):
                argv.append("-O2")
            if source_dir:
                argv.append(f"-I{source_dir}")
            argv.extend(combined)
            argv.extend(["-o", "{output}", "{input}"])
        else:
            # Clang CUDA device-only PTX compilation
            argv = [exe, "-x", "cuda", "--cuda-device-only", "-S", "-g"]
            if not _has_opt_flag(combined):
                argv.append("-O2")
            if not _has_arch_flag(combined):
                argv.append("--cuda-gpu-arch=sm_80")
            if source_dir:
                argv.extend(["-iquote", source_dir])
            argv.extend(combined)
            argv.extend(["-o", "{output}", "{input}"])

        return CommandSpec(
            argv=tuple(argv),
            input_mode="file",
            output_mode="file",
            cwd=cwd_override or req.cwd or source_dir,
            temp_suffix=".cu",
            target="nvptx64",
            template_indices=(len(argv) - 2, len(argv) - 1),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_ptx_assembly(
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
        base = parse_stderr_diagnostics(stderr)
        ptxas = parse_ptxas_info(
            stderr,
            source_path=req.source_path,
            demangle=req.demangle,
            demangler=self._demangler,
        )
        return (*base, *ptxas)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0],
            version="",
            target=spec.target or "nvptx64",
            args=spec.argv[1:],
        )


class CudaSassAdapter:
    """Compiles CUDA ``.cu`` buffers to a cubin and disassembles real GPU SASS instructions."""

    def __init__(
        self,
        *,
        adapter_id: str = "cuda-sass",
        nvcc_override: str | None = None,
        disassembler_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._nvcc_override = nvcc_override
        self._disassembler_override = disassembler_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "CUDA SASS (nvcc + cuobjdump)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("cuda",)

    def _resolve_tools(self) -> tuple[str | None, tuple[str, str] | None]:
        nvcc = self._nvcc_override or _discover_nvcc()
        if self._disassembler_override:
            kind = (
                "nvdisasm"
                if "nvdisasm" in Path(self._disassembler_override).stem.lower()
                else "cuobjdump"
            )
            disasm: tuple[str, str] | None = (kind, self._disassembler_override)
        else:
            disasm = _discover_sass_disassembler()
        return nvcc, disasm

    def detect(self) -> CompilerDescriptor:
        nvcc, disasm = self._resolve_tools()
        available = nvcc is not None and disasm is not None
        version = ""
        if nvcc is not None:
            version, _ = probe_compiler_cached(nvcc, allow_dumpmachine=False)
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=nvcc or "nvcc",
            languages=self.languages,
            available=available,
            version=version,
            target="nvptx64-sass",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return CUDA_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        nvcc, _ = self._resolve_tools()
        exe = nvcc or "nvcc"
        combined = (*project_args, *req.extra_args)

        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)

        argv: list[str] = [exe, "-cubin", "-lineinfo", "--ptxas-options=-v"]
        if not _has_opt_flag(combined):
            argv.append("-O2")
        if source_dir:
            argv.append(f"-I{source_dir}")
        argv.extend(combined)
        argv.extend(["-o", "{output}", "{input}"])
        return CommandSpec(
            argv=tuple(argv),
            input_mode="file",
            output_mode="file",
            cwd=cwd_override or req.cwd or source_dir,
            temp_suffix=".cu",
            target="nvptx64-sass",
            template_indices=(len(argv) - 2, len(argv) - 1),
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        """Compile ``.cu`` to ``.cubin`` and disassemble to SASS via ``cuobjdump`` / ``nvdisasm``."""
        nvcc, disasm = self._resolve_tools()
        if nvcc is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="CUDA SASS requires `nvcc` on PATH.",
                raw_bytes=0,
                not_found=True,
            )
        if disasm is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="CUDA SASS requires `cuobjdump` or `nvdisasm` on PATH.",
                raw_bytes=0,
                not_found=True,
            )

        dis_kind, dis_exe = disasm
        with tempfile.TemporaryDirectory(prefix="vice_cuda_", ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            src_file = tmp_dir / "source.cu"
            cubin_file = tmp_dir / "kernel.cubin"
            src_file.write_text(req.source_text, encoding="utf-8", newline="\n")

            eligible = (
                frozenset(spec.template_indices) if spec.template_indices is not None else None
            )
            compile_argv = tuple(
                arg.replace("{input}", str(src_file)).replace("{output}", str(cubin_file))
                if (eligible is None or i in eligible)
                else arg
                for i, arg in enumerate(spec.argv)
            )
            compile_spec = CommandSpec(
                argv=compile_argv,
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                env=spec.env,
                target=spec.target,
            )
            c_res = run_command_spec(
                compile_spec,
                "",
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if c_res.not_found or c_res.timed_out or c_res.cancelled or c_res.exit_code != 0:
                return c_res
            if not cubin_file.is_file():
                return RunResult(
                    exit_code=1,
                    stdout="",
                    stderr=c_res.stderr or "nvcc did not produce a .cubin output file.",
                    raw_bytes=0,
                    compile_ms=c_res.compile_ms,
                )

            dis_argv: tuple[str, ...]
            if dis_kind == "cuobjdump":
                dis_argv = (dis_exe, "--dump-sass", "--dump-lineinfo", str(cubin_file))
            else:
                dis_argv = (dis_exe, "--print-line-info", str(cubin_file))

            dis_spec = CommandSpec(
                argv=dis_argv,
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd,
                target=spec.target,
            )
            d_res = run_command_spec(
                dis_spec,
                "",
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            combined_stderr = "\n".join(
                s for s in (c_res.stderr.strip(), d_res.stderr.strip()) if s
            )
            return RunResult(
                exit_code=d_res.exit_code,
                stdout=d_res.stdout,
                stderr=combined_stderr,
                raw_bytes=d_res.raw_bytes,
                total_bytes=d_res.total_bytes,
                truncated=d_res.truncated,
                timed_out=d_res.timed_out,
                not_found=d_res.not_found,
                cancelled=d_res.cancelled,
                compile_ms=c_res.compile_ms + d_res.compile_ms,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_sass_disassembly(
            raw_text,
            source_path=req.source_path,
            demangle=req.demangle,
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        base = parse_stderr_diagnostics(stderr)
        ptxas = parse_ptxas_info(
            stderr,
            source_path=req.source_path,
            demangle=req.demangle,
            demangler=self._demangler,
        )
        return (*base, *ptxas)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0],
            version="",
            target=spec.target or "nvptx64-sass",
            args=spec.argv[1:],
        )
