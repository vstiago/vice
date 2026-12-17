"""Pure MSVC MASM listing parser (``cl.exe /FAcs`` or ``/FAs``).

Parses:
- ``; File <path>`` file-switch markers
- ``; Line <N>`` source-line markers
- ``<symbol> PROC`` function entries (with batched MSVC ``?`` demangling)
- Local branch labels (``$LN4@foo:``) kept only when referenced
- Skips ``pdata``/``xdata``/``drectve`` unwind/linker metadata segments cleanly
- Keeps data definitions (``CONST``/``_DATA`` ``DB``/``DW``/``DD``/``DQ``...) outside
  ``PROC``; compiler-generated constants (``??_C@`` string literals, ``__real@``,
  ``__xmm@``) are kept only when referenced, mirroring GAS referenced-data behaviour
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers.gas import ParsedAssembly, strip_comment
from vice_core.schema import AsmLine, LineKind, LineMappings

_FILE_RE = re.compile(r"^;\s*File\s+(?P<path>.+?)\s*$")
# MSVC emits `; Line <N>` in `/FA` listings and `; <N>   : <source>` in `/FAs` / `/FAcs`.
_LINE_RE = re.compile(r"^;\s*(?:Line\s+(?P<line>\d+)\s*$|(?P<sline>\d+)\s*:)")
_PROC_RE = re.compile(r"^(?P<sym>\S+)\s+PROC\b")
_ENDP_RE = re.compile(r"^(?P<sym>\S+)\s+ENDP\b")
_SEG_RE = re.compile(r"^(?P<name>\S+)\s+SEGMENT\b")
_ENDS_RE = re.compile(r"^(?P<name>\S+)\s+ENDS\b")
_LABEL_RE = re.compile(r"^(?P<label>[A-Za-z0-9_.$@?]+):\s*$")
_LOCAL_REF_RE = re.compile(r"(?<![A-Za-z0-9_$.@])(\$L[A-Za-z0-9_@]+)")
# Data definitions: `??_C@_05CJBACGMB@hello@ DB 'hello', 00H` and continuation `DB ...` lines.
_DATA_KEYWORDS = r"(?:DB|DW|DD|DQ|DT|DF|BYTE|WORD|DWORD|QWORD|REAL4|REAL8|REAL10)"
_DATA_DEF_RE = re.compile(rf"^(?P<sym>[^\s;:]+)\s+(?P<body>{_DATA_KEYWORDS}\b.*)$", re.IGNORECASE)
_DATA_CONT_RE = re.compile(rf"^{_DATA_KEYWORDS}\b", re.IGNORECASE)
# Compiler-generated constant symbols that are hidden unless referenced.
_CONST_SYMBOL_PREFIXES: tuple[str, ...] = ("??_C@", "__real@", "__xmm@")
_CONST_REF_RE = re.compile(r"(\?\?_C@[A-Za-z0-9_@?$]+|__real@[0-9A-Fa-f]+|__xmm@[0-9A-Fa-f]+)")

# Optional `/FAcs` machine-code prefix: `  00000 8b c1   mov eax, ecx`
_OPCODE_PREFIX_RE = re.compile(r"^\s+[0-9a-fA-F]{5}\s+(?:[0-9a-fA-F]{2}\s+)+")

_SKIPPED_SEGMENTS: frozenset[str] = frozenset({"pdata", "xdata", "drectve"})
# Noise directives, matched on the exact (case-insensitive) first token so that labels
# or symbols that merely *start* with a keyword (``ENDLOOP:``, ``ENDMARK DD 1``) survive.
_NOISE_DIRECTIVES: frozenset[str] = frozenset(
    {"TITLE", "INCLUDE", "INCLUDELIB", "PUBLIC", "EXTRN", "COMDAT", "END", "OPTION", "_TEXT"}
)


@dataclass
class _MasmEntry:
    text: str
    kind: LineKind
    file_path: str | None
    source_line: int | None
    label_name: str | None = None
    is_local: bool = False


def _norm_path(path: str) -> str:
    return path.strip().replace("\\", "/")


def parse_masm_assembly(
    raw_text: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
    filter_directives: bool = True,
    filter_comments: bool = True,
    filter_unused_labels: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse MSVC ``cl.exe /FAcs`` or ``/FAs`` listing into normalized :class:`ParsedAssembly`."""
    entries: list[_MasmEntry] = []
    seen_files: list[str] = []
    referenced_locals: set[str] = set()

    cur_file: str | None = None
    cur_line: int | None = None
    in_skipped_seg = False
    in_proc = False

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        file_m = _FILE_RE.match(stripped)
        if file_m:
            cur_file = _norm_path(file_m.group("path"))
            if cur_file not in seen_files:
                seen_files.append(cur_file)
            continue

        line_m = _LINE_RE.match(stripped)
        if line_m:
            val = int(line_m.group("line") or line_m.group("sline"))
            cur_line = val if val >= 1 else None
            continue

        seg_m = _SEG_RE.match(stripped)
        if seg_m:
            in_skipped_seg = seg_m.group("name").lower() in _SKIPPED_SEGMENTS
            continue

        if _ENDS_RE.match(stripped):
            in_skipped_seg = False
            continue

        if in_skipped_seg:
            continue

        proc_m = _PROC_RE.match(stripped)
        if proc_m:
            sym = proc_m.group("sym")
            in_proc = True
            cur_line = None
            entries.append(
                _MasmEntry(
                    text=f"{sym}:",
                    kind="label",
                    file_path=None,
                    source_line=None,
                    label_name=sym,
                    is_local=False,
                )
            )
            continue

        if _ENDP_RE.match(stripped):
            in_proc = False
            cur_line = None
            continue

        no_comment = strip_comment(raw_line, comment_markers=(";",))
        no_comment_stripped = no_comment.strip()
        if not no_comment_stripped:
            if not filter_comments:
                entries.append(_MasmEntry(raw_line.rstrip(), "comment", None, None))
            continue

        if filter_directives and (
            no_comment_stripped.split(None, 1)[0].upper() in _NOISE_DIRECTIVES
            or no_comment_stripped.startswith("FLAT:")
        ):
            continue

        # Strip optional /FAcs address + hex opcode columns cleanly.
        cleaned = _OPCODE_PREFIX_RE.sub("\t", no_comment)
        cleaned_stripped = cleaned.strip()

        lbl_m = _LABEL_RE.match(cleaned_stripped)
        if lbl_m:
            lbl = lbl_m.group("label")
            entries.append(
                _MasmEntry(
                    text=f"{lbl}:",
                    kind="label",
                    file_path=None,
                    source_line=None,
                    label_name=lbl,
                    is_local=lbl.startswith("$L"),
                )
            )
            continue

        if not in_proc:
            data_m = _DATA_DEF_RE.match(cleaned_stripped)
            if data_m:
                sym = data_m.group("sym")
                entries.append(
                    _MasmEntry(
                        text=f"{sym}:",
                        kind="label",
                        file_path=None,
                        source_line=None,
                        label_name=sym,
                        is_local=sym.startswith(_CONST_SYMBOL_PREFIXES),
                    )
                )
                entries.append(_MasmEntry("\t" + data_m.group("body"), "data", None, None))
                continue
            if _DATA_CONT_RE.match(cleaned_stripped):
                entries.append(_MasmEntry("\t" + cleaned_stripped, "data", None, None))
                continue
            if filter_directives:
                continue

        for ref_m in _LOCAL_REF_RE.finditer(cleaned_stripped):
            referenced_locals.add(ref_m.group(1))
        for ref_m in _CONST_REF_RE.finditer(cleaned_stripped):
            referenced_locals.add(ref_m.group(1))

        entries.append(
            _MasmEntry(
                text=cleaned if cleaned.startswith("\t") else ("\t" + cleaned_stripped),
                kind="instruction",
                file_path=cur_file,
                source_line=cur_line,
            )
        )

    # Filter unused local labels and the data rows attached to them.
    filtered: list[_MasmEntry] = []
    active_label_kept = False
    for entry in entries:
        if entry.kind == "label":
            if (
                filter_unused_labels
                and entry.is_local
                and entry.label_name is not None
                and entry.label_name not in referenced_locals
            ):
                active_label_kept = False
                continue
            active_label_kept = True
        elif entry.kind == "data":
            if not active_label_kept:
                continue
        elif entry.kind == "instruction":
            active_label_kept = False
        filtered.append(entry)

    # Build deduplicated file table with primary file at index 0.
    primary_file: str | None = None
    if source_path and seen_files:
        target_base = os.path.basename(source_path.replace("\\", "/")).lower()
        for f in seen_files:
            if os.path.basename(f).lower() == target_base:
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

    # Batch demangle MSVC symbols.
    demangled_map: dict[str, str] = {}
    if demangle:
        mangled = [
            e.label_name
            for e in filtered
            if e.kind == "label"
            and e.label_name is not None
            and is_mangled(e.label_name)
            # Keep string-literal names verbatim so they match their references.
            and not e.label_name.startswith(_CONST_SYMBOL_PREFIXES)
        ]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled, abi="msvc")

    truncated = False
    if len(filtered) > max_lines:
        filtered = filtered[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    inst_count = 0
    for idx, entry in enumerate(filtered, start=1):
        text = entry.text
        if entry.kind == "label" and entry.label_name is not None:
            dem = demangled_map.get(entry.label_name)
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
