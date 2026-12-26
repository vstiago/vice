"""Pure parser for SQLite VDBE ``EXPLAIN`` bytecode listings."""

from __future__ import annotations

import re

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_STMT_HDR_RE = re.compile(r"^--\s*stmt@(?P<line>\d+):\s*(?P<label>.+)$")
_VDBE_ROW_RE = re.compile(r"^\s*(?P<addr>\d+)\s+(?P<opcode>[A-Za-z][A-Za-z0-9_]*)\b")


def parse_sqlite_vdbe(
    raw_text: str,
    *,
    source_file: str = "<stdin>",
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse formatted SQLite ``EXPLAIN`` output into Schema v1 ``ParsedAssembly``."""
    lines: list[AsmLine] = []
    cur_src_line: int | None = None
    insn_count = 0
    truncated = False

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        if len(lines) >= max_lines:
            truncated = True
            break
        text = raw.rstrip()
        if not text:
            continue

        hdr = _STMT_HDR_RE.match(text)
        if hdr is not None:
            cur_src_line = int(hdr.group("line"))
            lines.append(
                AsmLine(
                    asm_line=len(lines) + 1,
                    text=f"{hdr.group('label').strip()}:",
                    kind="label",
                    source_file_id=0,
                    source_line=cur_src_line,
                )
            )
            continue

        kind: LineKind = "comment"
        src_fid: int | None = None
        src_ln: int | None = None
        if text.lstrip().startswith(("--", ";")):
            kind = "comment"
        elif _VDBE_ROW_RE.match(text):
            kind = "instruction"
            insn_count += 1
            src_fid = 0 if cur_src_line is not None else None
            src_ln = cur_src_line
        else:
            kind = "data"

        lines.append(
            AsmLine(
                asm_line=len(lines) + 1,
                text=text,
                kind=kind,
                source_file_id=src_fid,
                source_line=src_ln,
            )
        )

    lines_tuple = tuple(lines)
    return ParsedAssembly(
        files=(source_file,),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=insn_count,
        truncated=truncated,
    )
