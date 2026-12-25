"""Profile sample mapping, hotspot ranking & safe workspace-confined ingestion (#282, #283).

Maps parsed profiler samples (``(symbol, offset)``, instruction ``address``, or
explicit ``(file, line)``) onto disassembly lines and source lines, reusing
``source_cost._bucket_heat`` for deterministic ``cool``/``warm``/``hot`` levels.
"""

from __future__ import annotations

import math
import os
import re
import stat
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vice_core.parsers.debug_lines import DebugLineTable, normalize_debug_path
from vice_core.parsers.llvm_mca import HeatLevel
from vice_core.parsers.profile import ParsedProfile, ProfileFormat, parse_profile_text
from vice_core.process_utils import find_llvm_tool
from vice_core.proctree import ProcessTree, popen_creation_flags, popen_new_session
from vice_core.schema import AsmLine
from vice_core.source_cost import _bucket_heat

_ASM_ADDR_RE = re.compile(r"^\s*([0-9a-fA-F]+):")
_DEFAULT_MAX_PROFILE_BYTES = 16 * 1024 * 1024
_DEFAULT_MAX_SUBPROCESS_BYTES = 16 * 1024 * 1024


class ProfileSecurityError(ValueError):
    """Raised when a profile path escapes workspace confinement or violates safety rules."""


@dataclass(frozen=True)
class ProfileLineCost:
    """Aggregated profile cost for a single assembly or source line."""

    target_kind: Literal["asm", "source"]
    line: int
    samples: float
    pct: float
    heat: HeatLevel
    file: str = ""

    @property
    def badge(self) -> str:
        return f"[{self.pct:.1f}%]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_kind": self.target_kind,
            "line": self.line,
            "file": self.file,
            "samples": round(self.samples, 3),
            "pct": round(self.pct, 2),
            "heat": self.heat,
            "badge": self.badge,
        }


@dataclass(frozen=True)
class ProfileHotspot:
    """Ranked hotspot entry suitable for quickfix lists and Markdown/JSON summaries."""

    symbol: str
    samples: float
    pct: float
    cumulative_pct: float
    heat: HeatLevel
    file: str = ""
    line: int | None = None
    asm_line: int | None = None
    address: int | None = None

    @property
    def badge(self) -> str:
        return f"[{self.pct:.1f}%]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "file": self.file,
            "line": self.line,
            "asm_line": self.asm_line,
            "address": f"0x{self.address:x}" if self.address is not None else None,
            "samples": round(self.samples, 3),
            "pct": round(self.pct, 2),
            "cumulative_pct": round(self.cumulative_pct, 2),
            "heat": self.heat,
            "badge": self.badge,
        }


@dataclass(frozen=True)
class ProfileReport:
    """Complete mapped profile overlay report."""

    ok: bool
    format: str = ""
    total_samples: float = 0.0
    asm_lines: tuple[ProfileLineCost, ...] = ()
    source_lines: tuple[ProfileLineCost, ...] = ()
    hotspots: tuple[ProfileHotspot, ...] = ()
    files: tuple[str, ...] = ()
    truncated: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "format": self.format,
            "total_samples": round(self.total_samples, 3),
            "asm_lines": [ln.to_dict() for ln in self.asm_lines],
            "source_lines": [ln.to_dict() for ln in self.source_lines],
            "hotspots": [h.to_dict() for h in self.hotspots],
            "files": list(self.files),
            "truncated": self.truncated,
            "error": self.error,
        }


def _index_asm_lines(
    asm_lines: Sequence[AsmLine],
) -> tuple[dict[int, AsmLine], dict[str, int], dict[tuple[str, int], AsmLine]]:
    addr_map: dict[int, AsmLine] = {}
    sym_base: dict[str, int] = {}
    sym_off_map: dict[tuple[str, int], AsmLine] = {}
    cur_sym = ""
    for ln in asm_lines:
        if ln.kind == "label":
            cand_sym = ln.text.strip().rstrip(":").strip()
            if not cand_sym.startswith("."):
                cur_sym = cand_sym
            continue
        if ln.kind != "instruction":
            continue
        m = _ASM_ADDR_RE.match(ln.text)
        if m is None:
            continue
        addr = int(m.group(1), 16)
        addr_map[addr] = ln
        if cur_sym:
            base = sym_base.setdefault(cur_sym, addr)
            sym_off_map[(cur_sym, addr - base)] = ln
    return addr_map, sym_base, sym_off_map


