"""Pure parser for ``llvm-mca`` machine code analyzer reports."""

from __future__ import annotations

import re

from vice_core.parsers.gas import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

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
_INSTR_INFO_ROW_RE = re.compile(r"^\s*\d+\s+\d+\s+[\d.]+\s+(?:[*\sU]*)\s+\S")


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
