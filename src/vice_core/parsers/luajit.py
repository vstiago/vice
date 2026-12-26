"""Pure parser for LuaJIT bytecode listings (``luajit -bl``) (#302).

Zero runtime dependencies (stdlib only). Maps ``[line]`` annotations on
bytecode instructions back to 1-based source line numbers.
"""

from __future__ import annotations

import re

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineMappings

_HDR_RE = re.compile(r"^--\s*BYTECODE\s*--\s*(?P<loc>.+?)\s*$")
_INSN_RE = re.compile(
    r"^(?P<pc>\d{4,})\s+(?:\[(?P<line>\d+)\]\s+)?(?P<op>[A-Z0-9_]+)(?P<rest>.*?)\s*$"
)


def parse_luajit_bytecode(raw_text: str, *, primary_file: str = "<stdin>") -> ParsedAssembly:
    """Parse ``luajit -bl`` output into :class:`ParsedAssembly`."""
    files = (primary_file,)
    lines: list[AsmLine] = []
    cur_line: int | None = None

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        m_hdr = _HDR_RE.match(stripped)
        if m_hdr is not None:
            cur_line = None
            lines.append(
                AsmLine(
                    asm_line=len(lines) + 1,
                    text=f"; {stripped}",
                    kind="label",
                    source_file_id=None,
                    source_line=None,
                )
            )
            continue
        m_insn = _INSN_RE.match(stripped)
        if m_insn is not None:
            ln_str = m_insn.group("line")
            if ln_str is not None:
                line_num = int(ln_str, 10)
                cur_line = line_num if line_num > 0 else None
            pc = m_insn.group("pc")
            op = m_insn.group("op")
            rest = m_insn.group("rest").rstrip()
            text = f"  {pc}  {op}{rest}"
            lines.append(
                AsmLine(
                    asm_line=len(lines) + 1,
                    text=text,
                    kind="instruction",
                    source_file_id=0 if cur_line is not None else None,
                    source_line=cur_line,
                )
            )

    out = tuple(lines)
    insns = sum(1 for ln in out if ln.kind == "instruction")
    return ParsedAssembly(
        files=files,
        lines=out,
        mappings=LineMappings.from_lines(out, primary_file_id=0),
        instruction_count=insns,
    )
