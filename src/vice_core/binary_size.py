"""Workspace-confined binary size attribution, diffing & formatters (#288)."""

from __future__ import annotations

import math
import os
import stat
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vice_core.parsers.binary_size import (
    SectionSize,
    SymbolSize,
    parse_llvm_size_sysv,
    parse_nm_size_output,
    parse_readobj_sections,
)
from vice_core.process_utils import find_llvm_tool
from vice_core.proctree import ProcessTree, popen_creation_flags, popen_new_session

_MAX_TOOL_STDOUT_BYTES = 16 * 1024 * 1024
_MAX_TOOL_STDERR_BYTES = 64 * 1024


class BinarySizeError(ValueError):
    """Raised when a binary size path violates confinement or input validation."""


@dataclass(frozen=True)
class GroupSize:
    """Aggregated byte size for a namespace or template-instantiation group."""

    name: str
    size: int
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "size": self.size, "count": self.count}


@dataclass(frozen=True)
class SizeReport:
    """Structured binary size attribution report."""

    ok: bool
    path: str
    total_section_bytes: int = 0
    total_symbol_bytes: int = 0
    sections: tuple[SectionSize, ...] = ()
    symbols: tuple[SymbolSize, ...] = ()
    by_namespace: tuple[GroupSize, ...] = ()
    by_template: tuple[GroupSize, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "total_section_bytes": self.total_section_bytes,
            "total_symbol_bytes": self.total_symbol_bytes,
            "sections": [s.to_dict() for s in self.sections],
            "symbols": [s.to_dict() for s in self.symbols],
            "by_namespace": [g.to_dict() for g in self.by_namespace],
            "by_template": [g.to_dict() for g in self.by_template],
            "error": self.error,
        }


@dataclass(frozen=True)
class SizeDelta:
    name: str
    base_bytes: int
    cand_bytes: int
    delta_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_bytes": self.base_bytes,
            "cand_bytes": self.cand_bytes,
            "delta_bytes": self.delta_bytes,
        }


@dataclass(frozen=True)
class SizeDiffReport:
    """Comparison between two binary size reports for CI regression gating."""

    ok: bool
    base_path: str
    cand_path: str
    base_total_bytes: int
    cand_total_bytes: int
    delta_bytes: int
    growth_pct: float
    regressed: bool
    section_deltas: tuple[SizeDelta, ...] = ()
    symbol_deltas: tuple[SizeDelta, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "base_path": self.base_path,
            "cand_path": self.cand_path,
            "base_total_bytes": self.base_total_bytes,
            "cand_total_bytes": self.cand_total_bytes,
            "delta_bytes": self.delta_bytes,
            "growth_pct": round(self.growth_pct, 2),
            "regressed": self.regressed,
            "section_deltas": [d.to_dict() for d in self.section_deltas],
            "symbol_deltas": [d.to_dict() for d in self.symbol_deltas],
            "error": self.error,
        }


def _confine_binary_path(raw_path: str | Path, workspace_root: str | Path | None) -> Path:
    if "\x00" in str(raw_path):
        raise BinarySizeError("Invalid NUL byte in binary path")
    candidate = Path(raw_path)
    root = Path(workspace_root).resolve() if workspace_root is not None else None
    if not candidate.is_absolute() and root is not None:
        candidate = root / candidate
    try:
        st = os.lstat(candidate)
    except OSError as exc:
        raise BinarySizeError(f"Binary not accessible: {raw_path}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise BinarySizeError(f"Symlinked binary path disallowed: {raw_path}")
    if not stat.S_ISREG(st.st_mode):
        raise BinarySizeError(f"Binary path is not a regular file: {raw_path}")
    resolved = candidate.resolve()
    if root is not None:
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise BinarySizeError(f"Binary path escapes workspace root: {raw_path}") from exc
    return resolved


def _read_stream_capped(
    stream: Any,
    limit: int,
    buf: list[bytes],
    overflow: threading.Event,
    on_overflow: Any,
) -> None:
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        remaining = limit - total
        if remaining > 0:
            buf.append(chunk[:remaining])
        total += len(chunk)
        if total > limit and on_overflow is not None:
            overflow.set()
            on_overflow()
            break


def _run_size_tool(argv: list[str], timeout_ms: int) -> str:
    try:
        proc = subprocess.Popen(  # noqa: S603
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            creationflags=popen_creation_flags(),
            start_new_session=popen_new_session(),
        )
    except OSError:
        return ""
    tree = ProcessTree(proc)
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    overflow = threading.Event()

    def _kill() -> None:
        tree.kill(grace_s=0.1)

    t_out = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stdout, _MAX_TOOL_STDOUT_BYTES, out_chunks, overflow, _kill),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stderr, _MAX_TOOL_STDERR_BYTES, err_chunks, threading.Event(), None),
        daemon=True,
    )
    t_out.start()
    t_err.start()
    timeout_s = max(1.0, timeout_ms / 1000.0)
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        tree.kill(grace_s=0.2)
        rc = -1
    finally:
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        tree.close()
        for st_obj in (proc.stdout, proc.stderr):
            if st_obj is not None:
                st_obj.close()
    if timed_out or overflow.is_set() or rc != 0:
        return ""
    return b"".join(out_chunks).decode("utf-8", errors="replace")


