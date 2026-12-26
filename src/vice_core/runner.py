"""Cross-platform subprocess execution for compiler invocations.

Supports piping unsaved buffers via ``stdin`` (default, preserving relative
``#include "..."`` via ``-iquote`` and ``cwd``) as well as temp-directory file
fallback (closing handles before spawning to avoid Windows file locking).
Enforces ``shell=False``, Windows ``CREATE_NO_WINDOW``, timeouts, output caps,
and cooperative cancellation. On timeout, cancellation or output overflow the whole
process tree is killed (see :mod:`vice_core.proctree`).
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from vice_core.proctree import (
    ProcessTree,
    popen_creation_flags,
    popen_new_session,
    register_process_tree,
    unregister_process_tree,
)
from vice_core.schema import CommandSpec


@dataclass(frozen=True)
class RunResult:
    """Raw outcome of executing a :class:`CommandSpec`."""

    exit_code: int
    stdout: str
    stderr: str
    raw_bytes: int
    total_bytes: int = 0
    truncated: bool = False
    timed_out: bool = False
    not_found: bool = False
    cancelled: bool = False
    compile_ms: int = 0
    #: Contents of the optional optimization-record temp file (``CommandSpec.remarks_placeholder``).
    remarks_text: str = ""
    #: True when the optimization-record file exceeded ``max_output_bytes``.
    remarks_truncated: bool = False


@dataclass(frozen=True)
class CapturedRun:
    """Raw byte outcome of a supervised, capped ``shell=False`` subprocess."""

    exit_code: int
    stdout_bytes: bytes
    stderr_bytes: bytes
    total_stdout_bytes: int = 0
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    timed_out: bool = False
    not_found: bool = False
    cancelled: bool = False
    elapsed_ms: int = 0
    error: str = ""

    @property
    def truncated(self) -> bool:
        return self.stdout_truncated or self.stderr_truncated

    @property
    def stdout_text(self) -> str:
        return self.stdout_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")

    @property
    def stderr_text(self) -> str:
        return self.stderr_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")


#: Slice used to re-check ``cancel_event`` while waiting for the child.
_CANCEL_POLL_S = 0.05
#: How long reader threads may take to drain pipes after the child exits.
_READER_JOIN_S = 1.0


def _creation_flags() -> int:
    return popen_creation_flags()


class _Capture:
    """Thread-safe capped byte sink fed by one reader thread."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.lock = threading.Lock()
        self.chunks: list[bytes] = []
        self.total = 0
        self.seen_bytes = 0
        self.truncated = False

    def add(self, chunk: bytes) -> bool:
        """Store ``chunk`` (capped); return True once the cap was exceeded."""
        with self.lock:
            self.seen_bytes += len(chunk)
            remaining = self.max_bytes - self.total
            if len(chunk) <= remaining:
                self.chunks.append(chunk)
                self.total += len(chunk)
                return False
            if remaining > 0:
                self.chunks.append(chunk[:remaining])
                self.total += remaining
            self.truncated = True
            return True

    def snapshot(self) -> tuple[bytes, int, bool]:
        with self.lock:
            return b"".join(self.chunks), self.seen_bytes, self.truncated


def _read_stream_capped(
    stream: IO[bytes] | None,
    capture: _Capture,
    on_overflow: Callable[[], None] | None = None,
) -> None:
    if stream is None:
        return
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if capture.add(chunk) and on_overflow is not None:
                on_overflow()
                break
    except (OSError, ValueError):
        pass


def _write_stdin(stream: IO[bytes] | None, data: bytes) -> None:
    if stream is None:
        return
    try:
        if data:
            stream.write(data)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        with contextlib.suppress(OSError):
            stream.close()


