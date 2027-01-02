"""Built-in Nim & Odin adapters via C/LLVM backends (#312).

Both reuse the pure GAS parser so DWARF/``#line`` debug info maps back to
``.nim`` and ``.odin`` source lines.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import NIM_POLICY, ODIN_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _read_regular_bounded(path: Path, max_bytes: int) -> tuple[bytes, int, bool] | None:
    """Read at most ``max_bytes`` from a regular non-symlink file via one fd."""
    cap = max(0, max_bytes)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        total_bytes = st.st_size
        remaining = cap + 1
        chunks: list[bytes] = []
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    truncated = len(raw) > cap
    if truncated:
        raw = raw[:cap]
    return raw, total_bytes, truncated


class NimAdapter:
    """Compiles Nim sources via ``nim c --noLinking --lineDir:on --passC:-S --passC:-g``."""

    # Supports compile-time execution and inline build configuration.
    safe_for_untrusted: bool = False

    def __init__(
        self,
        *,
        adapter_id: str = "nim",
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
        return "Nim (nim c --passC:-S)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("nim",)

    def flag_policy(self) -> FlagPolicy:
        return NIM_POLICY

    def detect(self) -> CompilerDescriptor:
        resolved = self._exe_override or shutil.which("nim")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "nim",
            languages=self.languages,
            available=resolved is not None,
            target="nim-c-asm",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("nim") or "nim"
        combined = (*project_args, *req.extra_args)
        opt = (
            ()
            if any(a.startswith(("-d:", "--opt:", "-opt:")) for a in combined)
            else ("-d:release",)
        )
        src = req.source_path or "main.nim"
        argv = (
            exe,
            "c",
            "--skipParentCfg",
            "--skipProjCfg",
            "--skipUserCfg",
            "--noLinking",
            "--lineDir:on",
            "--passC:-S",
            "--passC:-g",
            *opt,
            *combined,
            src,
        )
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            temp_suffix=".nim",
            cwd=cwd_override or req.cwd,
            target="nim-c-asm",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        project_args: Sequence[str] | None = None,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        exe = self._exe_override or shutil.which("nim") or "nim"
        if project_args is not None:
            combined = (*project_args, *req.extra_args)
            opt = (
                ()
                if any(a.startswith(("-d:", "--opt:", "-opt:")) for a in combined)
                else ("-d:release",)
            )
            extra: tuple[str, ...] = (*opt, *combined)
        else:
            argv_list = list(spec.argv)
            try:
                g_idx = argv_list.index("--passC:-g")
                extra = tuple(argv_list[g_idx + 1 : -1])
            except ValueError:
                extra = req.extra_args
        raw_name = Path(req.source_path).name if req.source_path else "main.nim"
        stem = Path(raw_name).stem or "main"
        if not stem.replace("_", "").isalnum():
            stem = "main"
        with tempfile.TemporaryDirectory(prefix="vice-nim-", ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            cache_dir = root / "nimcache"
            cache_dir.mkdir()
            src_file = root / f"{stem}.nim"
            src_file.write_text(req.source_text, encoding="utf-8")
            run_spec = CommandSpec(
                argv=(
                    exe,
                    "c",
                    "--skipParentCfg",
                    "--skipProjCfg",
                    "--skipUserCfg",
                    "--noLinking",
                    "--lineDir:on",
                    f"--nimcache:{cache_dir}",
                    "--passC:-S",
                    "--passC:-g",
                    *extra,
                    str(src_file),
                ),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                target="nim-c-asm",
            )
            res = run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if res.exit_code == 0 and not res.cancelled and not res.timed_out:
                asm_files = sorted(
                    p
                    for p in cache_dir.iterdir()
                    if p.suffix in (".o", ".s") and not p.is_symlink() and p.is_file()
                )
                anchored = [
                    p for p in asm_files if p.name.startswith((f"@m{stem}.nim.", f"{stem}.nim."))
                ]
                chosen = anchored or [p for p in asm_files if stem in p.name]
                if chosen:
                    raw_res = _read_regular_bounded(chosen[0], req.max_output_bytes)
                    if raw_res is not None:
                        raw, total_bytes, file_truncated = raw_res
                        asm_text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
                        return replace(
                            res,
                            stdout=asm_text,
                            raw_bytes=len(raw),
                            total_bytes=total_bytes,
                            truncated=res.truncated or file_truncated,
                        )
            return res

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(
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
            executable=spec.argv[0] if spec.argv else "nim",
            target="nim-c-asm",
            args=spec.argv[1:],
        )


class OdinAdapter:
    """Compiles Odin sources via ``odin build <src> -file -build-mode:assembly -debug``."""

    def __init__(
        self,
        *,
        adapter_id: str = "odin",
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
        return "Odin (odin build -build-mode:assembly)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("odin",)

    def flag_policy(self) -> FlagPolicy:
        return ODIN_POLICY

    def detect(self) -> CompilerDescriptor:
        resolved = self._exe_override or shutil.which("odin")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "odin",
            languages=self.languages,
            available=resolved is not None,
            target="odin-llvm-asm",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("odin") or "odin"
        combined = (*project_args, *req.extra_args)
        opt = () if any(a.startswith("-o:") for a in combined) else ("-o:speed",)
        argv = (
            exe,
            "build",
            CommandSpec.input_placeholder,
            "-file",
            "-build-mode:assembly",
            "-debug",
            *opt,
            *combined,
            f"-out:{CommandSpec.output_placeholder}",
        )
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="file",
            temp_suffix=".odin",
            cwd=cwd_override or req.cwd,
            target="odin-llvm-asm",
            template_indices=(2, len(argv) - 1),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_gas_assembly(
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
            executable=spec.argv[0] if spec.argv else "odin",
            target="odin-llvm-asm",
            args=spec.argv[1:],
        )