def map_profile_samples(
    profile: ParsedProfile,
    *,
    asm_lines: Sequence[AsmLine] = (),
    files: Sequence[str] = (),
    debug_lines: DebugLineTable | None = None,
    symbol_filter: str | None = None,
    top_n: int = 25,
) -> ProfileReport:
    """Map parsed samples onto disassembly and source lines with heat buckets."""
    filt = symbol_filter.strip() if symbol_filter else ""
    selected = [s for s in profile.samples if not filt or s.symbol == filt]
    total = sum(s.samples for s in selected if math.isfinite(s.samples) and s.samples > 0.0)
    if not math.isfinite(total) or total <= 0.0:
        return ProfileReport(
            ok=True,
            format=profile.format,
            total_samples=0.0,
            files=tuple(files),
            truncated=profile.truncated,
        )

    addr_map, _sym_base, sym_off_map = _index_asm_lines(asm_lines)
    asm_totals: dict[int, float] = {}
    src_totals: dict[tuple[str, int], float] = {}
    hotspot_accum: dict[tuple[str, str, int | None, int | None, int | None], float] = {}

    for sample in selected:
        matched_asm: AsmLine | None = None
        if sample.address is not None and sample.address in addr_map:
            matched_asm = addr_map[sample.address]
        elif sample.symbol and sample.offset is not None:
            matched_asm = sym_off_map.get((sample.symbol, sample.offset))

        if matched_asm is not None:
            asm_totals[matched_asm.asm_line] = (
                asm_totals.get(matched_asm.asm_line, 0.0) + sample.samples
            )

        src_file = normalize_debug_path(sample.file or "")
        src_line = sample.line
        if (
            (not src_file or src_line is None)
            and matched_asm is not None
            and matched_asm.source_file_id is not None
            and 0 <= matched_asm.source_file_id < len(files)
            and matched_asm.source_line is not None
        ):
            src_file = normalize_debug_path(files[matched_asm.source_file_id])
            src_line = matched_asm.source_line
        if (not src_file or src_line is None) and debug_lines and sample.address is not None:
            entry = debug_lines.lookup(sample.address)
            if entry is not None:
                src_file = normalize_debug_path(entry.file)
                src_line = entry.line

        if src_file and src_line is not None and src_line > 0:
            src_totals[(src_file, src_line)] = (
                src_totals.get((src_file, src_line), 0.0) + sample.samples
            )

        key = (
            sample.symbol or "<unknown>",
            src_file,
            src_line,
            matched_asm.asm_line if matched_asm is not None else None,
            sample.address,
        )
        hotspot_accum[key] = hotspot_accum.get(key, 0.0) + sample.samples

    # Build heat-bucketed asm line overlay.
    asm_keys = sorted(asm_totals)
    asm_scores = [asm_totals[k] for k in asm_keys]
    asm_heats = _bucket_heat(asm_scores)
    asm_overlay = tuple(
        ProfileLineCost(
            target_kind="asm",
            line=lnum,
            samples=asm_totals[lnum],
            pct=(asm_totals[lnum] / total) * 100.0,
            heat=heat,
        )
        for lnum, heat in zip(asm_keys, asm_heats, strict=True)
    )

    # Build heat-bucketed source line overlay.
    src_keys = sorted(src_totals)
    src_scores = [src_totals[k] for k in src_keys]
    src_heats = _bucket_heat(src_scores)
    src_overlay = tuple(
        ProfileLineCost(
            target_kind="source",
            line=lnum,
            file=fpath,
            samples=src_totals[(fpath, lnum)],
            pct=(src_totals[(fpath, lnum)] / total) * 100.0,
            heat=heat,
        )
        for (fpath, lnum), heat in zip(src_keys, src_heats, strict=True)
    )

    # Rank hotspots descending by samples with cumulative %.
    ranked = sorted(hotspot_accum.items(), key=lambda item: (-item[1], item[0][0], item[0][2] or 0))
    cap = max(1, min(top_n, 200))
    top_items = ranked[:cap]
    top_heats = _bucket_heat([val for _, val in top_items])
    hotspots: list[ProfileHotspot] = []
    cum = 0.0
    for ((sym, fpath, sline, aline, addr), weight), heat in zip(top_items, top_heats, strict=True):
        pct = (weight / total) * 100.0
        cum = min(100.0, cum + pct)
        hotspots.append(
            ProfileHotspot(
                symbol=sym,
                samples=weight,
                pct=pct,
                cumulative_pct=cum,
                heat=heat,
                file=fpath,
                line=sline,
                asm_line=aline,
                address=addr,
            )
        )

    out_files: list[str] = list(files)
    for fpath, _ in src_keys:
        if fpath and fpath not in out_files:
            out_files.append(fpath)

    return ProfileReport(
        ok=True,
        format=profile.format,
        total_samples=total,
        asm_lines=asm_overlay,
        source_lines=src_overlay,
        hotspots=tuple(hotspots),
        files=tuple(out_files),
        truncated=profile.truncated,
    )


