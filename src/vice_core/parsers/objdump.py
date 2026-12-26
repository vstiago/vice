"""Pure binary disassembly parser for ``llvm-objdump`` and GNU ``objdump``."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

# Function symbol header: `0000000000000000 <vice_demo::square(int)>:`
_FUNC_HDR_RE = re.compile(r"^[0-9a-fA-F]+\s+<(?P<sym>.+)>:\s*$")
# llvm-objdump source line: `; .\tests/fixtures/sources\math_cpp.cpp:4`
# GNU objdump source line:  `/path/to/math_cpp.cpp:4` or `C:\path\math_cpp.cpp:4 (discriminator 1)`
_LOC_LINE_RE = re.compile(
    r"^(?:;\s*)?(?P<file>(?:[A-Za-z]:)?[^\r\n:]+?):(?P<line>\d+)(?:\s*\(.*\))?\s*$"
)
# Instruction line:
#   x86-64: `       2: 0f af c7                     	imul	eax, edi`
#   ARM64:  `       0: 0b010000     	add	w0, w0, w1`
_INST_LINE_RE = re.compile(
    r"^\s*(?P<addr>[0-9a-fA-F]+):\s+(?P<bytes>(?:[0-9a-fA-F]{2,8}\s+)+)\s*(?P<inst>.*?)\s*$"
)
# Relocation line: `		0000000000000003:  R_X86_64_PC32	foo-0x4`
_RELOC_LINE_RE = re.compile(r"^\s+[0-9a-fA-F]+:\s+(?P<reloc>R_[A-Za-z0-9_]+.+?)\s*$")


@dataclass
class _ObjEntry:
    text: str
    kind: LineKind
    file_path: str | None
    source_line: int | None
    sym_name: str | None = None


def _norm_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def parse_objdump_disassembly(
    raw_text: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``llvm-objdump -d -l -r`` / GNU ``objdump -d -l -r`` output."""
    entries: list[_ObjEntry] = []
    seen_files: list[str] = []
    cur_file: str | None = None
    cur_line: int | None = None
    in_function = False

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.startswith("Disassembly of section ") or "file format " in stripped:
            in_function = False
            cur_line = None
            continue

        func_m = _FUNC_HDR_RE.match(stripped)
        if func_m:
            sym = func_m.group("sym")
            in_function = True
            cur_line = None
            entries.append(
                _ObjEntry(
                    text=f"{sym}:",
                    kind="label",
                    file_path=None,
                    source_line=None,
                    sym_name=sym,
                )
            )
            continue

        if not in_function:
            continue

        # Instruction lines take priority over _LOC_LINE_RE because addresses contain `:`.
        inst_m = _INST_LINE_RE.match(raw_line)
        if inst_m:
            addr = inst_m.group("addr")
            raw_bytes = " ".join(inst_m.group("bytes").split())
            inst = inst_m.group("inst").strip()
            formatted = f"  {addr:>4}: {raw_bytes:<24} {inst}".rstrip()
            entries.append(
                _ObjEntry(
                    text=formatted,
                    kind="instruction",
                    file_path=cur_file,
                    source_line=cur_line,
                )
            )
            continue

        reloc_m = _RELOC_LINE_RE.match(raw_line)
        if reloc_m:
            entries.append(
                _ObjEntry(
                    text=f"        ; reloc: {reloc_m.group('reloc').strip()}",
                    kind="comment",
                    file_path=cur_file,
                    source_line=cur_line,
                )
            )
            continue

        # Skip llvm-objdump symbol echo lines like `; vice_demo::square(int)():`
        if stripped.startswith(";") and stripped.endswith(":"):
            continue

        loc_m = _LOC_LINE_RE.match(stripped)
        if loc_m:
            fpath = _norm_path(loc_m.group("file"))
            lval = int(loc_m.group("line"))
            if lval >= 1:
                cur_file = fpath
                cur_line = lval
                if fpath not in seen_files:
                    seen_files.append(fpath)
            continue

    # Deduplicated files[] with primary source at index 0.
    primary_file: str | None = None
    if source_path and seen_files:
        base = os.path.basename(source_path.replace("\\", "/")).lower()
        for f in seen_files:
            if os.path.basename(f).lower() == base:
                primary_file = f
                break
    if primary_file is None and seen_files:
        for f in seen_files:
            if f in ("<stdin>", "-"):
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

    # Demangle any labels that objdump left mangled.
    demangled_map: dict[str, str] = {}
    if demangle:
        mangled = [
            e.sym_name
            for e in entries
            if e.kind == "label" and e.sym_name is not None and is_mangled(e.sym_name)
        ]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled, abi="auto")

    truncated = False
    if len(entries) > max_lines:
        entries = entries[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    inst_count = 0
    for idx, entry in enumerate(entries, start=1):
        text = entry.text
        if entry.kind == "label" and entry.sym_name is not None:
            dem = demangled_map.get(entry.sym_name)
            if dem:
                text = f"{dem}:"
        if entry.kind == "instruction":
            inst_count += 1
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

    lines_tuple = tuple(asm_lines)
    return ParsedAssembly(
        files=tuple(ordered_files),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=inst_count,
        truncated=truncated,
    )
