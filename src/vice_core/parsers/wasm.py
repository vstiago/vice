"""Pure WebAssembly parser for ``llvm-objdump`` wasm disassembly and WAT text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_OBJDUMP_FUNC_RE = re.compile(r"^[0-9a-fA-F]+\s+<(?P<sym>.+)>:\s*$")
_OBJDUMP_SRC_RE = re.compile(r"^;\s*(?P<file>(?:[A-Za-z]:)?[^:\r\n]+?):(?P<line>\d+)\s*$")
_OBJDUMP_INSN_RE = re.compile(
    r"^\s*(?P<addr>[0-9a-fA-F]+):\s+(?P<bytes>(?:[0-9a-fA-F]{2}\s+)+)\s*(?P<insn>.+?)\s*$"
)
_WAT_FUNC_RE = re.compile(r"^\s*\(func\s+(?P<sig>[^()\r\n]+)")


@dataclass
class _WasmEntry:
    text: str
    kind: LineKind
    file_path: str | None = None
    source_line: int | None = None
    sym_name: str | None = None


def parse_wasm_disassembly(
    raw_text: str,
    *,
    primary_file: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``llvm-objdump -d -l`` WebAssembly output or ``wasm2wat`` WAT text."""
    entries: list[_WasmEntry] = []
    seen_files: list[str] = []
    if primary_file is not None:
        seen_files.append(primary_file)

    cur_file: str | None = primary_file
    cur_line: int | None = None
    in_code_header = False

    lines = raw_text.replace("\r\n", "\n").splitlines()
    is_wat = any(
        ln.lstrip().startswith("(module") or ln.lstrip().startswith("(func") for ln in lines[:20]
    )

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue

        if is_wat:
            func_m = _WAT_FUNC_RE.match(raw_line)
            if func_m:
                entries.append(
                    _WasmEntry(
                        text=f"{func_m.group('sig').strip()}:",
                        kind="label",
                        file_path=cur_file,
                    )
                )
                continue
            if stripped in ("(module", ")"):
                continue
            if stripped.startswith(";;"):
                continue
            entries.append(
                _WasmEntry(
                    text="  " + stripped,
                    kind="instruction",
                    file_path=cur_file,
                )
            )
            continue

        # llvm-objdump wasm format
        if stripped.startswith("Disassembly of section") or "file format wasm" in stripped:
            continue

        func_match = _OBJDUMP_FUNC_RE.match(stripped)
        if func_match:
            sym = func_match.group("sym").strip()
            if sym == "CODE":
                in_code_header = True
                continue
            in_code_header = False
            cur_line = None
            entries.append(
                _WasmEntry(
                    text=f"{sym}:",
                    kind="label",
                    file_path=cur_file,
                    sym_name=sym,
                )
            )
            continue

        if in_code_header or stripped.startswith("#"):
            continue

        src_match = _OBJDUMP_SRC_RE.match(stripped)
        if src_match:
            fpath = src_match.group("file").strip()
            if primary_file is not None and (
                fpath == "<stdin>" or fpath.endswith(("/<stdin>", "\\<stdin>"))
            ):
                fpath = primary_file
            src_num = int(src_match.group("line"))
            cur_file = fpath
            cur_line = src_num if src_num >= 1 else None
            if fpath not in seen_files:
                seen_files.append(fpath)
            continue

        if stripped.startswith(";"):
            continue

        insn_match = _OBJDUMP_INSN_RE.match(raw_line)
        if insn_match:
            addr = insn_match.group("addr")
            raw_bytes = " ".join(insn_match.group("bytes").split())
            insn = " ".join(insn_match.group("insn").split())
            entries.append(
                _WasmEntry(
                    text=f"  {addr:>4s}: {raw_bytes:<8s} {insn}",
                    kind="instruction",
                    file_path=cur_file,
                    source_line=cur_line,
                )
            )

    if primary_file is None and seen_files:
        primary_file = seen_files[0]

    ordered_files: list[str] = []
    if primary_file is not None:
        ordered_files.append(primary_file)
    for f in seen_files:
        if f not in ordered_files:
            ordered_files.append(f)
    if not ordered_files:
        ordered_files.append("<stdin>")
    file_to_idx = {f: idx for idx, f in enumerate(ordered_files)}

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
        mapped_line: int | None = entry.source_line if fid is not None else None
        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=entry.kind,
                source_file_id=fid if mapped_line is not None else None,
                source_line=mapped_line,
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