def run_captured_subprocess(
    argv: list[str] | tuple[str, ...],
    *,
    timeout_ms: int = 10_000,
    max_output_bytes: int = 4 * 1024 * 1024,
    max_stderr_bytes: int | None = None,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin_bytes: bytes | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
) -> CapturedRun:
    """Execute ``argv`` with ``shell=False``, capped streaming pipes, and one ``ProcessTree``.

    On timeout, cancellation, or stdout overflow the entire process tree is killed.
    Pipes are never closed while reader threads are still alive.
    """
    start = time.monotonic()
    stderr_cap = (
        max_stderr_bytes if max_stderr_bytes is not None else min(max_output_bytes, 1024 * 1024)
    )
    if cancel_event is not None and cancel_event.is_set():
        return CapturedRun(
            exit_code=-1,
            stdout_bytes=b"",
            stderr_bytes=b"",
            cancelled=True,
            elapsed_ms=int((time.monotonic() - start) * 1000),
        )

    try:
        proc = subprocess.Popen(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
            list(argv),
            stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            shell=False,
            creationflags=_creation_flags(),
            start_new_session=popen_new_session(),
        )
    except FileNotFoundError as exc:
        return CapturedRun(
            exit_code=127,
            stdout_bytes=b"",
            stderr_bytes=str(exc).encode("utf-8", errors="replace"),
            not_found=True,
            elapsed_ms=int((time.monotonic() - start) * 1000),
            error=str(exc),
        )
    except OSError as exc:
        return CapturedRun(
            exit_code=1,
            stdout_bytes=b"",
            stderr_bytes=str(exc).encode("utf-8", errors="replace"),
            elapsed_ms=int((time.monotonic() - start) * 1000),
            error=str(exc),
        )

    tree = ProcessTree(proc)
    register_process_tree(tree)
    try:
        return _supervise(
            proc,
            tree,
            stdin_bytes=stdin_bytes,
            start=start,
            timeout_ms=timeout_ms,
            max_output_bytes=max_output_bytes,
            stderr_cap=stderr_cap,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )
    finally:
        unregister_process_tree(tree)
        tree.close()


