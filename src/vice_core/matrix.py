"""Multi-version toolchain discovery and parallel compiler matrix comparison."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vice_core.process_utils import creation_flags, probe_compiler_cached

ToolchainFamily = Literal["gcc", "clang", "msvc"]

_VERSIONED_BIN_RE = re.compile(
    r"^(?P<name>gcc|g\+\+|clang|clang\+\+)-(?P<ver>\d+(?:\.\d+)?)(?:\.exe)?$",
    re.IGNORECASE,
)
_LLVM_DIR_RE = re.compile(r"^llvm-(?P<ver>\d+(?:\.\d+)?)$", re.IGNORECASE)
_BREW_LLVM_RE = re.compile(r"^llvm@(?P<ver>\d+(?:\.\d+)?)$", re.IGNORECASE)
_MSVC_VER_RE = re.compile(r"(?P<ver>\d+\.\d+(?:\.\d+)?)")

ProbeFn = Callable[[str], tuple[str, str]]


@dataclass(frozen=True)
class DiscoveredToolchain:
    """A locally installed compiler binary discovered during version scanning."""

    id: str
    family: ToolchainFamily
    executable: str
    version: str = ""
    target: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "family": self.family,
            "executable": self.executable,
            "version": self.version,
            "target": self.target,
        }


def _default_probe(exe: str) -> tuple[str, str]:
    return probe_compiler_cached(exe)


def _family_from_name(name: str) -> ToolchainFamily:
    return "clang" if name.lower().startswith("clang") else "gcc"


def _is_exec_file(path: Path) -> bool:
    return path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))


def _canonical_exe(path: Path) -> str:
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    return os.path.normcase(resolved) if sys.platform == "win32" else resolved


def _version_sort_key(ver: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in ver.split("."):
        if part.isdigit():
            nums.append(int(part))
    return tuple(nums)


def _discover_msvc_via_vswhere(
    vswhere_exe: Path,
    *,
    probe_fn: ProbeFn,
    seen: set[str],
) -> list[DiscoveredToolchain]:
    """Query ``vswhere.exe`` safely (``shell=False``) for installed MSVC ``cl.exe`` tools."""
    if not vswhere_exe.is_file():
        return []
    try:
        proc = subprocess.run(  # noqa: S603 - fixed vswhere.exe path, shell=False
            [str(vswhere_exe), "-all", "-products", "*", "-format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            shell=False,
            check=False,
            creationflags=creation_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        instances = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(instances, list):
        return []

    found: list[DiscoveredToolchain] = []
    for inst in instances:
        if not isinstance(inst, dict):
            continue
        inst_path = inst.get("installationPath")
        if not isinstance(inst_path, str) or not inst_path:
            continue
        msvc_root = Path(inst_path) / "VC" / "Tools" / "MSVC"
        if not msvc_root.is_dir():
            continue
        for ver_dir in sorted(msvc_root.iterdir()):
            cl = ver_dir / "bin" / "Hostx64" / "x64" / "cl.exe"
            if not cl.is_file():
                continue
            key = _canonical_exe(cl)
            if key in seen:
                continue
            seen.add(key)
            m_ver = _MSVC_VER_RE.search(ver_dir.name)
            short_ver = m_ver.group("ver") if m_ver else ver_dir.name
            version, target = probe_fn(str(cl))
            found.append(
                DiscoveredToolchain(
                    id=f"msvc-{short_ver}",
                    family="msvc",
                    executable=str(cl),
                    version=version or short_ver,
                    target=target or "x86_64-pc-windows-msvc",
                )
            )
    return found


def discover_versioned_toolchains(
    *,
    path_env: str | None = None,
    llvm_roots: Sequence[Path] | None = None,
    homebrew_prefixes: Sequence[Path] | None = None,
    vswhere_path: Path | None = None,
    probe_fn: ProbeFn | None = None,
) -> tuple[DiscoveredToolchain, ...]:
    """Discover versioned GCC, Clang, LLVM, Homebrew ``llvm@N``, and MSVC toolchains.

    Uses :func:`probe_compiler_cached` (TTL-cached) by default and never executes
    arbitrary repository-controlled binaries.
    """
    probe = probe_fn or _default_probe
    raw_path = os.environ.get("PATH", "") if path_env is None else path_env
    path_dirs = [Path(p) for p in raw_path.split(os.pathsep) if p]

    seen_exe: set[str] = set()
    seen_ids: set[str] = set()
    found: list[DiscoveredToolchain] = []

    def _add(tc_id: str, family: ToolchainFamily, exe_path: Path) -> None:
        key = _canonical_exe(exe_path)
        if key in seen_exe or tc_id in seen_ids:
            return
        seen_exe.add(key)
        seen_ids.add(tc_id)
        version, target = probe(str(exe_path))
        found.append(
            DiscoveredToolchain(
                id=tc_id,
                family=family,
                executable=str(exe_path),
                version=version,
                target=target,
            )
        )

    # 1. Versioned binaries on PATH (gcc-13, g++-14, clang-18, clang++-19).
    for d in path_dirs:
        if not d.is_dir():
            continue
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for entry in entries:
            m = _VERSIONED_BIN_RE.match(entry.name)
            if m is None or not _is_exec_file(entry):
                continue
            name = m.group("name").lower()
            ver = m.group("ver")
            # Prefer canonical C++ or C driver ID (clang-18 / gcc-14).
            base = "clang" if name.startswith("clang") else "gcc"
            if name in ("g++", "clang++") and f"{base}-{ver}" in seen_ids:
                continue
            _add(f"{base}-{ver}", _family_from_name(name), entry)

    # 2. Debian/Ubuntu /usr/lib/llvm-N/bin layouts.
    roots = list(llvm_roots) if llvm_roots is not None else [Path("/usr/lib")]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            m = _LLVM_DIR_RE.match(child.name)
            if m is None or not child.is_dir():
                continue
            ver = m.group("ver")
            for cand_name in ("clang++", "clang"):
                cand = child / "bin" / cand_name
                if _is_exec_file(cand):
                    _add(f"clang-{ver}", "clang", cand)
                    break

    # 3. macOS Homebrew /opt/homebrew/opt/llvm@N/bin & /usr/local/opt/llvm@N/bin.
    prefixes = (
        list(homebrew_prefixes)
        if homebrew_prefixes is not None
        else [Path("/opt/homebrew/opt"), Path("/usr/local/opt")]
    )
    for prefix in prefixes:
        if not prefix.is_dir():
            continue
        try:
            children = sorted(prefix.iterdir())
        except OSError:
            continue
        for child in children:
            m = _BREW_LLVM_RE.match(child.name)
            if m is None or not child.is_dir():
                continue
            ver = m.group("ver")
            for cand_name in ("clang++", "clang"):
                cand = child / "bin" / cand_name
                if _is_exec_file(cand):
                    _add(f"clang-{ver}", "clang", cand)
                    break

    # 4. Windows MSVC via vswhere.exe.
    vsw = vswhere_path
    if vsw is None and sys.platform == "win32":
        prog_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        vsw = Path(prog_x86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if vsw is not None:
        for tc in _discover_msvc_via_vswhere(vsw, probe_fn=probe, seen=seen_exe):
            if tc.id not in seen_ids:
                seen_ids.add(tc.id)
                found.append(tc)

    found.sort(key=lambda t: (t.family, _version_sort_key(t.id.split("-", 1)[-1]), t.id))
    return tuple(found)


def register_discovered_toolchains(
    registry: Any,
    toolchains: Sequence[DiscoveredToolchain],
) -> list[str]:
    """Register discovered versioned toolchains on ``registry``; return registered IDs."""
    from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter
    from vice_core.adapters.msvc import MsvcAdapter

    added: list[str] = []
    for tc in toolchains:
        if registry.get(tc.id) is not None:
            continue
        if tc.family == "clang":
            registry.register(
                ClangAdapter(
                    adapter_id=tc.id,
                    executable_override=tc.executable,
                    version_override=tc.version or None,
                    target_override=tc.target or None,
                )
            )
        elif tc.family == "gcc":
            registry.register(
                GccAdapter(
                    adapter_id=tc.id,
                    executable_override=tc.executable,
                    version_override=tc.version or None,
                    target_override=tc.target or None,
                )
            )
        else:
            registry.register(
                MsvcAdapter(
                    adapter_id=tc.id,
                    executable_override=tc.executable,
                    target_override=tc.target or "x86_64-pc-windows-msvc",
                )
            )
        added.append(tc.id)
    return added
