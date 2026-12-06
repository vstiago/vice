"""Cross-platform subprocess execution for compiler invocations.

Supports piping unsaved buffers via ``stdin`` (default, preserving relative
``#include "..."`` via ``-iquote`` and ``cwd``) as well as temp-directory file
fallback (closing handles before spawning to avoid Windows file locking).
Enforces ``shell=False``, Windows ``CREATE_NO_WINDOW``, timeouts, output caps,
and cooperative cancellation.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vice_core.process_utils import creation_flags
from vice_core.schema import CommandSpec


@dataclass(frozen=True)
class RunResult:
    """Raw outcome of executing a :class:`CommandSpec`."""

    exit_code: int
    stdout: str
    stderr: str
    raw_bytes: int
    truncated: bool = False
    timed_out: bool = False
    not_found: bool = False
    cancelled: bool = False
    compile_ms: int = 0


def _creation_flags() -> int:
    return creation_flags()


def _terminate_process(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=0.5)


def _read_stream_capped(
    stream: object,
    max_bytes: int,
    chunks: list[bytes],
    state: dict[str, int | bool],
    on_overflow: Callable[[], None] | None = None,
) -> None:
    total = 0
    truncated = False
    read_fn = getattr(stream, "read", None)
    if read_fn is None:
        return
    try:
        while True:
            chunk: bytes = read_fn(65536)
            if not chunk:
                break
            if total < max_bytes:
                remaining = max_bytes - total
                if len(chunk) <= remaining:
                    chunks.append(chunk)
                    total += len(chunk)
                else:
                    chunks.append(chunk[:remaining])
                    total += remaining
                    truncated = True
                    if on_overflow is not None:
                        on_overflow()
                        break
            else:
                truncated = True
                if on_overflow is not None:
                    on_overflow()
                    break
    except (OSError, ValueError):
        pass
    finally:
        state["bytes"] = total
        state["truncated"] = truncated


def _write_stdin(stream: object, data: bytes) -> None:
    write_fn = getattr(stream, "write", None)
    close_fn = getattr(stream, "close", None)
    try:
        if write_fn is not None and data:
            write_fn(data)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        if close_fn is not None:
            with contextlib.suppress(OSError):
                close_fn()


def run_command_spec(
    spec: CommandSpec,
    source_text: str,
    *,
    timeout_ms: int = 10_000,
    max_output_bytes: int = 4 * 1024 * 1024,
    max_stderr_bytes: int | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
) -> RunResult:
    """Execute ``spec`` safely without a shell and return capped UTF-8 output."""
    start = time.monotonic()
    stderr_cap = (
        max_stderr_bytes if max_stderr_bytes is not None else min(max_output_bytes, 1024 * 1024)
    )

    with tempfile.TemporaryDirectory(prefix="vice_", ignore_cleanup_errors=True) as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        argv = list(spec.argv)
        output_file: Path | None = None

        if spec.input_mode == "file":
            suffix = (
                spec.temp_suffix if spec.temp_suffix.startswith(".") else f".{spec.temp_suffix}"
            )
            input_path = tmp_dir / f"source{suffix}"
            # Close handle immediately before spawning child process (Windows locking safety).
            input_path.write_text(source_text, encoding="utf-8", newline="\n")
            argv = [arg.replace(spec.input_placeholder, str(input_path)) for arg in argv]

        if spec.output_mode == "file":
            output_file = tmp_dir / "output.s"
            argv = [arg.replace(spec.output_placeholder, str(output_file)) for arg in argv]

        env: dict[str, str] | None = None
        if spec.env:
            env = dict(os.environ)
            env.update(spec.env)

        if cancel_event is not None and cancel_event.is_set():
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="",
                raw_bytes=0,
                cancelled=True,
                compile_ms=int((time.monotonic() - start) * 1000),
            )

        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE if spec.input_mode == "stdin" else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=spec.cwd,
                env=env,
                shell=False,
                creationflags=_creation_flags(),
            )
        except FileNotFoundError as exc:
            return RunResult(
                exit_code=127,
                stdout="",
                stderr=str(exc),
                raw_bytes=0,
                not_found=True,
                compile_ms=int((time.monotonic() - start) * 1000),
            )
        except OSError as exc:
            return RunResult(
                exit_code=1,
                stdout="",
                stderr=str(exc),
                raw_bytes=0,
                compile_ms=int((time.monotonic() - start) * 1000),
            )

        if on_process_start is not None:
            on_process_start(proc)

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        stdout_state: dict[str, int | bool] = {"bytes": 0, "truncated": False}
        stderr_state: dict[str, int | bool] = {"bytes": 0, "truncated": False}

        def _on_stdout_overflow() -> None:
            _terminate_process(proc)

        stdout_thread = threading.Thread(
            target=_read_stream_capped,
            args=(proc.stdout, max_output_bytes, stdout_chunks, stdout_state, _on_stdout_overflow),
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=_read_stream_capped,
            args=(proc.stderr, stderr_cap, stderr_chunks, stderr_state, None),
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()

        stdin_thread: threading.Thread | None = None
        if spec.input_mode == "stdin" and proc.stdin is not None:
            stdin_thread = threading.Thread(
                target=_write_stdin,
                args=(proc.stdin, source_text.encode("utf-8")),
                daemon=True,
            )
            stdin_thread.start()

        deadline = start + (timeout_ms / 1000.0)
        timed_out = False
        cancelled = False

        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                _terminate_process(proc)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _terminate_process(proc)
                break
            time.sleep(0.01)

        if stdin_thread is not None:
            stdin_thread.join(timeout=0.5)
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)

        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()

        truncated = bool(stdout_state["truncated"]) or (
            max_stderr_bytes is not None and bool(stderr_state["truncated"])
        )
        if spec.output_mode == "file" and output_file is not None and output_file.is_file():
            with output_file.open("rb") as fh:
                raw_out = fh.read(max_output_bytes + 1)
            if len(raw_out) > max_output_bytes:
                raw_out = raw_out[:max_output_bytes]
                truncated = True
        else:
            raw_out = b"".join(stdout_chunks)

        raw_err = b"".join(stderr_chunks)
        elapsed_ms = int((time.monotonic() - start) * 1000)

        return RunResult(
            exit_code=proc.returncode if proc.returncode is not None else -1,
            stdout=raw_out.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            stderr=raw_err.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            raw_bytes=len(raw_out),
            truncated=truncated,
            timed_out=timed_out,
            not_found=False,
            cancelled=cancelled,
            compile_ms=elapsed_ms,
        )
