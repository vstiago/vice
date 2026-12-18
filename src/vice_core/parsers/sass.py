"""Pure NVIDIA CUDA SASS disassembly parser (``cuobjdump --dump-sass --dump-lineinfo`` / ``nvdisasm``)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers._common import (
    ParsedAssembly,
    build_ordered_file_table,
    finalize_parsed_assembly,
    normalize_path,
)
from vice_core.schema import AsmLine, LineKind

# `Function : _Z5saxpyifPKfPf` (cuobjdump) or `_Z5saxpyifPKfPf:` (nvdisasm)
_FUNC_RE = re.compile(r"^\s*Function\s*:\s*(?P<sym>\S+)\s*$")
# `//## File "/proj/saxpy.cu", line 5`
_LINEINFO_RE = re.compile(
    r'^\s*//##\s*File\s+"(?P<path>(?:[^"\\]|\\.)*)"\s*,\s*line\s+(?P<line>\d+)',
    re.IGNORECASE,
)
# `/*0010*/  @P0 FFMA R4, R2, R3, R4 ;  /* 0x0000000000007919 */`
_SASS_INSTR_RE = re.compile(
    r"^\s*/\*(?P<addr>[0-9a-fA-F]+)\*/\s+(?P<body>.+?)(?:\s*/\*\s*0x[0-9a-fA-F]+\s*\*/)?\s*$"
)
# Local SASS labels from nvdisasm: `.L_x_0:`
_LOCAL_LABEL_RE = re.compile(r"^\s*(?P<label>\.L[A-Za-z0-9_]+):\s*$")
# Boilerplate metadata lines from cuobjdump
_NOISE_PREFIXES: tuple[str, ...] = (
    "Fatbin",
    "arch =",
    "code version =",
    "host =",
    "compile_size =",
    "code for ",
    ".headerflags",
    ".elftype",
    ".section",
    ".align",
    ".global",
    ".weak",
    "....",
)


@dataclass
class _SassEntry:
    text: str
    kind: LineKind
    file_path: str | None
    source_line: int | None
    label_name: str | None = None


def parse_sass_disassembly(
    raw_text: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
    filter_directives: bool = True,
    filter_comments: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``cuobjdump --dump-sass --dump-lineinfo`` / ``nvdisasm`` output."""
    entries: list[_SassEntry] = []
    seen_files: list[str] = []
    cur_file: str | None = None
    cur_line: int | None = None

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        lineinfo_m = _LINEINFO_RE.match(stripped)
        if lineinfo_m:
            cur_file = normalize_path(lineinfo_m.group("path"))
            if cur_file not in seen_files:
                seen_files.append(cur_file)
            ln_val = int(lineinfo_m.group("line"))
            cur_line = ln_val if ln_val >= 1 else None
            continue

        func_m = _FUNC_RE.match(stripped)
        if func_m:
            sym = func_m.group("sym")
            cur_line = None
            entries.append(_SassEntry(f"{sym}:", "label", None, None, label_name=sym))
            continue

        lbl_m = _LOCAL_LABEL_RE.match(stripped)
        if lbl_m:
            lbl = lbl_m.group("label")
            entries.append(_SassEntry(f"{lbl}:", "label", None, None, label_name=lbl))
            continue

        instr_m = _SASS_INSTR_RE.match(raw_line)
        if instr_m:
            addr = instr_m.group("addr")
            body = instr_m.group("body").strip()
            # Collapse wide padding before trailing `;`
            body = re.sub(r"\s+;", " ;", body)
            text = f"\t{body}" if filter_comments else f"\t/*{addr}*/ {body}"
            entries.append(_SassEntry(text, "instruction", cur_file, cur_line))
            continue

        if filter_directives and (
            stripped.startswith(_NOISE_PREFIXES) or stripped.startswith("//")
        ):
            continue

        if not filter_directives:
            entries.append(_SassEntry(raw_line.rstrip(), "directive", None, None))

    demangled_map: dict[str, str] = {}
    if demangle:
        mangled = [
            e.label_name
            for e in entries
            if e.kind == "label" and e.label_name is not None and is_mangled(e.label_name)
        ]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled, abi="itanium")

    files, file_to_idx = build_ordered_file_table(seen_files, source_path)

    asm_lines: list[AsmLine] = []
    for idx, entry in enumerate(entries[:max_lines], start=1):
        text = entry.text
        if entry.kind == "label" and entry.label_name is not None:
            dem = demangled_map.get(entry.label_name)
            if dem:
                text = f"{dem}:"
        fid = file_to_idx.get(entry.file_path) if entry.file_path is not None else None
        sline = entry.source_line if fid is not None else None
        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=entry.kind,
                source_file_id=fid,
                source_line=sline,
            )
        )

    return finalize_parsed_assembly(
        asm_lines,
        files,
        max_lines=max_lines,
        already_truncated=len(entries) > max_lines,
    )
