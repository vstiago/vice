"""Pure NVIDIA CUDA PTX assembly parser (``nvcc -ptx -lineinfo`` / ``clang --cuda-device-only -S``).

Also provides :func:`parse_ptxas_info` to parse ``ptxas -v`` register usage,
shared-memory footprint, and local-memory spill warnings into :class:`Diagnostic`
entries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers._common import (
    ParsedAssembly,
    build_file_table,
    finalize_parsed_assembly,
    normalize_path,
)
from vice_core.schema import AsmLine, Diagnostic, LineKind

# `.file 1 "/proj/saxpy.cu"` or `.file 1 "/proj/saxpy.cu", 1700000000, 123`
_FILE_RE = re.compile(r'^\.file\s+(?P<id>\d+)\s+"(?P<path>(?:[^"\\]|\\.)*)"')
# `.loc 1 12 4` (optional trailing `, inlined_at ...`)
_LOC_RE = re.compile(r"^\.loc\s+(?P<file>\d+)\s+(?P<line>\d+)(?:\s+(?P<col>\d+))?")
# `.visible .entry _Z5saxpyifPKfPf(` or `.func (.param .b32 func_retval0) _Z3addii(`
_ENTRY_RE = re.compile(
    r"^(?:\.(?:visible|weak|extern)\s+)*\.(?P<kind>entry|func)\b"
    r"(?:\s*\([^)]*\))?\s+(?P<sym>[A-Za-z_$.][A-Za-z0-9_$.]*)\b"
)
# PTX local labels: `$L__BB0_1:`, `BB0_1:`, `LBB0_1:`
_LABEL_RE = re.compile(r"^(?P<label>(?:\$L|L?BB|\.?L)[A-Za-z0-9_$.]*):\s*$")
_LOCAL_REF_RE = re.compile(r"(?<![A-Za-z0-9_$.])((?:\$L|L?BB|\.?L)[A-Za-z0-9_$.]+)\b")
# Sections to skip completely (`.section .debug_info { ... }`)
_DEBUG_SECTION_RE = re.compile(r"^\.section\s+\.debug_[A-Za-z0-9_]+")
# Top-level boilerplate directives omitted when filter_directives=True
_NOISE_DIRECTIVE_PREFIXES: tuple[str, ...] = (
    ".version",
    ".target",
    ".address_size",
    ".pragma",
    ".extern",
    ".reqntid",
    ".maxntid",
    ".minnctapersm",
)
# PTX instruction line (optionally predicated `@%p1` or `@!%p1`, mnemonic starting with letter)
_INSTR_RE = re.compile(r"^(?:@!?(?:%[A-Za-z0-9_]+)\s+)?[a-z][a-z0-9_.]*(?:\s|;|$)")

# `ptxas -v` stderr patterns:
# ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'
# ptxas info    : Function properties for _Z5saxpyifPKfPf
#     16 bytes stack frame, 8 bytes spill stores, 8 bytes spill loads
# ptxas info    : Used 24 registers, 384 bytes cmem[0], 4096 bytes smem
_PTXAS_COMPILING_RE = re.compile(
    r"ptxas\s+info\s*:\s*Compiling\s+(?:entry\s+)?function\s+'(?P<sym>[^']+)'"
    r"(?:\s+for\s+'(?P<arch>[^']+)')?",
    re.IGNORECASE,
)
_PTXAS_FUNC_PROPS_RE = re.compile(
    r"ptxas\s+info\s*:\s*Function\s+properties\s+for\s+(?P<sym>\S+)",
    re.IGNORECASE,
)
_PTXAS_SPILL_RE = re.compile(
    r"(?P<stack>\d+)\s+bytes\s+stack\s+frame,\s*(?P<stores>\d+)\s+bytes\s+spill\s+stores,"
    r"\s*(?P<loads>\d+)\s+bytes\s+spill\s+loads",
    re.IGNORECASE,
)
_PTXAS_USED_RE = re.compile(
    r"ptxas\s+info\s*:\s*Used\s+(?P<regs>\d+)\s+registers(?P<rest>.*)",
    re.IGNORECASE,
)
_PTXAS_SMEM_RE = re.compile(r"(?P<bytes>\d+)\s+bytes\s+smem", re.IGNORECASE)
_PTXAS_LMEM_RE = re.compile(r"(?P<bytes>\d+)\s+bytes\s+lmem", re.IGNORECASE)


@dataclass
class _PtxEntry:
    text: str
    kind: LineKind
    raw_file_id: int | None
    source_line: int | None
    source_col: int | None
    label_name: str | None = None
    is_local: bool = False


def _strip_ptx_comments(line: str, in_block_comment: bool) -> tuple[str, bool]:
    """Strip ``//`` and ``/* ... */`` comments while respecting string literals."""
    out: list[str] = []
    i = 0
    n = len(line)
    in_quotes = False
    escaped = False
    while i < n:
        if in_block_comment:
            end = line.find("*/", i)
            if end == -1:
                return "".join(out).rstrip(), True
            in_block_comment = False
            i = end + 2
            continue
        ch = line[i]
        if in_quotes:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            i += 1
            continue
        if ch == '"':
            in_quotes = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if ch == "/" and i + 1 < n and line[i + 1] == "*":
            in_block_comment = True
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out).rstrip(), in_block_comment


