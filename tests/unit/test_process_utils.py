"""Unit tests for process_utils probe cache, TTL negative caching, and runner lazy temp dir."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from vice_core import process_utils
from vice_core.runner import run_command_spec
from vice_core.schema import CommandSpec


def _fake_completed(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=["fake"], returncode=returncode, stdout=stdout.encode("utf-8"), stderr=b""
    )


def test_probe_compiler_cached_positive_and_dumpmachine(monkeypatch: pytest.MonkeyPatch) -> None:
    process_utils.clear_probe_cache()
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv)
        if "--version" in argv:
            return _fake_completed("gcc (Ubuntu) 13.2.0\nCopyright...\n")
        if "-dumpmachine" in argv:
            return _fake_completed("x86_64-linux-gnu\n")
        return _fake_completed("", returncode=1)

    monkeypatch.setattr(process_utils.subprocess, "run", fake_run)
    v1, t1 = process_utils.probe_compiler_cached("/fake/gcc")
    v2, t2 = process_utils.probe_compiler_cached("/fake/gcc")
    assert (v1, t1) == ("gcc (Ubuntu) 13.2.0", "x86_64-linux-gnu")
    assert (v2, t2) == (v1, t1)
    assert len(calls) == 2  # --version + -dumpmachine once, then cached


def test_probe_compiler_cached_negative_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    process_utils.clear_probe_cache()
    now = [100.0]
    calls = 0

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _fake_completed("", returncode=1)
        return _fake_completed("clang version 18.1.0\nTarget: x86_64-pc-linux-gnu\n")

    monkeypatch.setattr(process_utils.subprocess, "run", fake_run)
    monkeypatch.setattr(process_utils.time, "monotonic", lambda: now[0])

    # First call fails and is negative-cached for 5s.
    assert process_utils.probe_compiler_cached("/fake/clang", failure_ttl_s=5.0) == ("", "")
    assert calls == 1

    # Within TTL: still returns cached failure without re-spawning.
    now[0] = 103.0
    assert process_utils.probe_compiler_cached("/fake/clang", failure_ttl_s=5.0) == ("", "")
    assert calls == 1

    # Past TTL: re-probes and caches positive result.
    now[0] = 106.0
    assert process_utils.probe_compiler_cached("/fake/clang", failure_ttl_s=5.0) == (
        "clang version 18.1.0",
        "x86_64-pc-linux-gnu",
    )
    assert calls == 2


def test_probe_rustc_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    process_utils.clear_probe_cache()
    calls = 0

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        calls += 1
        return _fake_completed("rustc 1.82.0\nbinary: rustc\nhost: x86_64-unknown-linux-gnu\n")

    monkeypatch.setattr(process_utils.subprocess, "run", fake_run)
    assert process_utils.probe_rustc_cached("/fake/rustc") == (
        "rustc 1.82.0",
        "x86_64-unknown-linux-gnu",
    )
    assert process_utils.probe_rustc_cached("/fake/rustc") == (
        "rustc 1.82.0",
        "x86_64-unknown-linux-gnu",
    )
    assert calls == 1


def test_find_llvm_tool_win32_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "clang.exe"
    tool.write_bytes(b"")
    monkeypatch.setattr(process_utils.shutil, "which", lambda _n: None)
    monkeypatch.setattr(process_utils.sys, "platform", "win32")
    monkeypatch.setenv("LLVM_HOME", str(tmp_path))
    assert process_utils.find_llvm_tool(("clang",)) == str(tool)


def test_runner_skips_tempdir_in_stdin_stdout_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    created = 0
    real_td = tempfile.TemporaryDirectory

    def spy_td(*args: object, **kwargs: object) -> tempfile.TemporaryDirectory[str]:
        nonlocal created
        created += 1
        return real_td(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy_td)
    spec = CommandSpec(argv=(sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"))
    res = run_command_spec(spec, "hello", timeout_ms=5_000)
    assert res.exit_code == 0
    assert res.stdout.strip() == "HELLO"
    assert res.total_bytes == res.raw_bytes
    assert created == 0


def test_runner_tracks_total_bytes_on_truncation() -> None:
    spec = CommandSpec(argv=(sys.executable, "-c", "print('A' * 50000)"))
    res = run_command_spec(spec, "", max_output_bytes=1024)
    assert res.truncated is True
    assert res.raw_bytes <= 1024
    assert res.total_bytes > 1024
