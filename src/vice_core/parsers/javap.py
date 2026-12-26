"""Pure ``javap -c -p -l`` JVM bytecode parser with ``LineNumberTable`` mapping."""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_COMPILED_FROM_RE = re.compile(r'^Compiled from "(?P<file>[^"]+)"\s*$')
_CLASS_HEADER_RE = re.compile(
    r"^(?:public|protected|private|abstract|final|static|sealed|non-sealed|\s)*"
    r"(?:class|interface|enum|record)\s+(?P<sig>.+?)\s*\{\s*$"
)
_BYTECODE_RE = re.compile(r"^\s+(?P<offset>\d+):\s+(?P<instr>.+?)\s*$")
_LINETABLE_ENTRY_RE = re.compile(r"^\s*line\s+(?P<line>\d+):\s*(?P<offset>\d+)\s*$")
_METHOD_HEADER_RE = re.compile(r"^\s{2}(?P<sig>[^ ].+?);\s*$")
_STATIC_INIT_RE = re.compile(r"^\s{2}static\s*\{\};\s*$")


@dataclass
class _Entry:
    text: str
    kind: LineKind
    file_path: str | None
    source_line: int | None = None
    bytecode_offset: int | None = None
    method_idx: int | None = None


def parse_javap_bytecode(
    raw_text: str,
    *,
    primary_file: str | None = None,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``javap -c -p -l`` output into normalized Schema v1 ``ParsedAssembly``."""
    entries: list[_Entry] = []
    seen_files: list[str] = []
    current_file: str | None = primary_file
    if current_file is not None:
        seen_files.append(current_file)

    section: str = "top"  # "top" | "code" | "linetable" | "other"
    current_method_idx: int | None = None
    method_linetables: dict[int, list[tuple[int, int]]] = {}
    method_counter = 0

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        compiled_match = _COMPILED_FROM_RE.match(stripped)
        if compiled_match:
            fname = compiled_match.group("file").strip()
            current_file = fname
            if fname not in seen_files:
                seen_files.append(fname)
            section = "top"
            current_method_idx = None
            continue

        if stripped == "}":
            section = "top"
            current_method_idx = None
            continue

        class_match = _CLASS_HEADER_RE.match(stripped)
        if class_match:
            entries.append(
                _Entry(
                    text=f"{stripped[:-1].strip()}:",
                    kind="label",
                    file_path=current_file,
                )
            )
            section = "top"
            current_method_idx = None
            continue

        if stripped == "Code:":
            section = "code"
            continue

        if stripped == "LineNumberTable:":
            section = "linetable"
            continue

        if stripped in (
            "LocalVariableTable:",
            "Exception table:",
            "StackMapTable:",
            "LocalVariableTypeTable:",
        ):
            section = "other"
            continue

        if section == "linetable":
            lt_match = _LINETABLE_ENTRY_RE.match(raw_line)
            if lt_match and current_method_idx is not None:
                sline = int(lt_match.group("line"))
                offset = int(lt_match.group("offset"))
                if sline >= 1:
                    method_linetables.setdefault(current_method_idx, []).append((offset, sline))
                continue
            # Anything else exits LineNumberTable section.
            section = "top"

        if section == "code":
            bc_match = _BYTECODE_RE.match(raw_line)
            if bc_match:
                offset = int(bc_match.group("offset"))
                instr = bc_match.group("instr").rstrip()
                entries.append(
                    _Entry(
                        text=f"  {offset:4d}: {instr}",
                        kind="instruction",
                        file_path=current_file,
                        bytecode_offset=offset,
                        method_idx=current_method_idx,
                    )
                )
                continue
            # Non-bytecode lines (e.g. tableswitch/lookupswitch branches) inside Code:
            if raw_line.startswith(" " * 10):
                entries.append(
                    _Entry(
                        text=f"        {stripped}",
                        kind="instruction",
                        file_path=current_file,
                        method_idx=current_method_idx,
                    )
                )
                continue
            section = "top"

        if section == "other":
            # Skip LocalVariableTable / Exception table indented rows until next member.
            if raw_line.startswith(" " * 4):
                continue
            section = "top"

        # Method / constructor / static initializer header
        if (_STATIC_INIT_RE.match(raw_line) or _METHOD_HEADER_RE.match(raw_line)) and (
            "(" in stripped or stripped == "static {};"
        ):
            method_counter += 1
            current_method_idx = method_counter
            sig = stripped.rstrip(";").strip()
            entries.append(
                _Entry(
                    text=f"{sig}:",
                    kind="label",
                    file_path=current_file,
                    method_idx=current_method_idx,
                )
            )
            section = "top"

    # Back-patch source lines onto bytecode instructions from each method's LineNumberTable.
    sorted_tables: dict[int, tuple[list[int], list[int]]] = {}
    for midx, pairs in method_linetables.items():
        # Preserve original order for identical offsets (last wins or first wins — sort stable).
        ordered = sorted(pairs, key=lambda p: p[0])
        sorted_tables[midx] = ([p[0] for p in ordered], [p[1] for p in ordered])

    for entry in entries:
        if entry.method_idx is None:
            continue
        tbl = sorted_tables.get(entry.method_idx)
        if tbl is None:
            continue
        offsets, slines = tbl
        if entry.kind == "label" and slines:
            entry.source_line = slines[0]
        elif entry.kind == "instruction" and entry.bytecode_offset is not None:
            pos = bisect.bisect_right(offsets, entry.bytecode_offset) - 1
            if pos >= 0:
                entry.source_line = slines[pos]

    ordered_files: list[str] = []
    if primary_file is not None:
        ordered_files.append(primary_file)
    for f in seen_files:
        if f not in ordered_files:
            ordered_files.append(f)
    if not ordered_files:
        ordered_files.append("<stdin>")
    file_to_idx = {f: idx for idx, f in enumerate(ordered_files)}

    truncated = False
    if len(entries) > max_lines:
        entries = entries[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    inst_count = 0
    for idx, entry in enumerate(entries, start=1):
        if entry.kind == "instruction":
            inst_count += 1
        fid = file_to_idx.get(entry.file_path) if entry.file_path is not None else None
        mapped_line: int | None = entry.source_line if fid is not None else None
        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=entry.text,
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
