"""Pure Go Plan 9 assembly parser (``go tool compile -S``)."""

from __future__ import annotations

import os
import re

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

# Function header: `main.add STEXT nosplit size=16 args=0x10 locals=0x0`
_STEXT_RE = re.compile(r"^(?P<name>\S+)\s+STEXT\b")
# Instruction line:
#   0x0000 00000 (main.go:4)	ADDQ	BX, AX
#   0x0000 00000 (<unknown line number>)	TEXT	main.add(SB), NOSPLIT
_INST_RE = re.compile(r"^\s*0x[0-9a-fA-F]+\s+\d+\s+\((?P<loc>[^)]+)\)\s+(?P<inst>.+?)\s*$")
_LOC_FILE_LINE_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)$")
_NOISE_MNEMONICS: tuple[str, ...] = ("FUNCDATA", "PCDATA", "TEXT\t", "TEXT ")


def parse_plan9_assembly(
    raw_text: str,
    *,
    source_path: str | None = None,
    filter_directives: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``go tool compile -S`` Plan 9 assembly into normalized :class:`ParsedAssembly`."""
    raw_entries: list[tuple[str, str, str | None, int | None]] = []
    seen_files: list[str] = []

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        if not raw_line.strip():
            continue

        stext_m = _STEXT_RE.match(raw_line.strip())
        if stext_m:
            raw_entries.append((f"{stext_m.group('name')}:", "label", None, None))
            continue

        inst_m = _INST_RE.match(raw_line)
        if not inst_m:
            continue

        inst_text = inst_m.group("inst").strip()
        if filter_directives and any(inst_text.startswith(m) for m in _NOISE_MNEMONICS):
            continue

        loc_raw = inst_m.group("loc").strip()
        file_path: str | None = None
        line_num: int | None = None
        loc_m = _LOC_FILE_LINE_RE.match(loc_raw)
        if loc_m:
            file_path = loc_m.group("file").replace("\\", "/")
            val = int(loc_m.group("line"))
            if val >= 1:
                line_num = val
                if file_path not in seen_files:
                    seen_files.append(file_path)

        raw_entries.append((f"\t{inst_text}", "instruction", file_path, line_num))

    primary_file: str | None = None
    if source_path and seen_files:
        base = os.path.basename(source_path.replace("\\", "/")).lower()
        for f in seen_files:
            if os.path.basename(f).lower() == base:
                primary_file = f
                break
    if primary_file is None and seen_files:
        primary_file = seen_files[0]

    ordered_files: list[str] = []
    if primary_file is not None:
        ordered_files.append(primary_file)
    for f in seen_files:
        if f not in ordered_files:
            ordered_files.append(f)
    file_to_idx = {f: idx for idx, f in enumerate(ordered_files)}

    truncated = False
    if len(raw_entries) > max_lines:
        raw_entries = raw_entries[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    inst_count = 0
    for idx, (text, kind_str, fpath, lnum) in enumerate(raw_entries, start=1):
        kind: LineKind = "label" if kind_str == "label" else "instruction"
        if kind == "instruction":
            inst_count += 1
        fid = file_to_idx.get(fpath) if fpath is not None else None
        sline = lnum if fid is not None else None
        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=kind,
                source_file_id=fid,
                source_line=sline,
            )
        )

    lines_tuple = tuple(asm_lines)
    return ParsedAssembly(
        files=tuple(ordered_files),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=inst_count,
        truncated=truncated,
    )