def _group_symbols(symbols: tuple[SymbolSize, ...], key: str) -> tuple[GroupSize, ...]:
    totals: dict[str, list[int]] = {}
    for sym in symbols:
        gname = sym.namespace if key == "namespace" else sym.template_group
        entry = totals.get(gname)
        if entry is None:
            totals[gname] = [sym.size, 1]
        else:
            entry[0] += sym.size
            entry[1] += 1
    groups = [GroupSize(name=k, size=v[0], count=v[1]) for k, v in totals.items()]
    groups.sort(key=lambda g: (-g.size, g.name))
    return tuple(groups)


def analyze_binary_size(
    raw_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
    demangle: bool = True,
    alloc_only: bool = False,
    max_symbols: int = 5000,
    timeout_ms: int = 15_000,
    nm_override: str | None = None,
    size_override: str | None = None,
    readobj_override: str | None = None,
) -> SizeReport:
    """Collect section & symbol size attribution for a binary (symlink/escape safe)."""
    target = _confine_binary_path(raw_path, workspace_root)
    sections: tuple[SectionSize, ...] = ()
    symbols: tuple[SymbolSize, ...] = ()

    size_exe = size_override or find_llvm_tool(("llvm-size", "size"))
    if size_exe is not None:
        out = _run_size_tool([size_exe, "-A", str(target)], timeout_ms)
        if out:
            sections = parse_llvm_size_sysv(out, alloc_only=alloc_only)

    if not sections:
        ro_exe = readobj_override or find_llvm_tool(("llvm-readobj",))
        if ro_exe is not None:
            out = _run_size_tool([ro_exe, "--sections", str(target)], timeout_ms)
            if out:
                sections = parse_readobj_sections(out, alloc_only=alloc_only)

    nm_exe = nm_override or find_llvm_tool(("llvm-nm", "nm"))
    if nm_exe is not None:
        out = _run_size_tool(
            [nm_exe, "--defined-only", "-S", "--size-sort", str(target)], timeout_ms
        )
        if not out:
            out = _run_size_tool([nm_exe, "--defined-only", "-S", str(target)], timeout_ms)
        if out:
            symbols = parse_nm_size_output(out, demangle=demangle, max_symbols=max_symbols)

    if not sections and not symbols:
        return SizeReport(
            ok=False,
            path=str(target),
            error="No section or symbol sizes extracted (check llvm-size/llvm-nm/llvm-readobj).",
        )

    return SizeReport(
        ok=True,
        path=str(target),
        total_section_bytes=sum(s.size for s in sections),
        total_symbol_bytes=sum(s.size for s in symbols),
        sections=sections,
        symbols=symbols,
        by_namespace=_group_symbols(symbols, "namespace"),
        by_template=_group_symbols(symbols, "template_group"),
    )


def _sum_by_name(items: Any, name_attr: str) -> dict[str, int]:
    totals: dict[str, int] = {}
    for item in items:
        key = getattr(item, name_attr)
        totals[key] = totals.get(key, 0) + item.size
    return totals


def _compute_deltas(
    base_map: dict[str, int], cand_map: dict[str, int], *, limit: int = 50
) -> tuple[SizeDelta, ...]:
    deltas: list[SizeDelta] = []
    for name in set(base_map) | set(cand_map):
        b = base_map.get(name, 0)
        c = cand_map.get(name, 0)
        if b != c:
            deltas.append(SizeDelta(name=name, base_bytes=b, cand_bytes=c, delta_bytes=c - b))
    deltas.sort(key=lambda d: (-abs(d.delta_bytes), d.name))
    return tuple(deltas[:limit])


