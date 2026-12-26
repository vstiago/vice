"""Built-in AMDGPU GCN/RDNA ISA adapter (HIP via ``clang`` / ``hipcc``) (#305).

Compiles HIP device code with ``--cuda-device-only -S -g`` to emit AMD GCN/RDNA
assembly without invoking the linker or executing GPU kernels.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import AMDGPU_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.amdgpu import parse_amdgpu_assembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.process_utils import find_llvm_tool, probe_compiler_cached
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_DEFAULT_OFFLOAD_ARCH = "gfx1100"


def _discover_hip_compiler() -> str | None:
    hipcc = shutil.which("hipcc")
    if hipcc:
        return hipcc
    return find_llvm_tool(("clang++", "clang"))


def _is_hipcc(exe: str) -> bool:
    return Path(exe).stem.lower().startswith("hipcc")


def _has_opt_flag(args: Sequence[str]) -> bool:
    return any(a.startswith("-O") for a in args)


def _has_offload_arch(args: Sequence[str]) -> bool:
    return any(
        a in ("--offload-arch", "-offload-arch", "-mcpu")
        or a.startswith(("--offload-arch=", "-offload-arch=", "-mcpu="))
        for a in args
    )


class AmdgpuAdapter:
    """HIP -> AMDGPU GCN/RDNA assembly adapter (``clang -x hip`` / ``hipcc``)."""

    def __init__(
        self,
        *,
        adapter_id: str = "amdgpu",
        executable_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._exe_override = executable_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "AMDGPU GCN/RDNA (HIP via clang/hipcc)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("hip",)

    def flag_policy(self) -> FlagPolicy:
        return AMDGPU_POLICY

    def _resolve_driver(self) -> str | None:
        return self._exe_override or _discover_hip_compiler()

    def detect(self) -> CompilerDescriptor:
        resolved = self._resolve_driver()
        exe = resolved or "hipcc"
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
            target="amdgcn-amd-amdhsa",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._resolve_driver() or "hipcc"
        combined = (*project_args, *req.extra_args)
        argv: list[str] = [exe]
        if not _is_hipcc(exe):
            argv.extend(["-x", "hip"])
        if not _has_offload_arch(combined):
            argv.append(f"--offload-arch={_DEFAULT_OFFLOAD_ARCH}")
        argv.extend(["--cuda-device-only", "-S", "-g"])
        if not _has_opt_flag(combined):
            argv.append("-O2")
        argv.extend(combined)
        argv.extend(["-o", CommandSpec.output_placeholder, CommandSpec.input_placeholder])
        return CommandSpec(
            argv=tuple(argv),
            input_mode="file",
            output_mode="file",
            temp_suffix=".hip",
            cwd=cwd_override or req.cwd,
            target="amdgcn-amd-amdhsa",
            template_indices=(len(argv) - 2, len(argv) - 1),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_amdgpu_assembly(
            raw_text,
            primary_file=req.source_path or "input.hip",
            filter_directives=req.filter_directives,
            demangle=req.demangle,
            demangler=self._demangler,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else "hipcc",
            version=desc.version,
            target="amdgcn-amd-amdhsa",
            args=spec.argv[1:],
        )
