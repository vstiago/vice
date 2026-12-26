"""Multi-version toolchain discovery and parallel compiler matrix comparison."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vice_core.adapters.c_cpp import is_x86_target
from vice_core.adapters.llvm_mca import split_mca_args
from vice_core.codegen_diff import (
    CodegenMetrics,
    McaMetrics,
    extract_codegen_metrics,
    extract_mca_metrics,
)
from vice_core.config import WorkspaceTrustStore
from vice_core.flag_policy import LLVM_MCA_POLICY, is_allowed
from vice_core.process_utils import creation_flags, find_llvm_tool, probe_compiler_cached
from vice_core.proctree import kill_registered_tree
from vice_core.registry import CompilerRegistry, compile_source, infer_source_language
from vice_core.runner import run_captured_subprocess
from vice_core.schema import CompilationResult, CompileRequest, SyntaxFlavor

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
        try:
            ver_dirs = sorted(msvc_root.iterdir())
        except OSError:
            continue
        for ver_dir in ver_dirs:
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


# ---------------------------------------------------------------------------
# Parallel matrix runner & report formatting (#269)
# ---------------------------------------------------------------------------

_MAX_MATRIX_WORKERS = 8
MAX_MATRIX_ENTRIES = 32
DEFAULT_MATRIX_COMPILER_IDS: tuple[str, ...] = ("gcc", "clang", "msvc", "rustc", "zig", "go")

_MCA_UNSUPPORTED_COMPILERS: frozenset[str] = frozenset(
    {
        "msvc",
        "go",
        "python-dis",
        "python-ast",
        "java",
        "sqlite",
        "llvm-ir",
        "llvm-mca",
        "objdump",
        "wasm",
        "mlir",
        "preprocess",
        "cuda-ptx",
        "cuda-sass",
        "spirv",
        "node-v8",
        "luajit",
        "haskell",
        "haskell-core",
        "ocaml",
    }
)
_MCA_UNSUPPORTED_TARGET_MARKERS: tuple[str, ...] = (
    "wasm",
    "nvptx",
    "spirv",
    "spir64",
    "spir32",
)
_MCA_SEPARATE_VALUE_FLAGS: frozenset[str] = frozenset(
    {"-mcpu", "--mcpu", "-mtriple", "--mtriple", "-iterations", "--iterations"}
)
_SAFE_TRIPLE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")
_MAX_MCA_STDOUT_BYTES = 4 * 1024 * 1024
_MAX_MCA_STDERR_BYTES = 1 * 1024 * 1024


def select_default_matrix_compilers(
    registry: CompilerRegistry,
    *,
    filetype: str | None = None,
    source_path: str | None = None,
) -> list[str]:
    """Select available default matrix compilers matching the inferred source language.

    Filters by ``adapter.languages`` before calling ``detect()`` so unrelated
    toolchains are not probed.
    """
    target_lang = infer_source_language(filetype=filetype, source_path=source_path)
    matched: list[str] = []
    for cid in DEFAULT_MATRIX_COMPILER_IDS:
        adapter = registry.get(cid)
        if adapter is None:
            continue
        langs = adapter.languages
        if langs and target_lang not in langs:
            continue
        if adapter.detect().available:
            matched.append(adapter.id)
    return matched or ["auto"]


def _is_mca_compatible_entry(compiler_id: str, target: str) -> bool:
    cid = compiler_id.strip().lower()
    if not cid or cid in _MCA_UNSUPPORTED_COMPILERS or cid.startswith("msvc-"):
        return False
    lowered_target = target.strip().lower()
    return not (
        lowered_target and any(m in lowered_target for m in _MCA_UNSUPPORTED_TARGET_MARKERS)
    )


def _mca_extra_is_safe(mca_extra: Sequence[str]) -> bool:
    if not mca_extra:
        return True
    if not is_allowed(mca_extra, LLVM_MCA_POLICY):
        return False
    idx = 0
    count = len(mca_extra)
    while idx < count:
        tok = mca_extra[idx]
        if tok in _MCA_SEPARATE_VALUE_FLAGS:
            if idx + 1 >= count or not mca_extra[idx + 1] or mca_extra[idx + 1].startswith("-"):
                return False
            idx += 2
            continue
        idx += 1
    return True


def _analyze_entry_mca(
    res: CompilationResult,
    *,
    comp_args: Sequence[str] = (),
    mca_extra: Sequence[str] = (),
    syntax: SyntaxFlavor,
    timeout_ms: int,
    cancel_event: threading.Event | None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None,
) -> McaMetrics | None:
    """Run ``llvm-mca`` against ``res``'s actual compiled instructions, or skip cleanly."""
    if cancel_event is not None and cancel_event.is_set():
        return None
    if not _is_mca_compatible_entry(res.compiler.id, res.compiler.target):
        return None
    if not _mca_extra_is_safe(mca_extra):
        return None
    insn_lines = [ln.text for ln in res.lines if ln.kind == "instruction" and ln.text.strip()]
    if not insn_lines:
        return None
    mca_exe = find_llvm_tool(("llvm-mca",))
    if mca_exe is None:
        return None

    target = res.compiler.target.strip()
    mca_argv: list[str] = [mca_exe]
    if (
        target
        and _SAFE_TRIPLE_RE.fullmatch(target)
        and not any(a.startswith(("-mtriple", "--mtriple")) for a in mca_extra)
    ):
        mca_argv.append(f"-mtriple={target}")
    mca_argv.extend(mca_extra)

    forced_att = any(a == "-masm=att" for a in comp_args)
    asm_text = "\n".join(insn_lines) + "\n"
    if (
        syntax == "intel"
        and not forced_att
        and is_x86_target(target)
        and ".intel_syntax" not in asm_text.lower()
    ):
        asm_text = ".intel_syntax noprefix\n" + asm_text

    mca_run = run_captured_subprocess(
        mca_argv,
        stdin_bytes=asm_text.encode("utf-8"),
        timeout_ms=max(1000, timeout_ms),
        max_output_bytes=_MAX_MCA_STDOUT_BYTES,
        max_stderr_bytes=_MAX_MCA_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if (
        mca_run.cancelled
        or mca_run.timed_out
        or mca_run.not_found
        or mca_run.stdout_truncated
        or mca_run.error
        or mca_run.exit_code != 0
    ):
        return None
    return extract_mca_metrics(mca_run.stdout_text.splitlines())


@dataclass(frozen=True)
class MatrixEntrySpec:
    """One compiler/flag entry in a matrix run."""

    compiler_id: str
    extra_args: tuple[str, ...] = ()
    label: str = ""

    @property
    def display_label(self) -> str:
        if self.label:
            return self.label
        if self.extra_args:
            return f"{self.compiler_id} {' '.join(self.extra_args)}"
        return self.compiler_id


@dataclass(frozen=True)
class MatrixEntryResult:
    """Compiled metrics and status for one matrix entry."""

    label: str
    compiler_id: str
    extra_args: tuple[str, ...]
    ok: bool
    version: str = ""
    target: str = ""
    compile_ms: int = 0
    metrics: CodegenMetrics | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "compiler_id": self.compiler_id,
            "extra_args": list(self.extra_args),
            "ok": self.ok,
            "version": self.version,
            "target": self.target,
            "compile_ms": self.compile_ms,
            "metrics": self.metrics.to_dict() if self.metrics is not None else None,
            "error": self.error,
        }