def parse_ptx_assembly(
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
    """Parse NVIDIA PTX text into a normalized :class:`ParsedAssembly`."""
    raw_files: dict[int, str] = {}
    entries: list[_PtxEntry] = []
    referenced_locals: set[str] = set()

    cur_file_id: int | None = None
    cur_line: int | None = None
    cur_col: int | None = None
    in_block_comment = False
    in_debug_section = False
    debug_brace_depth = 0
    in_param_list = False

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        no_comment, in_block_comment = _strip_ptx_comments(raw_line, in_block_comment)
        stripped = no_comment.strip()

        if in_debug_section:
            debug_brace_depth += stripped.count("{") - stripped.count("}")
            if debug_brace_depth <= 0 and "}" in stripped:
                in_debug_section = False
                debug_brace_depth = 0
            continue

        if not stripped:
            if not filter_comments and raw_line.strip().startswith(("//", "/*")):
                entries.append(_PtxEntry(raw_line.rstrip(), "comment", None, None, None))
            continue

        if _DEBUG_SECTION_RE.match(stripped):
            in_debug_section = True
            debug_brace_depth = stripped.count("{") - stripped.count("}")
            if debug_brace_depth <= 0 and "}" in stripped:
                in_debug_section = False
            continue

        file_m = _FILE_RE.match(stripped)
        if file_m:
            fid = int(file_m.group("id"))
            raw_files[fid] = normalize_path(file_m.group("path"))
            continue

        loc_m = _LOC_RE.match(stripped)
        if loc_m:
            cur_file_id = int(loc_m.group("file"))
            ln_val = int(loc_m.group("line"))
            cur_line = ln_val if ln_val >= 1 else None
            col_str = loc_m.group("col")
            cur_col = int(col_str) if col_str is not None else None
            continue

        entry_m = _ENTRY_RE.match(stripped)
        if entry_m:
            sym = entry_m.group("sym")
            cur_line = None
            cur_col = None
            # Track multi-line parameter list `(.param ...)` before `{`
            paren_delta = stripped.count("(") - stripped.count(")")
            in_param_list = paren_delta > 0
            entries.append(
                _PtxEntry(
                    text=f"{sym}:",
                    kind="label",
                    raw_file_id=None,
                    source_line=None,
                    source_col=None,
                    label_name=sym,
                    is_local=False,
                )
            )
            continue

        if in_param_list:
            if ")" in stripped:
                in_param_list = False
            if not filter_directives:
                entries.append(_PtxEntry(no_comment, "directive", None, None, None))
            continue

        if stripped in ("{", "}"):
            if stripped == "}":
                cur_line = None
                cur_col = None
            if not filter_directives:
                entries.append(_PtxEntry(no_comment, "directive", None, None, None))
            continue

        lbl_m = _LABEL_RE.match(stripped)
        if lbl_m:
            lbl = lbl_m.group("label")
            entries.append(
                _PtxEntry(
                    text=f"{lbl}:",
                    kind="label",
                    raw_file_id=None,
                    source_line=None,
                    source_col=None,
                    label_name=lbl,
                    is_local=True,
                )
            )
            continue

        # Directives: `.reg`, `.shared`, `.local`, `.const`, `.global`, `.version`, ...
        if stripped.startswith("."):
            if filter_directives and stripped.startswith(_NOISE_DIRECTIVE_PREFIXES):
                continue
            if stripped.startswith((".reg", ".shared", ".local", ".const", ".global", ".param")):
                if not filter_directives:
                    entries.append(
                        _PtxEntry(
                            no_comment if filter_comments else raw_line.rstrip(),
                            "data",
                            None,
                            None,
                            None,
                        )
                    )
                continue
            if not filter_directives:
                entries.append(
                    _PtxEntry(
                        no_comment if filter_comments else raw_line.rstrip(),
                        "directive",
                        None,
                        None,
                        None,
                    )
                )
            continue

        # Instruction line
        for ref_m in _LOCAL_REF_RE.finditer(stripped):
            referenced_locals.add(ref_m.group(1))
        kind: LineKind = "instruction" if _INSTR_RE.match(stripped) else "directive"
        display = no_comment if filter_comments else raw_line.rstrip()
        if not display.startswith("\t"):
            display = "\t" + stripped
        entries.append(
            _PtxEntry(
                text=display,
                kind=kind,
                raw_file_id=cur_file_id if kind == "instruction" else None,
                source_line=cur_line if kind == "instruction" else None,
                source_col=cur_col if kind == "instruction" else None,
            )
        )

    # Filter unused local branch labels
    filtered: list[_PtxEntry] = []
    for entry in entries:
        if (
            filter_unused_labels
            and entry.kind == "label"
            and entry.is_local
            and entry.label_name is not None
            and entry.label_name not in referenced_locals
        ):
            continue
        filtered.append(entry)

    # Batch demangle kernel/device function names
    demangled_map: dict[str, str] = {}
    if demangle:
        mangled = [
            e.label_name
            for e in filtered
            if e.kind == "label"
            and not e.is_local
            and e.label_name is not None
            and is_mangled(e.label_name)
        ]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled, abi="itanium")

    files, raw_to_file_id = build_file_table(raw_files, source_path)

    asm_lines: list[AsmLine] = []
    for idx, entry in enumerate(filtered[:max_lines], start=1):
        text = entry.text
        if entry.kind == "label" and entry.label_name is not None:
            dem = demangled_map.get(entry.label_name)
            if dem:
                text = f"{dem}:"
        mapped_fid: int | None = None
        mapped_line: int | None = None
        mapped_col: int | None = None
        if entry.raw_file_id is not None and entry.source_line is not None:
            mapped_fid = raw_to_file_id.get(entry.raw_file_id)
            if mapped_fid is not None:
                mapped_line = entry.source_line
                mapped_col = entry.source_col
        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=entry.kind,
                source_file_id=mapped_fid,
                source_line=mapped_line,
                source_col=mapped_col,
            )
        )

    return finalize_parsed_assembly(
        asm_lines,
        files,
        max_lines=max_lines,
        already_truncated=len(filtered) > max_lines,
    )


