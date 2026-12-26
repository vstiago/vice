"""Pure parser for ``spirv-dis`` SPIR-V disassembly (#306).

Zero runtime dependencies (stdlib only). Tracks ``OpString`` file names,
``OpSource``, ``OpLine %file line col``, and ``OpNoLine`` to map instructions
back to source lines.
"""

from __future__ import annotations

import re

from vice_core.parsers._common import ParsedAssembly, build_file_table, normalize_path
from vice_core.schema import AsmLine, LineKind, LineMappings

_OP_STRING_RE = re.compile(r'^(?P<id>%[A-Za-z0-9_]+)\s*=\s*OpString\s+"(?P<val>(?:[^"\\]|\\.)*)"')
_OP_SOURCE_RE = re.compile(r"^OpSource\s+\S+\s+\d+(?:\s+(?P<fid>%[A-Za-z0-9_]+))?")
_OP_LINE_RE = re.compile(r"^OpLine\s+(?P<fid>%[A-Za-z0-9_]+)\s+(?P<line>\d+)\s+(?P<col>\d+)")
_OP_FUNC_RE = re.compile(r"^(?P<id>%[A-Za-z0-9_]+)\s*=\s*OpFunction\b")
_OP_LABEL_RE = re.compile(r"^(?P<id>%[A-Za-z0-9_]+)\s*=\s*OpLabel\b")
_INSN_RE = re.compile(r"^(?:%[A-Za-z0-9_]+\s*=\s*)?Op[A-Z][A-Za-z0-9_]*\b")
_META_OPS = ("OpCapability", "OpExtInstImport", "OpMemoryModel", "OpEntryPoint", "OpExecutionMode")


def parse_spirv_disassembly(
    raw_text: str,
    *,
    primary_file: str = "<stdin>",
    filter_directives: bool = True,
) -> ParsedAssembly:
    """Parse ``spirv-dis`` text output into :class:`ParsedAssembly`."""
    string_id_to_int: dict[str, int] = {}
    raw_files: dict[int, str] = {}
    next_fid = 1
    entries: list[tuple[str, LineKind, int | None, int | None, int | None]] = []
    cur_fid: int | None = None
    cur_line: int | None = None
    cur_col: int | None = None

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            if not filter_directives:
                entries.append((stripped, "comment", None, None, None))
            continue

        m_str = _OP_STRING_RE.match(stripped)
        if m_str is not None:
            sid = m_str.group("id")
            val = normalize_path(m_str.group("val"))
            fid = next_fid
            next_fid += 1
            string_id_to_int[sid] = fid
            raw_files[fid] = val
            if not filter_directives:
                entries.append((f"  {stripped}", "directive", None, None, None))
            continue

        m_src = _OP_SOURCE_RE.match(stripped)
        if m_src is not None:
            fid_tok = m_src.group("fid")
            if fid_tok and fid_tok in string_id_to_int:
                cur_fid = string_id_to_int[fid_tok]
            if not filter_directives:
                entries.append((f"  {stripped}", "directive", None, None, None))
            continue

        m_line = _OP_LINE_RE.match(stripped)
        if m_line is not None:
            fid_tok = m_line.group("fid")
            cur_fid = string_id_to_int.get(fid_tok)
            line_num = int(m_line.group("line"), 10)
            if line_num > 0:
                cur_line = line_num
                cur_col = int(m_line.group("col"), 10)
            else:
                cur_line = None
                cur_col = None
            continue

        if stripped == "OpNoLine":
            cur_line = None
            cur_col = None
            continue

        m_fn = _OP_FUNC_RE.match(stripped)
        if m_fn is not None:
            entries.append((f"{m_fn.group('id')}:", "label", cur_fid, cur_line, cur_col))
            entries.append((f"  {stripped}", "instruction", cur_fid, cur_line, cur_col))
            continue

        m_lbl = _OP_LABEL_RE.match(stripped)
        if m_lbl is not None:
            entries.append((f"{m_lbl.group('id')}:", "label", None, None, None))
            continue

        if stripped.startswith(_META_OPS):
            if not filter_directives:
                entries.append((f"  {stripped}", "directive", None, None, None))
            continue

        if _INSN_RE.match(stripped):
            entries.append((f"  {stripped}", "instruction", cur_fid, cur_line, cur_col))

    if not raw_files:
        raw_files[0] = normalize_path(primary_file)
    files, raw_to_idx = build_file_table(raw_files, primary_file)

    lines: list[AsmLine] = []
    for text, kind, r_fid, s_line, s_col in entries:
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
