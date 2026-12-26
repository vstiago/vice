"""Built-in Microsoft Visual C++ (MSVC ``cl.exe``) compiler adapter."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import infer_c_cpp_language
from vice_core.demangle import Demangler
from vice_core.flag_policy import MSVC_POLICY, FlagPolicy
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import ParsedAssembly
from vice_core.parsers.masm import parse_masm_assembly
from vice_core.process_utils import creation_flags
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_MSVC_CACHE_LOCK = threading.Lock()
_MSVC_CACHE_PROBED = False
_MSVC_CACHE_VALUE: str | None = None


def discover_msvc_cl() -> str | None:
    """Locate ``cl.exe`` on ``PATH`` or via Visual Studio ``vswhere.exe`` (cached)."""
    global _MSVC_CACHE_PROBED, _MSVC_CACHE_VALUE
    on_path = shutil.which("cl")
    if on_path:
        return on_path
    if sys.platform != "win32":
        return None

    with _MSVC_CACHE_LOCK:
        if _MSVC_CACHE_PROBED:
            return _MSVC_CACHE_VALUE

    found: str | None = None
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    if vswhere.is_file():
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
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
                creationflags=creation_flags(),
            )
            if proc.returncode == 0:
                install_dir = Path(proc.stdout.decode("utf-8", errors="replace").strip())
                msvc_root = install_dir / "VC" / "Tools" / "MSVC"
                if msvc_root.is_dir():
                    for ver_dir in sorted(msvc_root.iterdir(), reverse=True):
                        cand = ver_dir / "bin" / "Hostx64" / "x64" / "cl.exe"
                        if cand.is_file():
                            found = str(cand)
                            break
        except (OSError, subprocess.SubprocessError):
            found = None

    with _MSVC_CACHE_LOCK:
        _MSVC_CACHE_VALUE = found
        _MSVC_CACHE_PROBED = True
    return found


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

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return MSVC_POLICY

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
            template_indices=(4, len(argv) - 1),
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        with tempfile.TemporaryDirectory(prefix="vice_msvc_", ignore_cleanup_errors=True) as tmpdir:
            obj_path = str(Path(tmpdir) / "source.obj")
            argv_list = list(spec.argv)
            insert_pos = 5 if len(argv_list) >= 5 else len(argv_list)
            argv_list.insert(insert_pos, f"/Fo{obj_path}")
            new_indices: tuple[int, ...] | None = None
            if spec.template_indices is not None:
                new_indices = tuple(
                    idx + 1 if idx >= insert_pos else idx for idx in spec.template_indices
                )
            run_spec = CommandSpec(
                argv=tuple(argv_list),
                input_mode=spec.input_mode,
                output_mode=spec.output_mode,
                cwd=spec.cwd,
                env=spec.env,
                stdin_filename=spec.stdin_filename,
                temp_suffix=spec.temp_suffix,
                input_placeholder=spec.input_placeholder,
                output_placeholder=spec.output_placeholder,
                remarks_placeholder=spec.remarks_placeholder,
                target=spec.target,
                template_indices=new_indices,
            )
            return run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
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
