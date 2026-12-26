"""Zero-dependency Python bytecode adapter (stdlib ``compile()`` + ``dis``)."""

from __future__ import annotations

import platform
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import OPT_LEVEL_ONLY_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.python_dis import (
    disassemble_python_to_text,
    parse_optimize_level,
    parse_python_bytecode,
)
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

MAX_PYTHON_SOURCE_BYTES: int = 2 * 1024 * 1024


def _truncate_utf8_lines(text: str, max_bytes: int) -> tuple[str, int, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, len(encoded), False
    cut = encoded[:max_bytes]
    nl = cut.rfind(b"\n")
    if nl > 0:
        cut = cut[: nl + 1]
    return cut.decode("utf-8", errors="ignore"), len(cut), True


class PythonDisAdapter:
    """Statically compiles Python source into CPython bytecode without executing it."""

    def __init__(self, *, adapter_id: str = "python-dis") -> None:
        self._id = adapter_id

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Python Bytecode (dis)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("python",)

    def detect(self) -> CompilerDescriptor:
        ver = f"Python {platform.python_version()}"
        target = f"cpython-{sys.version_info.major}.{sys.version_info.minor}"
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=sys.executable,
            languages=self.languages,
            available=True,
            version=ver,
            target=target,
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return OPT_LEVEL_ONLY_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        combined_args = [*project_args, *req.extra_args]
        opt = parse_optimize_level(combined_args)
        argv: list[str] = [sys.executable]
        if opt == 1:
            argv.append("-O")
        elif opt == 2:
            argv.append("-OO")
        argv.extend(["-m", "dis", req.source_path or "<stdin>"])
        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            stdin_filename=req.source_path or "<stdin>",
            temp_suffix=".py",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        """Statically compile and disassemble Python source in-process (never exec)."""
        _ = on_process_start
        start = time.perf_counter()
        if cancel_event is not None and cancel_event.is_set():
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="Compilation cancelled",
                compile_ms=elapsed_ms,
                raw_bytes=0,
                cancelled=True,
            )

        opt = 0
        if "-OO" in spec.argv:
            opt = 2
        elif "-O" in spec.argv:
            opt = 1
        filename = req.source_path or "<stdin>"
        if len(req.source_text.encode("utf-8")) > MAX_PYTHON_SOURCE_BYTES:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=f"{filename}:1:1: error: Python source exceeds safety limit ({MAX_PYTHON_SOURCE_BYTES} bytes)\n",
                compile_ms=elapsed_ms,
                raw_bytes=0,
            )

        try:
            text = disassemble_python_to_text(
                req.source_text,
                filename=filename,
                optimize=opt,
                max_lines=max(1, req.max_lines) + 1,
                cancel_event=cancel_event,
            )
        except InterruptedError:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="Compilation cancelled",
                compile_ms=elapsed_ms,
                raw_bytes=0,
                cancelled=True,
            )
        except SyntaxError as exc:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            err_file = exc.filename or filename
            line = exc.lineno if exc.lineno and exc.lineno >= 1 else 1
            col = exc.offset if exc.offset and exc.offset >= 1 else 1
            msg = exc.msg or str(exc)
            stderr = f"{err_file}:{line}:{col}: error: {type(exc).__name__}: {msg}\n"
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=stderr,
                compile_ms=elapsed_ms,
                raw_bytes=0,
            )
        except (ValueError, RecursionError, MemoryError) as exc:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            stderr = f"{filename}:1:1: error: {type(exc).__name__}: {exc}\n"
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=stderr,
                compile_ms=elapsed_ms,
                raw_bytes=0,
            )

        text, raw_bytes, truncated = _truncate_utf8_lines(text, req.max_output_bytes)
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return RunResult(
            exit_code=0,
            stdout=text,
            stderr="",
            compile_ms=elapsed_ms,
            raw_bytes=raw_bytes,
            truncated=truncated,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_python_bytecode(raw_text, max_lines=req.max_lines)

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else desc.executable,
            version=desc.version,
            target=desc.target,
            args=tuple(spec.argv[1:]),
        )