@dataclass(frozen=True)
class MatrixReport:
    """Full comparison report across multiple compilers/flag sets."""

    ok: bool
    entries: tuple[MatrixEntryResult, ...]
    best_index: int | None = None
    worst_index: int | None = None
    elapsed_ms: int = 0
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "entries": [e.to_dict() for e in self.entries],
            "best_index": self.best_index,
            "worst_index": self.worst_index,
            "elapsed_ms": self.elapsed_ms,
            "cancelled": self.cancelled,
        }


def _pick_best_worst(entries: Sequence[MatrixEntryResult]) -> tuple[int | None, int | None]:
    scored = [
        (idx, e.metrics.instruction_count)
        for idx, e in enumerate(entries)
        if e.ok and e.metrics is not None
    ]
    if len(scored) < 2:
        return None, None
    lo_idx, lo_val = min(scored, key=lambda pair: (pair[1], pair[0]))
    hi_idx, hi_val = max(scored, key=lambda pair: (pair[1], -pair[0]))
    if lo_val == hi_val:
        return None, None
    return lo_idx, hi_idx


def _run_one_entry(
    spec: MatrixEntrySpec,
    source_text: str,
    *,
    source_path: str | None,
    filetype: str | None,
    syntax: SyntaxFlavor,
    demangle: bool,
    include_mca: bool,
    timeout_ms: int,
    registry: CompilerRegistry,
    trust_store: WorkspaceTrustStore | None,
    cancel_event: threading.Event | None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None,
    compile_fn: Callable[..., CompilationResult],
) -> MatrixEntryResult:
    if cancel_event is not None and cancel_event.is_set():
        return MatrixEntryResult(
            label=spec.display_label,
            compiler_id=spec.compiler_id,
            extra_args=spec.extra_args,
            ok=False,
            error="cancelled",
        )
    comp_args = spec.extra_args
    mca_extra: tuple[str, ...] = ()
    if include_mca and _is_mca_compatible_entry(spec.compiler_id, ""):
        split_comp, split_mca = split_mca_args(spec.extra_args)
        comp_args = tuple(split_comp)
        mca_extra = tuple(split_mca)

    req = CompileRequest(
        source_text=source_text,
        source_path=source_path,
        filetype=filetype,
        compiler_id=spec.compiler_id,
        extra_args=comp_args,
        syntax=syntax,
        # Keep symbol tokens raw when feeding compiled assembly to llvm-mca.
        demangle=False if include_mca else demangle,
        timeout_ms=timeout_ms,
    )
    res = compile_fn(
        req,
        registry=registry,
        trust_store=trust_store,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if not res.ok:
        return MatrixEntryResult(
            label=spec.display_label,
            compiler_id=spec.compiler_id,
            extra_args=spec.extra_args,
            ok=False,
            version=res.compiler.version,
            target=res.compiler.target,
            compile_ms=res.stats.compile_ms,
            error=res.error_kind or "compile_error",
        )

    mca_metrics = None
    if include_mca and (cancel_event is None or not cancel_event.is_set()):
        remaining_ms = max(1000, timeout_ms - res.stats.compile_ms)
        mca_metrics = _analyze_entry_mca(
            res,
            comp_args=comp_args,
            mca_extra=mca_extra,
            syntax=syntax,
            timeout_ms=remaining_ms,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )

    metrics = extract_codegen_metrics(res, mca=mca_metrics)
    return MatrixEntryResult(
        label=spec.display_label,
        compiler_id=res.compiler.id or spec.compiler_id,
        extra_args=spec.extra_args,
        ok=True,
        version=res.compiler.version,
        target=res.compiler.target,
        compile_ms=res.stats.compile_ms,
        metrics=metrics,
    )


def run_compiler_matrix(
    source_text: str,
    entries: Sequence[MatrixEntrySpec],
    *,
    source_path: str | None = None,
    filetype: str | None = None,
    syntax: SyntaxFlavor = "intel",
    demangle: bool = True,
    include_mca: bool = False,
    timeout_ms: int = 10_000,
    max_workers: int | None = None,
    registry: CompilerRegistry | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    compile_fn: Callable[..., CompilationResult] | None = None,
) -> MatrixReport:
    """Compile ``source_text`` across ``entries`` in parallel with cancellation support."""
    if not entries:
        return MatrixReport(ok=False, entries=())
    if len(entries) > MAX_MATRIX_ENTRIES:
        raise ValueError(f"Too many matrix entries ({len(entries)} > {MAX_MATRIX_ENTRIES})")

    reg = registry or CompilerRegistry()
    runner = compile_fn or compile_source
    t0 = time.monotonic()

    def _track_proc(proc: subprocess.Popen[bytes]) -> None:
        if on_process_start is not None:
            on_process_start(proc)
            return
        if cancel_event is not None and cancel_event.is_set() and proc.poll() is None:
            kill_registered_tree(proc, grace_s=0.1)

    workers = max(1, min(max_workers or _MAX_MATRIX_WORKERS, _MAX_MATRIX_WORKERS, len(entries)))
    results: list[MatrixEntryResult | None] = [None] * len(entries)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                _run_one_entry,
                spec,
                source_text,
                source_path=source_path,
                filetype=filetype,
                syntax=syntax,
                demangle=demangle,
                include_mca=include_mca,
                timeout_ms=timeout_ms,
                registry=reg,
                trust_store=trust_store,
                cancel_event=cancel_event,
                on_process_start=_track_proc,
                compile_fn=runner,
            ): idx
            for idx, spec in enumerate(entries)
        }
        for fut in as_completed(future_map):
            idx = future_map[fut]
            results[idx] = fut.result()

    final_entries = tuple(r for r in results if r is not None)
    cancelled = bool(cancel_event is not None and cancel_event.is_set())
    best_idx, worst_idx = _pick_best_worst(final_entries)
    any_ok = any(e.ok for e in final_entries)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return MatrixReport(
        ok=any_ok and not cancelled,
        entries=final_entries,
        best_index=best_idx,
        worst_index=worst_idx,
        elapsed_ms=elapsed_ms,
        cancelled=cancelled,
    )


