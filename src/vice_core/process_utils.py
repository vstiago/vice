"""Shared subprocess, Windows toolchain discovery, and thread-safe probe cache utilities."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path

#: Default TTL (seconds) for caching failed probes so broken binaries aren't re-spawned on every keystroke.
DEFAULT_PROBE_FAILURE_TTL_S = 5.0
_MAX_PROBE_CACHE = 128

# Maps (executable, mtime_ns, mode) -> ((version, target), expires_at | None).
# expires_at is None for positive results, or a monotonic deadline for negative results.
_PROBE_CACHE: OrderedDict[tuple[str, int, str], tuple[tuple[str, str], float | None]] = (
    OrderedDict()
)
_PROBE_CACHE_LOCK = threading.Lock()


def creation_flags() -> int:
    """Return ``CREATE_NO_WINDOW`` on Windows to prevent console window flashes."""
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def find_llvm_tool(names: Sequence[str]) -> str | None:
    """Locate an LLVM/compiler tool on ``PATH`` or standard Windows LLVM install paths."""
    for name in names:
        found = shutil.which(name)
        if found:
            return found

    if sys.platform == "win32":
        search_dirs: list[Path] = []
        llvm_home = os.environ.get("LLVM_HOME")
        if llvm_home:
            search_dirs.append(Path(llvm_home) / "bin")
        prog_files = os.environ.get("PROGRAMFILES")
        if prog_files:
            search_dirs.append(Path(prog_files) / "LLVM" / "bin")
        default_dir = Path(r"C:\Program Files\LLVM\bin")
        if default_dir not in search_dirs:
            search_dirs.append(default_dir)

        for directory in search_dirs:
            if not directory.is_dir():
                continue
            for name in names:
                exe_name = name if name.lower().endswith(".exe") else f"{name}.exe"
                cand = directory / exe_name
                if cand.is_file():
                    return str(cand)
    return None


def clear_probe_cache() -> None:
    """Clear the process-wide compiler probe cache (useful for tests)."""
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.clear()


def _cached_probe(
    executable: str,
    mode: str,
    probe_fn: Callable[[], tuple[str, str]],
    *,
    failure_ttl_s: float = DEFAULT_PROBE_FAILURE_TTL_S,
) -> tuple[str, str]:
    try:
        mtime_ns = Path(executable).stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    cache_key = (executable, mtime_ns, mode)
    now = time.monotonic()
    with _PROBE_CACHE_LOCK:
        entry = _PROBE_CACHE.get(cache_key)
        if entry is not None:
            value, expires_at = entry
            if expires_at is None or now < expires_at:
                _PROBE_CACHE.move_to_end(cache_key)
                return value
            del _PROBE_CACHE[cache_key]

    result = probe_fn()
    is_failure = result == ("", "")
    expires_at = (time.monotonic() + failure_ttl_s) if (is_failure and failure_ttl_s > 0) else None
    if not is_failure or failure_ttl_s > 0:
        with _PROBE_CACHE_LOCK:
            _PROBE_CACHE[cache_key] = (result, expires_at)
            _PROBE_CACHE.move_to_end(cache_key)
            while len(_PROBE_CACHE) > _MAX_PROBE_CACHE:
                _PROBE_CACHE.popitem(last=False)
    return result


def probe_compiler_cached(
    executable: str,
    *,
    allow_dumpmachine: bool = True,
    timeout: float = 10.0,
    failure_ttl_s: float = DEFAULT_PROBE_FAILURE_TTL_S,
) -> tuple[str, str]:
    """Return cached ``(version_line, target_triple)`` for a C/C++ compiler executable."""

    def _run() -> tuple[str, str]:
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                [executable, "--version"],
                capture_output=True,
                timeout=timeout,
                shell=False,
                creationflags=creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            return "", ""
        if proc.returncode != 0:
            return "", ""

        lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
        version = lines[0].strip() if lines else ""
        target = ""
        for line in lines[1:5]:
            stripped = line.strip()
            if stripped.lower().startswith("target:"):
                target = stripped.split(":", 1)[1].strip()
                break
        if not target and allow_dumpmachine:
            try:
                dm = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                    [executable, "-dumpmachine"],
                    capture_output=True,
                    timeout=timeout,
                    shell=False,
                    creationflags=creation_flags(),
                )
                if dm.returncode == 0:
                    target = dm.stdout.decode("utf-8", errors="replace").strip()
            except (OSError, subprocess.SubprocessError):
                pass
        return version, target

    mode = "cc-dm" if allow_dumpmachine else "cc"
    return _cached_probe(executable, mode, _run, failure_ttl_s=failure_ttl_s)


def probe_rustc_cached(
    executable: str,
    *,
    timeout: float = 10.0,
    failure_ttl_s: float = DEFAULT_PROBE_FAILURE_TTL_S,
) -> tuple[str, str]:
    """Return cached ``(version_line, host_triple)`` for a ``rustc`` executable."""

    def _run() -> tuple[str, str]:
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                [executable, "--version", "--verbose"],
                capture_output=True,
                timeout=timeout,
                shell=False,
                creationflags=creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            return "", ""
        if proc.returncode != 0:
            return "", ""
        lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
        version = lines[0].strip() if lines else ""
        target = ""
        for line in lines[1:]:
            stripped = line.strip()
            if stripped.lower().startswith("host:"):
                target = stripped.split(":", 1)[1].strip()
                break
        return version, target

    return _cached_probe(executable, "rustc", _run, failure_ttl_s=failure_ttl_s)


def probe_tool_version_cached(
    executable: str,
    *,
    version_flag: str = "--version",
    allow_stderr: bool = False,
    timeout: float = 5.0,
    failure_ttl_s: float = DEFAULT_PROBE_FAILURE_TTL_S,
) -> str:
    """Return cached first-line version string for an external tool executable."""

    def _run() -> tuple[str, str]:
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                [executable, version_flag],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                shell=False,
                creationflags=creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            return "", ""
        if proc.returncode != 0:
            return "", ""
        raw = proc.stdout or (proc.stderr if allow_stderr else b"")
        text = raw.decode("utf-8", errors="replace").strip()
        version = text.splitlines()[0].strip() if text else ""
        return version, ""

    mode = f"ver:{version_flag}:{'err' if allow_stderr else 'out'}"
    ver, _target = _cached_probe(executable, mode, _run, failure_ttl_s=failure_ttl_s)
    return ver
