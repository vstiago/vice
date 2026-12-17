"""Shared subprocess, Windows toolchain discovery, and thread-safe probe cache utilities."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

_PROBE_CACHE: dict[tuple[str, int, bool], tuple[str, str]] = {}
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


def probe_compiler_cached(
    executable: str,
    *,
    allow_dumpmachine: bool = True,
    timeout: float = 10.0,
) -> tuple[str, str]:
    """Return cached ``(version_line, target_triple)`` for an executable."""
    try:
        mtime_ns = Path(executable).stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    cache_key = (executable, mtime_ns, allow_dumpmachine)
    with _PROBE_CACHE_LOCK:
        cached = _PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached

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

    result = (version, target)
    with _PROBE_CACHE_LOCK:
        if len(_PROBE_CACHE) >= 128:
            _PROBE_CACHE.clear()
        _PROBE_CACHE[cache_key] = result
    return result