def format_matrix_text(report: MatrixReport) -> str:
    """Format a :class:`MatrixReport` as a compact aligned plain-text table."""
    if not report.entries:
        return "error: no compilers in matrix"
    has_mca = any(e.metrics is not None and e.metrics.mca is not None for e in report.entries)
    hdr = (
        f"{'':2s}{'Compiler':<24s} {'Insns':>6s} {'Br':>4s} {'Calls':>5s} {'SIMD':>5s} {'Mem':>5s}"
    )
    if has_mca:
        hdr += f" {'RThr':>6s}"
    hdr += f" {'ms':>5s}  Status"
    rows = [hdr, "-" * len(hdr)]
    for idx, entry in enumerate(report.entries):
        mark = "*" if idx == report.best_index else ("!" if idx == report.worst_index else " ")
        if entry.ok and entry.metrics is not None:
            m = entry.metrics
            row = (
                f"{mark} {entry.label:<24s} {m.instruction_count:6d} {m.branch_count:4d} "
                f"{m.call_count:5d} {m.simd_count:5d} {m.memory_op_count:5d}"
            )
            if has_mca:
                rthr = (
                    f"{m.mca.block_rthroughput:.2f}"
                    if m.mca is not None and m.mca.block_rthroughput is not None
                    else "-"
                )
                row += f" {rthr:>6s}"
            row += f" {entry.compile_ms:5d}  ok"
        else:
            row = f"  {entry.label:<24s} {'-':>6s} {'-':>4s} {'-':>5s} {'-':>5s} {'-':>5s}"
            if has_mca:
                row += f" {'-':>6s}"
            row += f" {entry.compile_ms:5d}  {entry.error or 'error'}"
        rows.append(row)
    return "\n".join(rows)