def _supervise(
    proc: subprocess.Popen[bytes],
    tree: ProcessTree,
    *,
    stdin_bytes: bytes | None,
    start: float,
    timeout_ms: int,
    max_output_bytes: int,
    stderr_cap: int,
    cancel_event: threading.Event | None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None,
) -> CapturedRun:
    if on_process_start is not None:
        on_process_start(proc)

    stdout_cap = _Capture(max_output_bytes)
    stderr_capture = _Capture(stderr_cap)
    overflowed = threading.Event()

    def _on_stdout_overflow() -> None:
        overflowed.set()
        tree.kill()

    stdout_thread = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stdout, stdout_cap, _on_stdout_overflow),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stderr, stderr_capture, None),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    stdin_thread: threading.Thread | None = None
    if stdin_bytes is not None and proc.stdin is not None:
        stdin_thread = threading.Thread(
            target=_write_stdin,
            args=(proc.stdin, stdin_bytes),
            daemon=True,
        )
        stdin_thread.start()

    deadline = start + (timeout_ms / 1000.0)
    timed_out = False
    cancelled = False

    # Block in wait(); only slice the wait when a cancel_event must be honoured.
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = proc.poll() is None
            break
        slice_s = remaining if cancel_event is None else min(remaining, _CANCEL_POLL_S)
        try:
            proc.wait(timeout=slice_s)
            break
        except subprocess.TimeoutExpired:
            pass
        if cancel_event is not None and cancel_event.is_set():
            break
    if cancel_event is not None and cancel_event.is_set():
        cancelled = True
    if timed_out or cancelled:
        tree.kill()

    if stdin_thread is not None:
        stdin_thread.join(timeout=0.5)
    readers = (stdout_thread, stderr_thread)
    for thread in readers:
        thread.join(timeout=_READER_JOIN_S)
    if any(t.is_alive() for t in readers):
        # Descendants still hold the pipes open: kill the tree so readers hit EOF.
        tree.kill()
        for thread in readers:
            thread.join(timeout=_READER_JOIN_S)
    stdin_done = stdin_thread is None or not stdin_thread.is_alive()
    readers_done = not any(t.is_alive() for t in readers)

    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        # Never close a pipe under a still-running writer or reader thread.
        can_close = stdin_done if pipe is proc.stdin else readers_done
        if pipe is not None and can_close:
            with contextlib.suppress(OSError):
                pipe.close()

    raw_stdout, seen_stdout, stdout_truncated = stdout_cap.snapshot()
    raw_err, _seen_err, stderr_truncated = stderr_capture.snapshot()
    elapsed_ms = int((time.monotonic() - start) * 1000)

    return CapturedRun(
        exit_code=proc.returncode if proc.returncode is not None else -1,
        stdout_bytes=raw_stdout,
        stderr_bytes=raw_err,
        total_stdout_bytes=seen_stdout,
        stdout_truncated=stdout_truncated or overflowed.is_set(),
        stderr_truncated=stderr_truncated,
        timed_out=timed_out,
        not_found=False,
        cancelled=cancelled,
        elapsed_ms=elapsed_ms,
    )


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
    with contextlib.ExitStack() as stack:
        argv = list(spec.argv)
        output_file: Path | None = None
        remarks_file: Path | None = None
        tmp_dir: Path | None = None
        eligible = frozenset(spec.template_indices) if spec.template_indices is not None else None

        def _is_template(idx: int) -> bool:
            return eligible is None or idx in eligible

        def _sub_placeholder(placeholder: str, replacement: str) -> None:
            for i, arg in enumerate(argv):
                if _is_template(i):
                    argv[i] = arg.replace(placeholder, replacement)

        needs_input_file = spec.input_mode == "file" and any(
            _is_template(i) and spec.input_placeholder in arg for i, arg in enumerate(argv)
        )
        wants_remarks = bool(spec.remarks_placeholder) and any(
            _is_template(i) and spec.remarks_placeholder in arg for i, arg in enumerate(argv)
        )

        if needs_input_file or spec.output_mode == "file" or wants_remarks:
            tmp_dir_str = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="vice_", ignore_cleanup_errors=True)
            )
            tmp_dir = Path(tmp_dir_str)

        if needs_input_file and tmp_dir is not None:
            suffix = (
                spec.temp_suffix if spec.temp_suffix.startswith(".") else f".{spec.temp_suffix}"
            )
            input_path = tmp_dir / f"source{suffix}"
            # Close handle immediately before spawning child process (Windows locking safety).
            input_path.write_text(source_text, encoding="utf-8", newline="\n")
            _sub_placeholder(spec.input_placeholder, str(input_path))

        if spec.output_mode == "file" and tmp_dir is not None:
            output_file = tmp_dir / "output.s"
            _sub_placeholder(spec.output_placeholder, str(output_file))

        if wants_remarks and tmp_dir is not None:
            # Optimization records only ever live inside the private temp dir.
            remarks_file = tmp_dir / "remarks.opt"
            _sub_placeholder(spec.remarks_placeholder, str(remarks_file))

        env: dict[str, str] | None = None
        if spec.env:
            env = dict(os.environ)
            env.update(spec.env)

        captured = run_captured_subprocess(
            argv,
            timeout_ms=timeout_ms,
            max_output_bytes=max_output_bytes,
            max_stderr_bytes=max_stderr_bytes,
            cwd=spec.cwd,
            env=env,
            stdin_bytes=source_text.encode("utf-8") if spec.input_mode == "stdin" else None,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )

        if captured.not_found or captured.cancelled:
            return RunResult(
                exit_code=captured.exit_code,
                stdout="",
                stderr=captured.stderr_text,
                raw_bytes=0,
                not_found=captured.not_found,
                cancelled=captured.cancelled,
                compile_ms=captured.elapsed_ms,
            )

        truncated = captured.stdout_truncated or (
            max_stderr_bytes is not None and captured.stderr_truncated
        )
        if spec.output_mode == "file" and output_file is not None and output_file.is_file():
            total_out = output_file.stat().st_size
            with output_file.open("rb") as fh:
                raw_out = fh.read(max_output_bytes + 1)
            if len(raw_out) > max_output_bytes:
                raw_out = raw_out[:max_output_bytes]
                truncated = True
        else:
            raw_out = captured.stdout_bytes
            total_out = captured.total_stdout_bytes

        remarks_text, remarks_truncated = _read_capped_text(remarks_file, max_output_bytes)

        return RunResult(
            exit_code=captured.exit_code,
            stdout=raw_out.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            stderr=captured.stderr_text,
            raw_bytes=len(raw_out),
            total_bytes=total_out,
            truncated=truncated,
            timed_out=captured.timed_out,
            not_found=False,
            cancelled=captured.cancelled,
            compile_ms=captured.elapsed_ms,
            remarks_text=remarks_text,
            remarks_truncated=remarks_truncated,
        )


def _read_capped_text(path: Path | None, max_bytes: int) -> tuple[str, bool]:
    """Read at most ``max_bytes`` of ``path`` as UTF-8 (missing/unreadable -> empty)."""
    if path is None:
        return "", False
    try:
        with path.open("rb") as fh:
            raw = fh.read(max_bytes + 1)
    except OSError:
        return "", False
    truncated = len(raw) > max_bytes
    if truncated:
        raw = raw[:max_bytes]
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n"), truncated