def diff_binary_sizes(
    base: SizeReport,
    candidate: SizeReport,
    *,
    fail_on_growth_pct: float | None = None,
) -> SizeDiffReport:
    """Compare two :class:`SizeReport` objects and flag regressions above threshold."""
    if fail_on_growth_pct is not None and not math.isfinite(fail_on_growth_pct):
        raise BinarySizeError("fail_on_growth_pct must be a finite number")

    if not base.ok or not candidate.ok:
        return SizeDiffReport(
            ok=False,
            base_path=base.path,
            cand_path=candidate.path,
            base_total_bytes=0,
            cand_total_bytes=0,
            delta_bytes=0,
            growth_pct=0.0,
            regressed=False,
            error=base.error or candidate.error or "Invalid size report",
        )

    if base.sections and candidate.sections:
        base_total = base.total_section_bytes
        cand_total = candidate.total_section_bytes
    else:
        base_total = base.total_symbol_bytes
        cand_total = candidate.total_symbol_bytes
    delta = cand_total - base_total
    growth_pct = (
        (delta / base_total) * 100.0 if base_total > 0 else (100.0 if cand_total > 0 else 0.0)
    )

    regressed = False
    if fail_on_growth_pct is not None and growth_pct > fail_on_growth_pct:
        regressed = True

    sec_deltas = _compute_deltas(
        _sum_by_name(base.sections, "name"),
        _sum_by_name(candidate.sections, "name"),
    )
    sym_deltas = _compute_deltas(
        _sum_by_name(base.symbols, "demangled"),
        _sum_by_name(candidate.symbols, "demangled"),
    )
    return SizeDiffReport(
        ok=True,
        base_path=base.path,
        cand_path=candidate.path,
        base_total_bytes=base_total,
        cand_total_bytes=cand_total,
        delta_bytes=delta,
        growth_pct=growth_pct,
        regressed=regressed,
        section_deltas=sec_deltas,
        symbol_deltas=sym_deltas,
    )


def format_size_text(report: SizeReport, *, top_n: int = 20) -> str:
    if not report.ok:
        return f"size error: {report.error or 'unknown error'}\n"
    lines = [
        f"Binary size: {Path(report.path).name} "
        f"(sections={report.total_section_bytes}B, symbols={report.total_symbol_bytes}B)",
        "",
        "Sections:",
    ]
    for sec in report.sections[:top_n]:
        lines.append(f"  {sec.size:>10d}B  {sec.name}")
    lines.append("")
    lines.append("Top symbols:")
    for sym in report.symbols[:top_n]:
        lines.append(f"  {sym.size:>10d}B  {sym.demangled}")
    return "\n".join(lines) + "\n"


def format_size_markdown(report: SizeReport, *, top_n: int = 20) -> str:
    if not report.ok:
        return f"**Size error:** {report.error or 'unknown error'}\n"
    lines = [
        f"### Binary Size: `{Path(report.path).name}` "
        f"(sections: {report.total_section_bytes} B, symbols: {report.total_symbol_bytes} B)",
        "",
        "| Section | Bytes |",
        "|---|---:|",
    ]
    for sec in report.sections[:top_n]:
        lines.append(f"| `{sec.name}` | {sec.size} |")
    lines.extend(["", "| Symbol | Namespace | Bytes |", "|---|---|---:|"])
    for sym in report.symbols[:top_n]:
        lines.append(f"| `{sym.demangled}` | `{sym.namespace}` | {sym.size} |")
    return "\n".join(lines) + "\n"


def format_size_diff_markdown(diff: SizeDiffReport) -> str:
    sign = "+" if diff.delta_bytes > 0 else ""
    status = "REGRESSION" if diff.regressed else "OK"
    lines = [
        f"### Binary Size Diff ({status}): {diff.base_total_bytes} B → "
        f"{diff.cand_total_bytes} B ({sign}{diff.delta_bytes} B, {sign}{diff.growth_pct:.2f}%)",
        "",
        "| Section | Base (B) | Candidate (B) | Delta (B) |",
        "|---|---:|---:|---:|",
    ]
    for d in diff.section_deltas:
        ds = "+" if d.delta_bytes > 0 else ""
        lines.append(f"| `{d.name}` | {d.base_bytes} | {d.cand_bytes} | {ds}{d.delta_bytes} |")
    return "\n".join(lines) + "\n"
