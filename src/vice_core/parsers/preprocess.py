"""Pure parser for C/C++ preprocessor expansion (``clang -E`` / ``gcc -E``)."""

from __future__ import annotations

import re
from pathlib import Path

from vice_core.parsers._common import ParsedAssembly, normalize_path
from vice_core.schema import AsmLine, LineKind, LineMappings

# Standard GCC/Clang preprocessor linemarker: `# 12 "path/to/file.cpp" 1 3`
_LINEMARKER_RE = re.compile(
    r'^#\s+(?P<line>\d+)\s+"(?P<file>(?:[^"\\]|\\.)*)"(?:\s+(?P<flags>.*))?$'
)


def _unescape_path(raw: str) -> str:
    return raw.replace("\\\\", "\\").replace('\\"', '"')


def _is_primary_file(path: str, primary_file: str) -> bool:
    norm = normalize_path(path)
    if norm in ("<stdin>", "<command-line>", "<built-in>"):
        return norm == "<stdin>"
    if primary_file and primary_file != "<stdin>":
        p_norm = normalize_path(primary_file)
        if norm == p_norm or norm.endswith("/" + Path(p_norm).name):
            return True
    return False


def parse_preprocessed_output(
    raw_text: str,
    *,
    primary_file: str = "<stdin>",
    filter_system_headers: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``clang -E`` / ``gcc -E`` output into Schema v1 ``ParsedAssembly``."""
    files: list[str] = [primary_file]
    file_to_id: dict[str, int] = {primary_file: 0}

    cur_file_id: int | None = 0
    cur_line: int | None = 1
    in_system_header = False
    skipped_system_lines = 0
    truncated = False
    out_lines: list[AsmLine] = []

    def _file_id(path: str) -> int:
        if _is_primary_file(path, primary_file):
            return 0
        existing = file_to_id.get(path)
        if existing is not None:
            return existing
        fid = len(files)
        files.append(path)
        file_to_id[path] = fid
        return fid

    def _flush_skipped() -> None:
        nonlocal skipped_system_lines
        if skipped_system_lines > 0 and len(out_lines) < max_lines:
            out_lines.append(
                AsmLine(
                    asm_line=len(out_lines) + 1,
                    text=f"// ... ({skipped_system_lines} system header lines omitted)",
                    kind="comment",
                    source_file_id=None,
                    source_line=None,
                )
            )
            skipped_system_lines = 0

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        m = _LINEMARKER_RE.match(raw)
        if m is not None:
            line_num = int(m.group("line"))
            fname = _unescape_path(m.group("file"))
            flags = set((m.group("flags") or "").split())
            is_builtin = fname in ("<built-in>", "<command-line>")
            in_system_header = is_builtin or ("3" in flags)
            if not in_system_header:
                _flush_skipped()
                if line_num > 0:
                    cur_file_id = _file_id(fname)
                    cur_line = line_num
                else:
                    cur_file_id = None
                    cur_line = None
            else:
                cur_file_id = None
                cur_line = None
            continue

        if filter_system_headers and in_system_header:
            if raw.strip():
                skipped_system_lines += 1
            continue

        if len(out_lines) >= max_lines:
            truncated = True
            break

        text = raw.rstrip()
        if not text and (not out_lines or out_lines[-1].text == ""):
            if cur_line is not None:
                cur_line += 1
            continue

        kind: LineKind = "comment" if text.lstrip().startswith("//") else "instruction"
        out_lines.append(
            AsmLine(
                asm_line=len(out_lines) + 1,
                text=text,
                kind=kind,
                source_file_id=cur_file_id if cur_line is not None and cur_line > 0 else None,
                source_line=(
                    cur_line
                    if cur_file_id is not None and cur_line is not None and cur_line > 0
                    else None
                ),
            )
        )
        if cur_line is not None:
            cur_line += 1

    _flush_skipped()
    lines_tuple = tuple(out_lines)
    return ParsedAssembly(
        files=tuple(files),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=sum(
            1 for ln in lines_tuple if ln.kind == "instruction" and ln.text.strip()
        ),
        truncated=truncated,
    )