def format_profile_text(report: ProfileReport) -> str:
    """Format a profile report as a compact terminal table."""
    if not report.ok:
        return f"profile error: {report.error or 'unknown error'}\n"
    if not report.hotspots:
        return "No profile samples matched.\n"
    lines = [
        f"Profile hotspots (format={report.format}, total={report.total_samples:.1f})",
        f"{'Pct':>7} {'Cum%':>7} {'Heat':<5} {'Location':<32} Symbol",
        "-" * 74,
    ]
    for h in report.hotspots:
        loc = f"{os.path.basename(h.file)}:{h.line}" if h.file and h.line else "-"
        if h.asm_line is not None and loc == "-":
            loc = f"asm:{h.asm_line}"
        lines.append(f"{h.pct:>6.1f}% {h.cumulative_pct:>6.1f}% {h.heat:<5} {loc:<32} {h.symbol}")
    return "\n".join(lines) + "\n"


def format_profile_markdown(report: ProfileReport) -> str:
    """Format a profile report as a Markdown table."""
    if not report.ok:
        return f"**Profile error:** {report.error or 'unknown error'}\n"
    lines = [
        "| Symbol | Location | Samples | Pct | Cum % | Heat |",
        "|---|---|---:|---:|---:|---|",
    ]
    for h in report.hotspots:
        loc = f"`{os.path.basename(h.file)}:{h.line}`" if h.file and h.line else "-"
        lines.append(
            f"| `{h.symbol}` | {loc} | {h.samples:.1f} | {h.pct:.1f}% "
            f"| {h.cumulative_pct:.1f}% | {h.heat} |"
        )
    return "\n".join(lines) + "\n"


