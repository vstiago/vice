"""Pure parser for ``llvm-mca`` machine code analyzer reports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

HeatLevel = Literal["cool", "warm", "hot"]

_SECTION_HDR_RE = re.compile(
    r"^(?:\[\d+\]\s+Code Region\b.*|"
    r"Instruction Info:|"
    r"Resources:|"
    r"Resource pressure per iteration:|"
    r"Resource pressure by instruction:|"
    r"Timeline view:|"
    r"Average Wait times.*|"
    r"Dynamic Dispatch Stall Cycles:|"
    r"Dispatch Logic -.*|"
    r"Schedulers -.*|"
    r"Register File statistics:|"
    r"Retire Control Unit -.*|"
    r"Bottleneck analysis:)\s*$"
)
_INSTR_INFO_ROW_RE = re.compile(
    r"^\s*(?P<uops>\d+)\s+(?P<latency>\d+)\s+(?P<rt>[\d.]+)\s+(?:[*\sU]*)\s+(?P<insn>\S.*)$"
)


@dataclass(frozen=True)
class McaInstructionMetric:
    """Per-instruction cycle latency & reciprocal throughput parsed from ``llvm-mca``."""

    asm_line: int
    uops: int
    latency: int
    rthroughput: float
    instruction: str
    heat: HeatLevel

    @property
    def badge(self) -> str:
        return f"[{self.latency}c · {self.rthroughput:.2g} RT]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "asm_line": self.asm_line,
            "uops": self.uops,
            "latency": self.latency,
            "rthroughput": self.rthroughput,
            "instruction": self.instruction,
            "heat": self.heat,
            "badge": self.badge,
        }


def _classify_heat(latency: int, rthroughput: float) -> HeatLevel:
    if latency >= 5 or rthroughput >= 2.0:
        return "hot"
    if latency >= 2 or rthroughput >= 1.0:
        return "warm"
    return "cool"


def parse_llvm_mca_metrics(raw_text: str) -> tuple[McaInstructionMetric, ...]:
    """Extract per-instruction latency, uOps, and RThroughput from an ``llvm-mca`` report.

    ``asm_line`` is the 1-based line number matching :func:`parse_llvm_mca_report`
    (which skips blank lines).
    """
    metrics: list[McaInstructionMetric] = []
    in_instr_info = False
    asm_line = 0

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        text = raw_line.rstrip()
        stripped = text.strip()
        if not stripped:
            continue
        asm_line += 1

        if _SECTION_HDR_RE.match(stripped):
            in_instr_info = stripped == "Instruction Info:"
            continue

        if in_instr_info:
            m = _INSTR_INFO_ROW_RE.match(text)
            if m is not None:
                uops = int(m.group("uops"))
                latency = int(m.group("latency"))
                rt = float(m.group("rt"))
                insn = m.group("insn").strip()
                metrics.append(
                    McaInstructionMetric(
                        asm_line=asm_line,
                        uops=uops,
                        latency=latency,
                        rthroughput=rt,
                        instruction=insn,
                        heat=_classify_heat(latency, rt),
                    )
                )

    return tuple(metrics)


def parse_llvm_mca_report(
    raw_text: str,
    *,
    source_file: str = "<stdin>",
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``llvm-mca`` report text into Schema v1 ``ParsedAssembly``."""
    asm_lines: list[AsmLine] = []
    in_instr_info = False
    instruction_count = 0
    truncated = False

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        if len(asm_lines) >= max_lines:
            truncated = True
            break

        text = raw_line.rstrip()
        stripped = text.strip()
        if not stripped:
            continue

        kind: LineKind = "data"
        if _SECTION_HDR_RE.match(stripped):
            kind = "label"
            in_instr_info = stripped == "Instruction Info:"
        elif in_instr_info and _INSTR_INFO_ROW_RE.match(text):
            kind = "instruction"
            instruction_count += 1
        elif stripped.startswith("[") and "]:" in stripped:
            kind = "comment"

        asm_lines.append(
            AsmLine(
                asm_line=len(asm_lines) + 1,
                text=text,
                kind=kind,
                source_file_id=None,
                source_line=None,
            )
        )

    lines_tuple = tuple(asm_lines)
    return ParsedAssembly(
        files=(source_file,),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=instruction_count,
        truncated=truncated,
    )
