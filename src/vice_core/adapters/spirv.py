"""Built-in SPIR-V adapter (``glslangValidator`` / ``dxc -spirv`` / ``clspv`` -> ``spirv-dis``) (#306).

Compiles GLSL, HLSL, or OpenCL sources to a temporary ``.spv`` module and
disassembles it with ``spirv-dis``. Never executes shader code.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import SPIRV_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.spirv import parse_spirv_disassembly
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_EXT_TO_GLSL_STAGE: dict[str, str] = {
    ".comp": "comp",
    ".vert": "vert",
    ".frag": "frag",
    ".geom": "geom",
    ".tesc": "tesc",
    ".tese": "tese",
}


def _discover_spirv_frontend(source_path: str | None = None) -> tuple[str, str] | None:
    ext = Path(source_path).suffix.lower() if source_path else ""
    candidates: tuple[str, ...]
    if ext == ".hlsl":
        candidates = ("dxc", "glslangValidator")
    elif ext == ".cl":
        candidates = ("clspv", "glslangValidator")
    else:
        candidates = ("glslangValidator", "dxc", "clspv")
    for name in candidates:
        found = shutil.which(name)
        if found:
            return (name, found)
    return None


def _has_stage_flag(args: Sequence[str]) -> bool:
    return any(a == "-S" or a.startswith("-S") for a in args)


def _has_target_profile(args: Sequence[str]) -> bool:
    return any(a == "-T" or a.startswith("-T") for a in args)


class SpirvAdapter:
    """Compiles GLSL/HLSL/OpenCL to SPIR-V and disassembles via ``spirv-dis``."""

    def __init__(
        self,
        *,
        adapter_id: str = "spirv",
        frontend_override: str | None = None,
        disassembler_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._frontend_override = frontend_override
        self._dis_override = disassembler_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "SPIR-V (glslangValidator / dxc / clspv + spirv-dis)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("glsl", "hlsl", "opencl")

    def flag_policy(self) -> FlagPolicy:
        return SPIRV_POLICY

    def _resolve_tools(self, source_path: str | None = None) -> tuple[str, str, str] | None:
        if self._frontend_override:
            fe_exe = self._frontend_override
            fe_kind = Path(fe_exe).stem.lower()
        else:
            found = _discover_spirv_frontend(source_path)
            if found is None:
                return None
            fe_kind, fe_exe = found
        dis_exe = self._dis_override or shutil.which("spirv-dis")
        if dis_exe is None:
            return None
        return (fe_kind.lower(), fe_exe, dis_exe)

    def detect(self) -> CompilerDescriptor:
        tools = self._resolve_tools()
        exe = tools[1] if tools else "glslangValidator"
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=exe,
            languages=self.languages,
            available=tools is not None,
            target="spirv",
            source="builtin",
        )

    def _frontend_argv(
        self,
        fe_kind: str,
        fe_exe: str,
        extra: Sequence[str],
        src_path: str,
        spv_path: str,
    ) -> tuple[str, ...]:
        ext = Path(src_path).suffix.lower()
        if fe_kind.startswith("dxc"):
            argv = [fe_exe, "-spirv", "-Zi"]
            if not _has_target_profile(extra):
                argv.extend(["-T", "cs_6_0"])
            argv.extend([*extra, "-Fo", spv_path, src_path])
            return tuple(argv)
        if fe_kind.startswith("clspv"):
            return (fe_exe, "-g", *extra, "-o", spv_path, src_path)
        argv = [fe_exe, "-V", "-g"]
        if not _has_stage_flag(extra):
            stage = _EXT_TO_GLSL_STAGE.get(ext, "comp")
            argv.extend(["-S", stage])
        argv.extend([*extra, "-o", spv_path, src_path])
        return tuple(argv)

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        tools = self._resolve_tools(req.source_path)
        if tools is not None:
            fe_kind, fe_exe, _ = tools
        else:
            fe_kind, fe_exe = "glslangvalidator", self._frontend_override or "glslangValidator"
        combined = (*project_args, *req.extra_args)
        src = req.source_path or "shader.comp"
        argv = self._frontend_argv(fe_kind, fe_exe, combined, src, CommandSpec.output_placeholder)
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="file",
            temp_suffix=Path(src).suffix or ".comp",
            cwd=cwd_override or req.cwd,
            target="spirv",
            template_indices=(len(argv) - 2,),
        )

    def _extract_extra_from_spec(
        self,
        spec: CommandSpec,
        fe_kind: str,
        fallback: Sequence[str],
    ) -> tuple[str, ...]:
        argv = list(spec.argv)
        out_flag = "-Fo" if fe_kind.startswith("dxc") else "-o"
        try:
            out_idx = argv.index(out_flag)
        except ValueError:
            return tuple(fallback)
        start = 2 if fe_kind.startswith("clspv") else 3
        return tuple(argv[start:out_idx]) if start <= out_idx else tuple(fallback)

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        project_args: Sequence[str] | None = None,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        tools = self._resolve_tools(req.source_path)
        if tools is None:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr="spirv adapter requires spirv-dis and one of glslangValidator/dxc/clspv",
                raw_bytes=0,
                not_found=True,
            )
        fe_kind, fe_exe, dis_exe = tools
        extra = (
            (*project_args, *req.extra_args)
            if project_args is not None
            else self._extract_extra_from_spec(spec, fe_kind, req.extra_args)
        )
        ext = Path(req.source_path).suffix if req.source_path else ".comp"
        if ext.lower() not in (
            ".comp",
            ".vert",
            ".frag",
            ".geom",
            ".tesc",
            ".tese",
            ".glsl",
            ".hlsl",
            ".cl",
        ):
            ext = ".comp"
        with tempfile.TemporaryDirectory(
            prefix="vice-spirv-", ignore_cleanup_errors=True
        ) as tmpdir:
            src_file = Path(tmpdir) / f"shader{ext}"
            spv_file = Path(tmpdir) / "module.spv"
            src_file.write_text(req.source_text, encoding="utf-8")
            fe_spec = CommandSpec(
                argv=self._frontend_argv(fe_kind, fe_exe, extra, str(src_file), str(spv_file)),
                input_mode="file",
                output_mode="stdout",
                cwd=spec.cwd or tmpdir,
                target="spirv",
            )
            fe_res = run_command_spec(
                fe_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if (
                fe_res.not_found
                or fe_res.timed_out
                or fe_res.cancelled
                or fe_res.exit_code != 0
                or not spv_file.exists()
            ):
                return fe_res
            dis_spec = CommandSpec(
                argv=(dis_exe, str(spv_file)),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                target="spirv",
            )
            remaining_ms = max(1000, req.timeout_ms - fe_res.compile_ms)
            dis_res = run_command_spec(
                dis_spec,
                req.source_text,
                timeout_ms=remaining_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            combined_stderr = "\n".join(
                s for s in (fe_res.stderr.strip(), dis_res.stderr.strip()) if s
            )
            return replace(
                dis_res,
                stderr=combined_stderr,
                compile_ms=fe_res.compile_ms + dis_res.compile_ms,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_spirv_disassembly(
            raw_text,
            primary_file=req.source_path or "shader.comp",
            filter_directives=req.filter_directives,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else "glslangValidator",
            version=desc.version,
            target="spirv",
            args=spec.argv[1:],
        )
