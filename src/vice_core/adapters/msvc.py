"""Built-in Microsoft Visual C++ (MSVC ``cl.exe``) compiler adapter."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import infer_c_cpp_language
from vice_core.demangle import Demangler
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import ParsedAssembly
from vice_core.parsers.masm import parse_masm_assembly
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _creation_flags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def discover_msvc_cl() -> str | None:
    """Locate ``cl.exe`` on ``PATH`` or via Visual Studio ``vswhere.exe``."""
    on_path = shutil.which("cl")
    if on_path:
        return on_path
    if sys.platform != "win32":
        return None

    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    if not vswhere.is_file():
        return None
    try:
        proc = subprocess.run(
            [
                str(vswhere),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            capture_output=True,
            timeout=5.0,
            shell=False,
            creationflags=_creation_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    install_dir = Path(proc.stdout.decode("utf-8", errors="replace").strip())
    msvc_root = install_dir / "VC" / "Tools" / "MSVC"
    if not msvc_root.is_dir():
        return None
    for ver_dir in sorted(msvc_root.iterdir(), reverse=True):
        cand = ver_dir / "bin" / "Hostx64" / "x64" / "cl.exe"
        if cand.is_file():
            return str(cand)
    return None


class MsvcAdapter:
    """Compiles C/C++ with ``cl.exe /c /FAcs /nologo`` and parses MASM listings."""

    def __init__(
        self,
        *,
        adapter_id: str = "msvc",
        executable_override: str | None = None,
        target_override: str = "x86_64-pc-windows-msvc",
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._executable_override = executable_override
        self._target = target_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "MSVC (cl.exe)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("c", "cpp")

    def detect(self) -> CompilerDescriptor:
        resolved = self._executable_override or discover_msvc_cl()
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "cl.exe",
            languages=self.languages,
            available=resolved is not None,
            version="",
            target=self._target if resolved is not None else "",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._executable_override or discover_msvc_cl() or "cl.exe"
        lang = infer_c_cpp_language(filetype=req.filetype, source_path=req.source_path)
        suffix = ".c" if lang == "c" else ".cpp"

        argv: list[str] = [exe, "/nologo", "/c", "/FAcs", "/Fa{output}"]
        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)
                argv.append(f"/I{source_dir}")

        argv.extend(project_args)
        argv.extend(req.extra_args)
        argv.append("{input}")

        return CommandSpec(
            argv=tuple(argv),
            input_mode="file",
            output_mode="file",
            cwd=cwd_override or req.cwd or source_dir,
            temp_suffix=suffix,
            target=self._target,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_masm_assembly(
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
