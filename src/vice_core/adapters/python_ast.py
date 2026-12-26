"""Zero-dependency static CPython AST adapter (stdlib ``ast.parse`` only)."""

from __future__ import annotations

import platform
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.python_dis import MAX_PYTHON_SOURCE_BYTES, _truncate_utf8_lines
from vice_core.flag_policy import OPT_LEVEL_ONLY_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.python_ast import format_python_ast_to_text, parse_python_ast_text
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


class PythonAstAdapter:
    """Statically parses Python source into an indented AST view without executing code."""

    def __init__(self, *, adapter_id: str = "python-ast") -> None:
        self._id = adapter_id

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Python AST (ast.parse)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("python",)

    def detect(self) -> CompilerDescriptor:
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=sys.executable,
            languages=self.languages,
            available=True,
            version=f"Python {platform.python_version()}",
            target=f"cpython-{sys.version_info.major}.{sys.version_info.minor}",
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
        _ = project_args
        return CommandSpec(
            argv=(sys.executable, "-m", "ast", req.source_path or "<stdin>"),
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
        _ = (spec, on_process_start)
        start = time.perf_counter()
        if cancel_event is not None and cancel_event.is_set():
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="Compilation cancelled",
                compile_ms=int((time.perf_counter() - start) * 1000),
                raw_bytes=0,
                cancelled=True,
            )

        filename = req.source_path or "<stdin>"
        if len(req.source_text.encode("utf-8")) > MAX_PYTHON_SOURCE_BYTES:
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=f"{filename}:1:1: error: Python source exceeds safety limit ({MAX_PYTHON_SOURCE_BYTES} bytes)\n",
                compile_ms=int((time.perf_counter() - start) * 1000),
                raw_bytes=0,
            )
        try:
            text = format_python_ast_to_text(
                req.source_text,
                filename=filename,
                max_nodes=max(1, req.max_lines) + 1,
                cancel_event=cancel_event,
            )
        except InterruptedError:
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="Compilation cancelled",
                compile_ms=int((time.perf_counter() - start) * 1000),
                raw_bytes=0,
                cancelled=True,
            )
        except SyntaxError as exc:
            err_file = exc.filename or filename
            line = exc.lineno if exc.lineno and exc.lineno >= 1 else 1
            col = exc.offset if exc.offset and exc.offset >= 1 else 1
            msg = exc.msg or str(exc)
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=f"{err_file}:{line}:{col}: error: {type(exc).__name__}: {msg}\n",
                compile_ms=int((time.perf_counter() - start) * 1000),
                raw_bytes=0,
            )
        except (ValueError, RecursionError, MemoryError) as exc:
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=f"{filename}:1:1: error: {type(exc).__name__}: {exc}\n",
                compile_ms=int((time.perf_counter() - start) * 1000),
                raw_bytes=0,
            )

        text, raw_bytes, truncated = _truncate_utf8_lines(text, req.max_output_bytes)
        return RunResult(
            exit_code=0,
            stdout=text,
            stderr="",
            compile_ms=int((time.perf_counter() - start) * 1000),
            raw_bytes=raw_bytes,
            truncated=truncated,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_python_ast_text(raw_text, max_lines=req.max_lines)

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
