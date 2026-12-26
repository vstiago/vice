"""LuaJIT bytecode adapter (``luajit -bl`` — compile-and-list only, never executes) (#302)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import LUAJIT_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.luajit import parse_luajit_bytecode
from vice_core.process_utils import creation_flags
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


class LuaJitAdapter:
    """Read-only LuaJIT bytecode listing adapter (``luajit -bl``)."""

    def __init__(self, *, executable_override: str | None = None) -> None:
        self._exe_override = executable_override
        self._cached_version: str | None = None

    @property
    def id(self) -> str:
        return "luajit"

    @property
    def name(self) -> str:
        return "LuaJIT Bytecode (luajit -bl)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("lua",)

    def flag_policy(self) -> FlagPolicy:
        return LUAJIT_POLICY

    def _find_exe(self) -> str | None:
        return self._exe_override or shutil.which("luajit")

    def detect(self) -> CompilerDescriptor:
        exe = self._find_exe()
        if exe is None:
            return CompilerDescriptor(
                id=self.id,
                name=self.name,
                executable="luajit",
                languages=self.languages,
                available=False,
                target="luajit-bc",
            )
        if self._cached_version is None:
            try:
                proc = subprocess.run(  # noqa: S603
                    [exe, "-v"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5.0,
                    check=False,
                    shell=False,
                    creationflags=creation_flags(),
                )
                self._cached_version = (
                    (proc.stdout or proc.stderr).strip().splitlines()[0]
                    if proc.returncode == 0 and (proc.stdout or proc.stderr).strip()
                    else ""
                )
            except (OSError, subprocess.TimeoutExpired):
                self._cached_version = ""
        return CompilerDescriptor(
            id=self.id,
            name=self.name,
            executable=exe,
            languages=self.languages,
            available=True,
            version=self._cached_version,
            target="luajit-bc",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._find_exe() or "luajit"
        src = req.source_path or "input.lua"
        argv = (exe, "-E", "-bl", *project_args, *req.extra_args, "--", src)
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            env={"LUA_INIT": "", "LUA_INIT_5_1": ""},
            target="luajit-bc",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        exe = self._find_exe() or "luajit"
        with tempfile.TemporaryDirectory(
            prefix="vice-luajit-", ignore_cleanup_errors=True
        ) as tmpdir:
            src_name = Path(req.source_path).name if req.source_path else "input.lua"
            if not src_name.endswith(".lua"):
                src_name = "input.lua"
            tmp_file = Path(tmpdir) / src_name
            tmp_file.write_text(req.source_text, encoding="utf-8")
            argv_list = list(spec.argv)
            try:
                bl_idx = argv_list.index("-bl")
                dd_idx = argv_list.index("--", bl_idx + 1)
                extra = tuple(argv_list[bl_idx + 1 : dd_idx])
            except ValueError:
                extra = req.extra_args
            run_spec = CommandSpec(
                argv=(exe, "-E", "-bl", *extra, "--", str(tmp_file)),
                input_mode="file",
                output_mode="stdout",
                cwd=spec.cwd or tmpdir,
                env={"LUA_INIT": "", "LUA_INIT_5_1": ""},
                target="luajit-bc",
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
        return parse_luajit_bytecode(
            raw_text,
            primary_file=req.source_path or "<stdin>",
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self.id,
            executable=spec.argv[0] if spec.argv else "luajit",
            version=desc.version,
            target="luajit-bc",
            args=spec.argv[1:],
        )