def _open_confined_regular_file(
    raw_path: str | Path,
    workspace_root: str | Path,
    *,
    max_bytes: int,
) -> tuple[Path, int]:
    """Verify ``raw_path`` is a non-symlink regular file strictly inside ``workspace_root``."""
    root = Path(workspace_root).resolve()
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = root / candidate

    # Reject symlinks at the target itself before resolving.
    try:
        st = os.lstat(candidate)
    except OSError as exc:
        raise ProfileSecurityError(f"Profile file not accessible: {raw_path}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise ProfileSecurityError(f"Symlinked profile files are disallowed: {raw_path}")
    if not stat.S_ISREG(st.st_mode):
        raise ProfileSecurityError(f"Profile path is not a regular file: {raw_path}")

    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ProfileSecurityError(f"Profile path escapes workspace root: {raw_path}") from exc

    if st.st_size > max_bytes:
        raise ProfileSecurityError(
            f"Profile file exceeds {max_bytes} byte limit ({st.st_size} bytes): {raw_path}"
        )
    return resolved, st.st_size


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


def _run_perf_script_capped(
    argv: list[str], *, max_stdout_bytes: int, timeout_s: float
) -> tuple[int, bytes, bytes, bool]:
    proc = subprocess.Popen(  # noqa: S603
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=popen_creation_flags(),
        start_new_session=popen_new_session(),
    )
    tree = ProcessTree(proc)
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    overflow = threading.Event()

    def _kill() -> None:
        tree.kill(grace_s=0.1)

    t_out = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stdout, max_stdout_bytes, out_chunks, overflow, _kill),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_read_stream_capped,
        args=(proc.stderr, 65536, err_chunks, threading.Event(), None),
        daemon=True,
    )
    t_out.start()
    t_err.start()
    try:
        rc = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        tree.kill(grace_s=0.2)
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        raise
    finally:
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        tree.close()
        for st_obj in (proc.stdout, proc.stderr):
            if st_obj is not None:
                st_obj.close()
    return rc, b"".join(out_chunks), b"".join(err_chunks), overflow.is_set()


def load_profile_file(
    path: str | Path,
    *,
    workspace_root: str | Path,
    fmt: ProfileFormat = "auto",
    max_bytes: int = _DEFAULT_MAX_PROFILE_BYTES,
    max_subprocess_bytes: int = _DEFAULT_MAX_SUBPROCESS_BYTES,
    perf_override: str | None = None,
    timeout_ms: int = 15_000,
) -> ParsedProfile:
    """Safely ingest a read-only profile file confined to ``workspace_root``.

    For binary ``perf.data`` files (``.data`` suffix), invokes ONLY
    ``perf script -i <file> -F ip,sym,symoff,period`` with ``shell=False``,
    streaming output with immediate kill on cap overflow — never ``perf record``.
    """
    if max_bytes <= 0:
        raise ValueError("max_bytes must be > 0")
    resolved, _size = _open_confined_regular_file(path, workspace_root, max_bytes=max_bytes)

    if resolved.suffix.lower() == ".data" or resolved.name == "perf.data":
        perf_exe = perf_override or find_llvm_tool(("perf",))
        if perf_exe is None:
            raise ProfileSecurityError("`perf` is not installed; export with `perf script` first.")
        argv = [perf_exe, "script", "-i", str(resolved), "-F", "ip,sym,symoff,period"]
        try:
            rc, stdout_b, stderr_b, overflowed = _run_perf_script_capped(
                argv,
                max_stdout_bytes=max_subprocess_bytes,
                timeout_s=max(1.0, timeout_ms / 1000.0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProfileSecurityError(f"Failed to run `perf script`: {exc}") from exc
        if overflowed:
            raise ProfileSecurityError(
                f"`perf script` output exceeded {max_subprocess_bytes} byte limit"
            )
        if rc != 0:
            err = stderr_b.decode("utf-8", "replace").strip()
            raise ProfileSecurityError(err or f"`perf script` exited with status {rc}")
        return parse_profile_text(stdout_b.decode("utf-8", "replace"), fmt="perf_script")

    # Open text profile with O_NOFOLLOW when available (POSIX TOCTOU hardening).
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(resolved, flags)
    except OSError as exc:
        raise ProfileSecurityError(f"Refused to open profile file: {exc}") from exc
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > max_bytes:
            raise ProfileSecurityError(
                f"Profile file failed post-open safety check: {resolved.name}"
            )
        chunks: list[bytes] = []
        read_total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            read_total += len(chunk)
            if read_total > max_bytes:
                raise ProfileSecurityError(
                    f"Profile file exceeded {max_bytes} byte limit while reading"
                )
            chunks.append(chunk)
    finally:
        os.close(fd)
    return parse_profile_text(b"".join(chunks).decode("utf-8", "replace"), fmt=fmt)