def format_matrix_markdown(report: MatrixReport) -> str:
    """Format a :class:`MatrixReport` as a GitHub-flavored Markdown table."""
    has_mca = any(e.metrics is not None and e.metrics.mca is not None for e in report.entries)
    cols = ["Compiler", "Insns", "Branches", "Calls", "SIMD", "Mem"]
    if has_mca:
        cols.append("RThroughput")
    cols.extend(["ms", "Status"])
    lines = [f"| {' | '.join(cols)} |", f"| {' | '.join(['---'] * len(cols))} |"]
    for idx, entry in enumerate(report.entries):
        tag = (
            " (best)"
            if idx == report.best_index
            else (" (worst)" if idx == report.worst_index else "")
        )
        if entry.ok and entry.metrics is not None:
            m = entry.metrics
            row = [
                f"`{entry.label}`{tag}",
                str(m.instruction_count),
                str(m.branch_count),
                str(m.call_count),
                str(m.simd_count),
                str(m.memory_op_count),
            ]
            if has_mca:
                row.append(
                    f"{m.mca.block_rthroughput:.2f}"
                    if m.mca is not None and m.mca.block_rthroughput is not None
                    else "-"
                )
            row.extend([str(entry.compile_ms), "ok"])
        else:
            row = [f"`{entry.label}`", "-", "-", "-", "-", "-"]
            if has_mca:
                row.append("-")
            row.extend([str(entry.compile_ms), entry.error or "error"])
        lines.append(f"| {' | '.join(row)} |")
    return "\n".join(lines)