def parse_ptxas_info(
    stderr: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
) -> tuple[Diagnostic, ...]:
    """Parse ``nvcc --ptxas-options=-v`` register, smem, and spill info into Diagnostics."""
    if not stderr or "ptxas" not in stderr.lower():
        return ()

    file_label = source_path or "<cuda>"
    cur_sym: str | None = None
    cur_arch: str | None = None
    raw_items: list[tuple[str | None, str | None, str, str]] = []  # (sym, arch, sev, msg)

    for raw_line in stderr.replace("\r\n", "\n").splitlines():
        line = raw_line.strip()
        if not line:
            continue

        comp_m = _PTXAS_COMPILING_RE.search(line)
        if comp_m:
            cur_sym = comp_m.group("sym")
            cur_arch = comp_m.group("arch")
            continue

        props_m = _PTXAS_FUNC_PROPS_RE.search(line)
        if props_m:
            cur_sym = props_m.group("sym")
            continue

        spill_m = _PTXAS_SPILL_RE.search(line)
        if spill_m:
            stack = int(spill_m.group("stack"))
            stores = int(spill_m.group("stores"))
            loads = int(spill_m.group("loads"))
            if stack > 0 or stores > 0 or loads > 0:
                msg = (
                    f"register spill: {stack} B stack frame, "
                    f"{stores} B spill stores, {loads} B spill loads"
                )
                raw_items.append((cur_sym, cur_arch, "warning", msg))
            continue

        used_m = _PTXAS_USED_RE.search(line)
        if used_m:
            regs = int(used_m.group("regs"))
            rest = used_m.group("rest")
            parts = [f"{regs} registers"]
            smem_m = _PTXAS_SMEM_RE.search(rest)
            if smem_m:
                parts.append(f"{smem_m.group('bytes')} B smem")
            lmem_m = _PTXAS_LMEM_RE.search(rest)
            lmem_bytes = int(lmem_m.group("bytes")) if lmem_m else 0
            if lmem_bytes > 0:
                parts.append(f"{lmem_bytes} B lmem")
            sev = "warning" if lmem_bytes > 0 else "note"
            raw_items.append((cur_sym, cur_arch, sev, "ptxas: " + ", ".join(parts)))

    if not raw_items:
        return ()

    demangled_map: dict[str, str] = {}
    if demangle:
        syms = [sym for sym, _a, _s, _m in raw_items if sym and is_mangled(sym)]
        if syms:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(syms, abi="itanium")

    diags: list[Diagnostic] = []
    for sym, arch, sev, msg in raw_items:
        label = demangled_map.get(sym, sym) if sym else None
        prefix = ""
        if label:
            prefix = f"{label}" + (f" [{arch}]" if arch else "") + ": "
        elif arch:
            prefix = f"[{arch}] "
        diags.append(
            Diagnostic(
                file=file_label,
                line=None,
                col=None,
                severity="warning" if sev == "warning" else "note",
                message=f"{prefix}{msg}",
            )
        )
    return tuple(diags)
