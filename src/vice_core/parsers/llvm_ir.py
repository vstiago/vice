"""Pure LLVM IR parser extracting ``!dbg`` / ``!DILocation`` source line mappings.

Supports:
- ``!DIFile(filename: "...", directory: "...")`` file table normalization
- ``!DISubprogram``, ``!DILexicalBlock``, ``!DILexicalBlockFile`` scope-to-file resolution
- ``!DILocation(line: N, column: C, scope: !S, ...)`` primary-file vs ``#include`` isolation
- Batched symbol demangling for ``@_Z...`` and quoted MSVC ``@"?..."`` identifiers
- Optional filtering of metadata tables, ``attributes #N``, target headers, and ``!dbg`` suffixes
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers.gas import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_DIFILE_RE = re.compile(
    r"^!(?P<id>\d+)\s*=\s*(?:distinct\s+)?!DIFile\("
    r'[^)]*filename:\s*"(?P<filename>(?:[^"\\]|\\.)*)"'
    r'(?:[^)]*directory:\s*"(?P<directory>(?:[^"\\]|\\.)*)")?'
)
_SCOPE_FILE_RE = re.compile(
    r"^!(?P<id>\d+)\s*=\s*(?:distinct\s+)?!(?:DISubprogram|DILexicalBlock|DILexicalBlockFile|DICompileUnit)\("
    r"(?P<body>.+)\)\s*$"
)
_DILOC_RE = re.compile(r"^!(?P<id>\d+)\s*=\s*(?:distinct\s+)?!DILocation\((?P<body>.+)\)\s*$")
_FIELD_INT_RE = re.compile(r"\b(?P<key>line|column):\s*(?P<val>\d+)")
_FIELD_REF_RE = re.compile(r"\b(?P<key>file|scope):\s*!(?P<ref>\d+)")

_DBG_ATTACH_RE = re.compile(r"(?:,\s*)?!dbg\s+!(?P<id>\d+)")
_DEFINE_RE = re.compile(r"^define\b")
_DECLARE_RE = re.compile(r"^declare\b")
_LABEL_RE = re.compile(r'^(?:"[^"]+"|[A-Za-z0-9_.$-]+):\s*(?:;.*)?$')

# Mangled global references in LLVM IR: `@_ZN...` or `@"?..."`
_IR_SYMBOL_RE = re.compile(r'@(?:"(?P<quoted>(?:[^"\\]|\\.)+)"|(?P<bare>[A-Za-z0-9_.$-]+))')

_HEADER_PREFIXES: tuple[str, ...] = (
    "source_filename =",
    "target datalayout =",
    "target triple =",
    "attributes #",
)


@dataclass(frozen=True)
class _DiLocation:
    line: int
    col: int | None
    scope_id: int | None


@dataclass
class _IrEntry:
    text: str
    kind: LineKind
    dbg_id: int | None


def _unescape(val: str) -> str:
    return val.replace("\\\\", "\\").replace('\\"', '"')


def _norm_ir_path(filename: str, directory: str) -> str:
    fn = _unescape(filename).replace("\\", "/")
    dr = _unescape(directory).replace("\\", "/")
    if fn.startswith("./"):
        fn = fn[2:]
    if not dr or dr == ".":
        return fn
    if fn.startswith("/") or (len(fn) >= 2 and fn[1] == ":"):
        return fn
    if fn.startswith(dr.rstrip("/") + "/"):
        return fn
    return f"{dr.rstrip('/')}/{fn}"


def _resolve_scope_file(
    scope_id: int | None,
    scope_to_file: dict[int, int],
    scope_to_parent: dict[int, int],
) -> int | None:
    visited: set[int] = set()
    cur = scope_id
    while cur is not None and cur not in visited:
        visited.add(cur)
        if cur in scope_to_file:
            return scope_to_file[cur]
        cur = scope_to_parent.get(cur)
    return None


def _choose_primary_file_id(
    di_files: dict[int, str],
    source_path: str | None,
) -> int | None:
    if not di_files:
        return None
    for fid, path in sorted(di_files.items()):
        if path in ("<stdin>", "-"):
            return fid
    if source_path:
        norm_target = source_path.replace("\\", "/").lower()
        base_target = os.path.basename(norm_target)
        for fid, path in sorted(di_files.items()):
            if path.lower() == norm_target or path.lower().endswith("/" + norm_target):
                return fid
        for fid, path in sorted(di_files.items()):
            if os.path.basename(path.lower()) == base_target:
                return fid
    header_exts = (".h", ".hh", ".hpp", ".hxx", ".inl")
    for fid, path in sorted(di_files.items()):
        if not path.lower().endswith(header_exts):
            return fid
    return min(di_files)


def _strip_ir_comment(line: str) -> str:
    in_quotes = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quotes:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            continue
        if ch == '"':
            in_quotes = True
        elif ch == ";":
            return line[:idx].rstrip()
    return line.rstrip()


def parse_llvm_ir(
    raw_text: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    demangler: Demangler | None = None,
    filter_directives: bool = True,
    filter_comments: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse LLVM IR text into normalized :class:`ParsedAssembly` with ``!dbg`` mappings."""
    normalized = raw_text.replace("\r\n", "\n")
    raw_lines = normalized.splitlines()

    # Pass 1: collect !DIFile, scope nodes, and !DILocation metadata.
    di_files: dict[int, str] = {}
    scope_to_file: dict[int, int] = {}
    scope_to_parent: dict[int, int] = {}
    di_locs: dict[int, _DiLocation] = {}

    for line in raw_lines:
        stripped = line.strip()
        if not stripped.startswith("!"):
            continue

        f_m = _DIFILE_RE.match(stripped)
        if f_m:
            di_files[int(f_m.group("id"))] = _norm_ir_path(
                f_m.group("filename"), f_m.group("directory") or ""
            )
            continue

        s_m = _SCOPE_FILE_RE.match(stripped)
        if s_m:
            node_id = int(s_m.group("id"))
            body = s_m.group("body")
            for ref_m in _FIELD_REF_RE.finditer(body):
                key = ref_m.group("key")
                ref = int(ref_m.group("ref"))
                if key == "file":
                    scope_to_file[node_id] = ref
                elif key == "scope":
                    scope_to_parent[node_id] = ref
            continue

        l_m = _DILOC_RE.match(stripped)
        if l_m:
            node_id = int(l_m.group("id"))
            body = l_m.group("body")
            line_num = 0
            col_num: int | None = None
            scope_ref: int | None = None
            for int_m in _FIELD_INT_RE.finditer(body):
                if int_m.group("key") == "line":
                    line_num = int(int_m.group("val"))
                elif int_m.group("key") == "column":
                    cval = int(int_m.group("val"))
                    col_num = cval if cval > 0 else None
            for ref_m in _FIELD_REF_RE.finditer(body):
                if ref_m.group("key") == "scope":
                    scope_ref = int(ref_m.group("ref"))
            di_locs[node_id] = _DiLocation(line=line_num, col=col_num, scope_id=scope_ref)

    # Build deduplicated files[] with primary source at index 0.
    primary_raw_fid = _choose_primary_file_id(di_files, source_path)
    ordered_files: list[str] = []
    path_to_idx: dict[str, int] = {}
    di_file_to_idx: dict[int, int] = {}

    if primary_raw_fid is not None:
        p_path = di_files[primary_raw_fid]
        path_to_idx[p_path] = 0
        ordered_files.append(p_path)
        di_file_to_idx[primary_raw_fid] = 0

    for fid in sorted(di_files):
        p_path = di_files[fid]
        idx = path_to_idx.get(p_path)
        if idx is None:
            idx = len(ordered_files)
            path_to_idx[p_path] = idx
            ordered_files.append(p_path)
        di_file_to_idx[fid] = idx

    # Pass 2: collect visible IR lines & referenced mangled symbols.
    entries: list[_IrEntry] = []
    mangled_syms: list[str] = []

    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.startswith(";"):
            if not filter_comments:
                entries.append(_IrEntry(text=raw_line.rstrip(), kind="comment", dbg_id=None))
            continue

        if stripped.startswith("!"):
            if not filter_directives:
                entries.append(_IrEntry(text=raw_line.rstrip(), kind="directive", dbg_id=None))
            continue

        if any(stripped.startswith(prefix) for prefix in _HEADER_PREFIXES):
            if not filter_directives:
                entries.append(_IrEntry(text=raw_line.rstrip(), kind="directive", dbg_id=None))
            continue

        if _DECLARE_RE.match(stripped) and filter_directives:
            continue

        dbg_id: int | None = None
        dbg_m = _DBG_ATTACH_RE.search(raw_line)
        if dbg_m:
            dbg_id = int(dbg_m.group("id"))

        display = _strip_ir_comment(raw_line) if filter_comments else raw_line.rstrip()
        if filter_directives and dbg_m:
            display = _DBG_ATTACH_RE.sub("", display).rstrip()

        if not display.strip():
            continue

        for sym_m in _IR_SYMBOL_RE.finditer(display):
            sym = sym_m.group("quoted") or sym_m.group("bare") or ""
            if is_mangled(sym):
                mangled_syms.append(sym)

        kind: LineKind
        if _DEFINE_RE.match(stripped) or _LABEL_RE.match(stripped):
            kind = "label"
        elif stripped == "}":
            kind = "directive"
        else:
            kind = "instruction"

        entries.append(_IrEntry(text=display, kind=kind, dbg_id=dbg_id))

    # Batch demangle any mangled global identifiers.
    demangled_map: dict[str, str] = {}
    if demangle and mangled_syms:
        svc = demangler if demangler is not None else get_default_demangler()
        demangled_map = svc.demangle_many(mangled_syms, abi="auto")

    def _replace_symbol(match: re.Match[str]) -> str:
        sym = match.group("quoted") or match.group("bare") or ""
        dem = demangled_map.get(sym)
        if not dem or dem == sym:
            return match.group(0)
        return f'@"{dem}"'

    truncated = False
    if len(entries) > max_lines:
        entries = entries[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    instruction_count = 0
    for idx, entry in enumerate(entries, start=1):
        text = _IR_SYMBOL_RE.sub(_replace_symbol, entry.text) if demangled_map else entry.text
        if entry.kind == "instruction":
            instruction_count += 1

        mapped_fid: int | None = None
        mapped_line: int | None = None
        mapped_col: int | None = None
        if entry.dbg_id is not None and entry.dbg_id in di_locs:
            loc = di_locs[entry.dbg_id]
            if loc.line >= 1:
                raw_di_fid = _resolve_scope_file(loc.scope_id, scope_to_file, scope_to_parent)
                if raw_di_fid is not None and raw_di_fid in di_file_to_idx:
                    mapped_fid = di_file_to_idx[raw_di_fid]
                    mapped_line = loc.line
                    mapped_col = loc.col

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

    lines_tuple = tuple(asm_lines)
    mappings = LineMappings.from_lines(lines_tuple, primary_file_id=0)
    return ParsedAssembly(
        files=tuple(ordered_files),
        lines=lines_tuple,
        mappings=mappings,
        instruction_count=instruction_count,
        truncated=truncated,
    )
