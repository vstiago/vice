"""Pure parser for AMDGPU GCN/RDNA assembly (HIP via ``clang`` / ``hipcc``) (#305).

Zero runtime dependencies (stdlib only). Supports DWARF v4/v5 ``.file``/``.loc``
source-line mapping, skips ``.amdgpu_metadata``/``.debug_*`` blocks when
filtering directives, and recognizes ``s_*``/``v_*``/``ds_*``/``global_*``/
``flat_*``/``buffer_*``/``scratch_*`` GPU instructions.
"""

from __future__ import annotations

import re

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers._common import (
    ParsedAssembly,
    build_file_table,
    normalize_path,
)
from vice_core.schema import AsmLine, LineKind, LineMappings

_FILE_V4_RE = re.compile(r'^\.file\s+(?P<id>\d+)\s+"(?P<path>(?:[^"\\]|\\.)*)"\s*$')
_FILE_V5_RE = re.compile(
    r'^\.file\s+(?P<id>\d+)\s+"(?P<dir>(?:[^"\\]|\\.)*)"\s+"(?P<name>(?:[^"\\]|\\.)*)"'
)
_LOC_RE = re.compile(r"^\.loc\s+(?P<file>\d+)\s+(?P<line>\d+)(?:\s+(?P<col>\d+))?")
_LABEL_RE = re.compile(r"^(?P<label>[A-Za-z_.$][A-Za-z0-9_.$]*):\s*(?:;.*)?$")
_LOCAL_LABEL_RE = re.compile(r"^(?:\.?L|BB)\w*")
_SKIP_BLOCK_STARTS = {
    ".amdgpu_metadata": ".end_amdgpu_metadata",
    ".amdhsa_kernel": ".end_amdhsa_kernel",
}
_DEBUG_SECTION_RE = re.compile(r"^\.section\s+\.(?:debug_|note\.|comment)")
_AMDGPU_INSN_RE = re.compile(
    r"^(?:s|v|ds|global|flat|scratch|buffer|tbuffer|image|exp|smem|mubuf|mtbuf|mimg|sop[12ckp]|"
    r"vop[123cp]|vop3p|wmma)[a-z0-9_.]*(?:\s|$)",
    re.IGNORECASE,
)


def _strip_comment(line: str) -> str:
    """Strip ``;`` or ``//`` line comments outside double-quoted strings."""
    in_quotes = False
    escaped = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if escaped:
            escaped = False
        elif ch == "\\" and in_quotes:
            escaped = True
        elif ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes and (ch == ";" or (ch == "/" and i + 1 < n and line[i + 1] == "/")):
            return line[:i].rstrip()
        i += 1
    return line.rstrip()


def parse_amdgpu_assembly(
    raw_text: str,
    *,
    primary_file: str = "<stdin>",
    filter_directives: bool = True,
    demangle: bool = True,
    demangler: Demangler | None = None,
) -> ParsedAssembly:
    """Parse AMDGPU GCN/RDNA `.s` output into :class:`ParsedAssembly`."""
    raw_files: dict[int, str] = {}
    entries: list[tuple[str, LineKind, int | None, int | None, int | None]] = []
    cur_file: int | None = None
    cur_line: int | None = None
    cur_col: int | None = None
    skip_until: str | None = None
    in_debug_section = False
    demangle_candidates: list[str] = []

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        no_comment = _strip_comment(raw)
        stripped = no_comment.strip()
        if not stripped:
            continue

        if skip_until is not None:
            if stripped.startswith(skip_until):
                skip_until = None
            continue

        first_tok = stripped.split(None, 1)[0]
        if first_tok == ".section":
            if _DEBUG_SECTION_RE.match(stripped):
                in_debug_section = True
                continue
            in_debug_section = False
        elif first_tok in (".text", ".data", ".rodata", ".bss", ".previous", ".popsection"):
            in_debug_section = False
            if filter_directives:
                continue
        if in_debug_section:
            continue

        if filter_directives and first_tok in _SKIP_BLOCK_STARTS:
            skip_until = _SKIP_BLOCK_STARTS[first_tok]
            continue

        m_v5 = _FILE_V5_RE.match(stripped)
        if m_v5 is not None:
            fid = int(m_v5.group("id"), 10)
            directory = m_v5.group("dir").rstrip("/\\")
            name = m_v5.group("name")
            full = f"{directory}/{name}" if directory else name
            raw_files[fid] = normalize_path(full)
            continue

        m_v4 = _FILE_V4_RE.match(stripped)
        if m_v4 is not None:
            fid = int(m_v4.group("id"), 10)
            raw_files[fid] = normalize_path(m_v4.group("path"))
            continue

        m_loc = _LOC_RE.match(stripped)
        if m_loc is not None:
            cur_file = int(m_loc.group("file"), 10)
            line_num = int(m_loc.group("line"), 10)
            if line_num > 0:
                cur_line = line_num
                col_str = m_loc.group("col")
                cur_col = int(col_str, 10) if col_str is not None else None
            else:
                cur_line = None
                cur_col = None
            continue

        m_lbl = _LABEL_RE.match(stripped)
        if m_lbl is not None:
            lbl = m_lbl.group("label")
            if not _LOCAL_LABEL_RE.match(lbl) and demangle and is_mangled(lbl):
                demangle_candidates.append(lbl)
            entries.append((f"{lbl}:", "label", None, None, None))
            continue

        if stripped.startswith("."):
            if not filter_directives:
                entries.append((f"  {stripped}", "directive", None, None, None))
            continue

        if _AMDGPU_INSN_RE.match(stripped) or stripped[0].isalpha():
            entries.append((f"  {stripped}", "instruction", cur_file, cur_line, cur_col))

    if not raw_files:
        raw_files[0] = normalize_path(primary_file)
    files, raw_to_idx = build_file_table(raw_files, primary_file)

    demangled_map: dict[str, str] = {}
    if demangle and demangle_candidates:
        svc = demangler if demangler is not None else get_default_demangler()
        demangled_map = svc.demangle_many(demangle_candidates)

    lines: list[AsmLine] = []
    for text, kind, r_fid, s_line, s_col in entries:
        if kind == "label":
            sym = text[:-1]
            if sym in demangled_map and demangled_map[sym] != sym:
                text = f"{demangled_map[sym]}:"
        mapped_fid = raw_to_idx.get(r_fid) if r_fid is not None else None
        if mapped_fid is None or s_line is None or s_line < 1:
            mapped_fid = None
            s_line = None
            s_col = None
        lines.append(
            AsmLine(
                asm_line=len(lines) + 1,
                text=text,
                kind=kind,
                source_file_id=mapped_fid,
                source_line=s_line,
                source_col=s_col,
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
