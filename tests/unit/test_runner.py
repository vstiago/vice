"""Unit tests for cross-platform subprocess runner."""

from __future__ import annotations

import sys
import threading

from vice_core.runner import run_command_spec
from vice_core.schema import CommandSpec


def test_runner_stdin_to_stdout() -> None:
    spec = CommandSpec(
        argv=(sys.executable, "-c", "import sys; print(sys.stdin.read().upper(), end='')"),
        input_mode="stdin",
        output_mode="stdout",
    )
    res = run_command_spec(spec, "hello vice\n")
    assert res.exit_code == 0
    assert res.stdout == "HELLO VICE\n"
    assert res.not_found is False
    assert res.timed_out is False
    assert res.truncated is False


def test_runner_file_input_and_output() -> None:
    script = (
        "import pathlib, sys; "
        "src = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'); "
        "pathlib.Path(sys.argv[2]).write_text('OUT:' + src, encoding='utf-8')"
    )
    spec = CommandSpec(
        argv=(sys.executable, "-c", script, "{input}", "{output}"),
        input_mode="file",
        output_mode="file",
        temp_suffix=".cpp",
    )
    res = run_command_spec(spec, "int x = 1;")
    assert res.exit_code == 0
    assert res.stdout == "OUT:int x = 1;"


def test_runner_not_found() -> None:
    spec = CommandSpec(argv=("__vice_nonexistent_compiler_binary_12345__",))
    res = run_command_spec(spec, "")
    assert res.not_found is True
    assert res.exit_code == 127


def test_runner_timeout() -> None:
    spec = CommandSpec(argv=(sys.executable, "-c", "import time; time.sleep(5)"))
    res = run_command_spec(spec, "", timeout_ms=150)
    assert res.timed_out is True


def test_runner_cancel_event() -> None:
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)
    timer.start()
    try:
        spec = CommandSpec(argv=(sys.executable, "-c", "import time; time.sleep(5)"))
        res = run_command_spec(spec, "", timeout_ms=5_000, cancel_event=cancel)
    finally:
        timer.cancel()
    assert res.cancelled is True


def test_runner_max_output_bytes_truncates() -> None:
    spec = CommandSpec(argv=(sys.executable, "-c", "print('A' * 50000)"))
    res = run_command_spec(spec, "", max_output_bytes=1024)
    assert res.truncated is True
    assert res.raw_bytes <= 1024
