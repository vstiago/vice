"""Pure per-source-line codegen cost aggregation & heat bucketing (no I/O)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from vice_core.parsers.llvm_mca import HeatLevel, McaInstructionMetric
from vice_core.schema import AsmLine, CompilationResult

# Matches objdump-style byte dumps: "   401000:\t55 48 89 e5\tpush rbp"
_OBJDUMP_BYTES_RE = re.compile(
    r"^\s*[0-9a-fA-F]+:\s+(?P<hex>[0-9a-fA-F]{2}(?:\s+[0-9a-fA-F]{2})*)\s+\S"
)
# Matches ARM64/RISC-V 32-bit word hex encodings: "  0:  d503201f  nop"
_OBJDUMP_WORD_RE = re.compile(r"^\s*[0-9a-fA-F]+:\s+(?P<word>[0-9a-fA-F]{8})\s+\S")


@dataclass(frozen=True)
class SourceLineCost:
    """Aggregated generated-code cost for a single ``(file_id, line)`` location."""

    file_id: int
    line: int
    instruction_count: int
    byte_count: int = 0
    mca_latency: int = 0
    mca_rthroughput: float = 0.0
    inlined_instruction_count: int = 0
    heat: HeatLevel = "cool"
    file_path: str = ""

    @property
    def badge(self) -> str:
        """Compact end-of-line annotation such as ``[12 insns · 9c]``."""
        unit = "insn" if self.instruction_count == 1 else "insns"
        parts = [f"{self.instruction_count} {unit}"]
        if self.byte_count > 0:
            parts.append(f"{self.byte_count}B")
        if self.mca_latency > 0:
            parts.append(f"{self.mca_latency}c")
        if self.inlined_instruction_count > 0:
            parts.append(f"+{self.inlined_instruction_count} inl")
        return "[" + " · ".join(parts) + "]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "file_path": self.file_path,
            "line": self.line,
            "instruction_count": self.instruction_count,
            "byte_count": self.byte_count,
            "mca_latency": self.mca_latency,
            "mca_rthroughput": round(self.mca_rthroughput, 2),
            "inlined_instruction_count": self.inlined_instruction_count,
            "heat": self.heat,
            "badge": self.badge,
        }


@dataclass(frozen=True)
class SourceCostReport:
    """Per-source-line cost summary for one compilation."""

    ok: bool
    lines: tuple[SourceLineCost, ...] = ()
    total_instructions: int = 0
    total_bytes: int = 0
    total_mca_latency: int = 0
    has_bytes: bool = False
    has_mca: bool = False
    files: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "lines": [item.to_dict() for item in self.lines],
            "total_instructions": self.total_instructions,
            "total_bytes": self.total_bytes,
            "total_mca_latency": self.total_mca_latency,
            "has_bytes": self.has_bytes,
            "has_mca": self.has_mca,
            "files": list(self.files),
            "error": self.error,
        }


def _infer_encoded_bytes(text: str) -> int:
    m_bytes = _OBJDUMP_BYTES_RE.match(text)
    if m_bytes is not None:
        return len(m_bytes.group("hex").split())
    m_word = _OBJDUMP_WORD_RE.match(text)
    if m_word is not None:
        return 4
    return 0


def _bucket_heat(scores: Sequence[float]) -> list[HeatLevel]:
    """Deterministically bucket scores into cool/warm/hot using p50/p85 thresholds."""
    if not scores:
        return []
    ordered = sorted(scores)
    lo = ordered[0]
    hi = ordered[-1]
    if lo == hi:
        return ["cool" for _ in scores]
    p50 = ordered[(len(ordered) - 1) // 2]
    p85_idx = min(len(ordered) - 1, -(-int(0.85 * (len(ordered) - 1) * 100) // 100))
    p85 = ordered[p85_idx]
    out: list[HeatLevel] = []
    for score in scores:
        if score >= p85 and score > lo:
            out.append("hot")
        elif score >= p50 and score > lo:
            out.append("warm")
        else:
            out.append("cool")
    return out


class _Accum:
    __slots__ = ("bytes", "inlined", "insns", "latency", "rt")

    def __init__(self) -> None:
        self.insns = 0
        self.bytes = 0
        self.latency = 0
        self.rt = 0.0
        self.inlined = 0


def _accumulate(
    acc: _Accum,
    *,
    n_bytes: int,
    latency: int,
    rt: float,
    is_inlined_attr: bool,
) -> None:
    acc.insns += 1
    acc.bytes += n_bytes
    acc.latency += latency
    acc.rt += rt
    if is_inlined_attr:
        acc.inlined += 1


def compute_source_cost(
    result: CompilationResult,
    *,
    mca_metrics: Sequence[McaInstructionMetric] = (),
    byte_counts: Mapping[int, int] | None = None,
    file_id: int | None = None,
) -> SourceCostReport:
    """Aggregate instruction count, bytes, and MCA cycles per ``(file_id, line)``.

    Inlined instructions (``source_file_id > 0``) are attributed both to the
    inlinee location and, when a primary-file callsite line was seen earlier in
    the same function/label block, to that primary callsite line (counted in
    ``inlined_instruction_count``).
    """
    return aggregate_asm_lines(
        result.lines,
        files=result.files,
        ok=result.ok,
        error=result.error_kind if not result.ok else None,
        mca_metrics=mca_metrics,
        byte_counts=byte_counts,
        file_id=file_id,
    )


def aggregate_asm_lines(
    asm_lines: Sequence[AsmLine],
    *,
    files: Sequence[str] = (),
    ok: bool = True,
    error: str | None = None,
    mca_metrics: Sequence[McaInstructionMetric] = (),
    byte_counts: Mapping[int, int] | None = None,
    file_id: int | None = None,
) -> SourceCostReport:
    """Pure line-level aggregation reusable by RPC caches and offline tests."""
    if not ok:
        return SourceCostReport(ok=False, files=tuple(files), error=error or "compile_error")

    mca_by_line = {m.asm_line: m for m in mca_metrics}
    buckets: dict[tuple[int, int], _Accum] = {}
    last_primary_line: int | None = None
    total_insns = 0
    total_bytes = 0
    total_latency = 0

    for ln in asm_lines:
        if ln.kind == "label":
            last_primary_line = None
            continue
        if ln.kind != "instruction":
            continue
        total_insns += 1
        n_bytes = (
            byte_counts.get(ln.asm_line, 0)
            if byte_counts is not None
            else _infer_encoded_bytes(ln.text)
        )
        mca = mca_by_line.get(ln.asm_line)
        lat = mca.latency if mca is not None else 0
        rt = mca.rthroughput if mca is not None else 0.0
        total_bytes += n_bytes
        total_latency += lat

        if ln.source_file_id is None or ln.source_line is None:
            continue

        key = (ln.source_file_id, ln.source_line)
        acc = buckets.setdefault(key, _Accum())
        _accumulate(acc, n_bytes=n_bytes, latency=lat, rt=rt, is_inlined_attr=False)

        if ln.source_file_id == 0:
            last_primary_line = ln.source_line
        elif last_primary_line is not None:
            callsite = buckets.setdefault((0, last_primary_line), _Accum())
            _accumulate(callsite, n_bytes=n_bytes, latency=lat, rt=rt, is_inlined_attr=True)

    has_bytes = total_bytes > 0
    has_mca = total_latency > 0

    items_raw = sorted(
        (key, acc) for key, acc in buckets.items() if file_id is None or key[0] == file_id
    )
    scores: list[float] = [
        float(acc.latency if has_mca else (acc.bytes if has_bytes else acc.insns))
        for _key, acc in items_raw
    ]
    heats = _bucket_heat(scores)

    out_lines: list[SourceLineCost] = []
    for ((fid, lnum), acc), heat in zip(items_raw, heats, strict=True):
        fpath = files[fid] if 0 <= fid < len(files) else ""
        out_lines.append(
            SourceLineCost(
                file_id=fid,
                line=lnum,
                instruction_count=acc.insns,
                byte_count=acc.bytes,
                mca_latency=acc.latency,
                mca_rthroughput=acc.rt,
                inlined_instruction_count=acc.inlined,
                heat=heat,
                file_path=fpath,
            )
        )

    return SourceCostReport(
        ok=True,
        lines=tuple(out_lines),
        total_instructions=total_insns,
        total_bytes=total_bytes,
        total_mca_latency=total_latency,
        has_bytes=has_bytes,
        has_mca=has_mca,
        files=tuple(files),
    )


def format_source_cost_text(report: SourceCostReport) -> str:
    """Format a :class:`SourceCostReport` as a compact plain-text table."""
    if not report.ok:
        return f"error: {report.error or 'compile_error'}"
    header = f"total: {report.total_instructions} insns"
    if report.has_bytes:
        header += f" · {report.total_bytes}B"
    if report.has_mca:
        header += f" · {report.total_mca_latency}c"
    rows = [header]
    for item in report.lines:
        loc = f"{item.file_path}:{item.line}" if item.file_path else f"line {item.line}"
        rows.append(f"  {item.heat:4s}  {loc}  {item.badge}")
    return "\n".join(rows)


def format_source_cost_markdown(report: SourceCostReport) -> str:
    """Format a :class:`SourceCostReport` as a GitHub-flavored Markdown table."""
    if not report.ok:
        return f"**Error:** {report.error or 'compile_error'}"
    cols = ["File", "Line", "Heat", "Insns"]
    if report.has_bytes:
        cols.append("Bytes")
    if report.has_mca:
        cols.append("Cycles")
    cols.append("Inlined")
    sep = ["---"] * len(cols)
    out = [
        f"| {' | '.join(cols)} |",
        f"| {' | '.join(sep)} |",
    ]
    for item in report.lines:
        row = [
            item.file_path or f"file#{item.file_id}",
            str(item.line),
            item.heat,
            str(item.instruction_count),
        ]
        if report.has_bytes:
            row.append(str(item.byte_count))
        if report.has_mca:
            row.append(str(item.mca_latency))
        row.append(str(item.inlined_instruction_count))
        out.append(f"| {' | '.join(row)} |")
    return "\n".join(out)
