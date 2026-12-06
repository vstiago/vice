"""Pure GAS/COFF/CodeView assembly parser for GCC and Clang output.

Supports:
- Linux ELF DWARF v4 (``.file <id> "path"`` + 3-field ``.loc``)
- Linux ELF DWARF v5 (``.file <id> "dir" "file" ...``)
- Windows Clang COFF/CodeView (``.cv_file`` + 4-field ``.cv_loc``, quoted MSVC
  labels like ``"?add@@YAHHH@Z":``, SEH directives, ``.debug$S`` section skipping)
- Multi-architecture comment markers (``#``, ``//``, ``@``, ``;``)
- Plain C functions, Itanium/MSVC/Rust mangled symbols, multi-label instructions,
  and primary-file vs ``#include`` header isolation.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.schema import AbiKind, AsmLine, LineKind, LineMappings

# Data directives preserved when attached to a kept label (e.g. string/float constants).
DATA_DIRECTIVES: frozenset[str] = frozenset(
    {
        ".ascii",
        ".asciz",
        ".string",
        ".byte",
        ".2byte",
        ".4byte",
        ".8byte",
        ".short",
        ".hword",
        ".word",
        ".long",
        ".quad",
        ".octa",
        ".float",
        ".single",
        ".double",
        ".zero",
        ".space",
        ".fill",
    }
)

# Section prefixes that contain purely debug/unwind/metadata tables (never shown).
_SKIPPED_SECTION_PREFIXES: tuple[str, ...] = (
    ".debug",
    ".eh_frame",
    ".pdata",
    ".xdata",
    ".drectve",
    ".note",
    ".comment",
    ".llvm_addrsig",
    ".addrsig",
)

# Compiler-internal local labels that should be filtered unless explicitly referenced.
_LOCAL_LABEL_RE = re.compile(r"^(?:\.L|\.?LBB|\.?LC|\.?LPI|\$L|L[A-Z_])")
_UNQUOTED_LABEL_DEF_RE = re.compile(r"^(?P<label>[A-Za-z0-9_.@$?]+):\s*$")
_QUOTED_LABEL_DEF_RE = re.compile(r'^"(?P<label>(?:[^"\\]|\\.)+)":\s*$')

# Label references inside instructions/data (supports ELF .L*, Mach-O LBB*/LC*/LPI*, $L*, numeric 1f/1b).
_LOCAL_LABEL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_$.])(\.L[A-Za-z0-9_.$]+|L(?:BB|C|PI)[A-Za-z0-9_.$]+|\$L[A-Za-z0-9_.$]+|\b\d+[fb]\b)"
)
_QUOTED_LABEL_REF_RE = re.compile(r'"((?:[^"\\]|\\.)+)"')

# Debug file table directives:
# DWARF5: .file 0 "dir" "file" [md5 ...]
_DWARF5_FILE_RE = re.compile(
    r'^\.file\s+(?P<id>\d+)\s+"(?P<dir>(?:[^"\\]|\\.)*)"\s+"(?P<name>(?:[^"\\]|\\.)*)"'
)
# DWARF4: .file 1 "path"
_DWARF4_FILE_RE = re.compile(r'^\.file\s+(?P<id>\d+)\s+"(?P<path>(?:[^"\\]|\\.)*)"')
# CodeView: .cv_file 1 "path" ["md5" ...]
_CV_FILE_RE = re.compile(r'^\.cv_file\s+(?P<id>\d+)\s+"(?P<path>(?:[^"\\]|\\.)*)"')

# Debug location directives:
# DWARF: .loc <file_id> <line> [col] [flags...]
_DWARF_LOC_RE = re.compile(r"^\.loc\s+(?P<file>\d+)\s+(?P<line>\d+)(?:\s+(?P<col>\d+))?")
# CodeView: .cv_loc <func_id> <file_id> <line> [col]
_CV_LOC_RE = re.compile(
    r"^\.cv_loc\s+(?P<func>\d+)\s+(?P<file>\d+)\s+(?P<line>\d+)(?:\s+(?P<col>\d+))?"
)

# Section switch directives:
_SECTION_RE = re.compile(r'^\.(?:section|sect)\s+(?P<name>"[^"]+"|[^\s,]+)')
# Symbol assignment like `@feat.00 = 0`
_ASSIGN_RE = re.compile(r"^[A-Za-z0-9_.@$]+\s*=")


@dataclass(frozen=True)
class ParsedAssembly:
    """Normalized output of parsing raw assembly text."""

    files: tuple[str, ...]
    lines: tuple[AsmLine, ...]
    mappings: LineMappings
    instruction_count: int
    truncated: bool = False


@dataclass
class _RawEntry:
    text: str
    kind: LineKind
    raw_file_id: int | None
    source_line: int | None
    source_col: int | None
    label_name: str | None = None
    is_local_label: bool = False
    is_quoted_label: bool = False


def _unescape_asm_string(value: str) -> str:
    return value.replace("\\\\", "\\").replace('\\"', '"')


def _normalize_path(path: str) -> str:
    cleaned = _unescape_asm_string(path).replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _join_dwarf5_path(directory: str, filename: str) -> str:
    norm_dir = _normalize_path(directory)
    norm_file = _normalize_path(filename)
    if not norm_dir or norm_dir == ".":
        return norm_file
    if norm_file.startswith("/") or (len(norm_file) >= 2 and norm_file[1] == ":"):
        return norm_file
    if norm_file.startswith(norm_dir.rstrip("/") + "/"):
        return norm_file
    return f"{norm_dir.rstrip('/')}/{norm_file}"


def strip_comment(line: str, *, comment_markers: tuple[str, ...] = ("#", "//", ";")) -> str:
    """Strip trailing comments while preserving comment characters inside quotes."""
    in_quotes = False
    escaped = False
    length = len(line)
    idx = 0
    while idx < length:
        ch = line[idx]
        if escaped:
            escaped = False
            idx += 1
            continue
        if in_quotes:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            idx += 1
            continue
        if ch == '"':
            in_quotes = True
            idx += 1
            continue
        for marker in comment_markers:
            if line.startswith(marker, idx):
                return line[:idx].rstrip()
        idx += 1
    return line.rstrip()


def _detect_comment_markers(text: str) -> tuple[str, ...]:
    """Detect architecture comment style (e.g. ARM64 ``//``, x86 ``#``, MASM ``;``)."""
    # Avoid stripping `@` on x86/ELF where `@function` / `@PLT` / `@progbits` appear.
    for line in text.splitlines()[:80]:
        stripped = line.lstrip()
        if stripped.startswith("//") or " // " in line:
            return ("//", "#")
    return ("#", "//", ";")


def _is_skipped_section(section_name: str) -> bool:
    clean = section_name.strip('"').lower()
    return any(clean.startswith(prefix) for prefix in _SKIPPED_SECTION_PREFIXES)


def _basename_lower(path: str) -> str:
    norm = path.replace("\\", "/")
    return os.path.basename(norm).lower()


def _choose_primary_raw_file_id(
    raw_files: dict[int, str],
    source_path: str | None,
) -> int | None:
    if not raw_files:
        return None

    # 1. Explicit <stdin> match (preferred for stdin compilation).
    for fid, path in sorted(raw_files.items()):
        if path in ("<stdin>", "-"):
            return fid

    # 2. Match requested source_path (full normalized path first, then basename).
    if source_path:
        target_norm = _normalize_path(source_path).lower()
        target_base = _basename_lower(source_path)
        for fid, path in sorted(raw_files.items()):
            if path.lower() == target_norm or path.lower().endswith("/" + target_norm):
                return fid
        for fid, path in sorted(raw_files.items()):
            if _basename_lower(path) == target_base:
                return fid

    # 3. Prefer first non-header file (DWARF5 often puts file 0 and file 1 as the main CU).
    header_exts = (".h", ".hh", ".hpp", ".hxx", ".inl")
    for fid, path in sorted(raw_files.items()):
        if not path.lower().endswith(header_exts):
            return fid

    return min(raw_files)


def _build_file_table(
    raw_files: dict[int, str],
    source_path: str | None,
) -> tuple[tuple[str, ...], dict[int, int]]:
    """Return deduplicated ``files[]`` with primary file at index 0 + raw_id -> file_id map."""
    if not raw_files:
        return (), {}

    primary_raw_id = _choose_primary_raw_file_id(raw_files, source_path)
    ordered_paths: list[str] = []
    path_to_idx: dict[str, int] = {}
    raw_to_idx: dict[int, int] = {}

    if primary_raw_id is not None:
        primary_path = raw_files[primary_raw_id]
        path_to_idx[primary_path] = 0
        ordered_paths.append(primary_path)
        raw_to_idx[primary_raw_id] = 0

    for fid in sorted(raw_files):
        path = raw_files[fid]
        idx = path_to_idx.get(path)
        if idx is None:
            idx = len(ordered_paths)
            path_to_idx[path] = idx
            ordered_paths.append(path)
        raw_to_idx[fid] = idx

    return tuple(ordered_paths), raw_to_idx


def _is_local_label_name(label: str, *, is_quoted: bool) -> bool:
    if is_quoted:
        # MSVC string-literal COMDAT labels like ??_C@... behave like data labels;
        # keep them if referenced, whereas regular MSVC functions (?foo@@...) are top-level.
        return label.startswith("??_C@")
    return bool(_LOCAL_LABEL_RE.match(label))


def _collect_label_refs(text: str) -> set[str]:
    refs: set[str] = set()
    for match in _LOCAL_LABEL_REF_RE.finditer(text):
        tok = match.group(1)
        if len(tok) >= 2 and tok[:-1].isdigit() and tok[-1] in ("f", "b"):
            refs.add(tok[:-1])
        else:
            refs.add(tok)
    for match in _QUOTED_LABEL_REF_RE.finditer(text):
        refs.add(match.group(1))
    return refs


def parse_gas_assembly(
    raw_text: str,
    *,
    source_path: str | None = None,
    demangle: bool = True,
    abi: AbiKind = "auto",
    demangler: Demangler | None = None,
    filter_directives: bool = True,
    filter_comments: bool = True,
    filter_unused_labels: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse GCC/Clang GAS/COFF/CodeView assembly into normalized :class:`AsmLine`s."""
    normalized_text = raw_text.replace("\r\n", "\n")
    comment_markers = _detect_comment_markers(normalized_text)

    raw_files: dict[int, str] = {}
    entries: list[_RawEntry] = []
    referenced_labels: set[str] = set()

    in_skipped_section = False
    cur_file_id: int | None = None
    cur_line: int | None = None
    cur_col: int | None = None

    for raw_line in normalized_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        # Always inspect section directives even while inside a skipped section (e.g. .text or .text 0).
        if stripped.split()[0] in (".text", ".data", ".bss", ".rodata"):
            in_skipped_section = False
            cur_file_id = None
            cur_line = None
            cur_col = None
            if not filter_directives:
                entries.append(_RawEntry(raw_line.rstrip(), "directive", None, None, None))
            continue

        sec_match = _SECTION_RE.match(stripped)
        if sec_match:
            sec_name = sec_match.group("name")
            in_skipped_section = _is_skipped_section(sec_name)
            cur_file_id = None
            cur_line = None
            cur_col = None
            if not in_skipped_section and not filter_directives:
                entries.append(_RawEntry(raw_line.rstrip(), "directive", None, None, None))
            continue

        if in_skipped_section:
            continue

        # Debug file table directives (always parsed regardless of filtering).
        cv_file_m = _CV_FILE_RE.match(stripped)
        if cv_file_m:
            raw_files[int(cv_file_m.group("id"))] = _normalize_path(cv_file_m.group("path"))
            continue

        d5_file_m = _DWARF5_FILE_RE.match(stripped)
        if d5_file_m:
            raw_files[int(d5_file_m.group("id"))] = _join_dwarf5_path(
                d5_file_m.group("dir"), d5_file_m.group("name")
            )
            continue

        d4_file_m = _DWARF4_FILE_RE.match(stripped)
        if d4_file_m:
            raw_files[int(d4_file_m.group("id"))] = _normalize_path(d4_file_m.group("path"))
            continue

        # Debug location directives.
        cv_loc_m = _CV_LOC_RE.match(stripped)
        if cv_loc_m:
            cur_file_id = int(cv_loc_m.group("file"))
            line_val = int(cv_loc_m.group("line"))
            cur_line = line_val if line_val >= 1 else None
            col_str = cv_loc_m.group("col")
            cur_col = int(col_str) if col_str is not None and int(col_str) > 0 else None
            continue

        loc_m = _DWARF_LOC_RE.match(stripped)
        if loc_m:
            cur_file_id = int(loc_m.group("file"))
            line_val = int(loc_m.group("line"))
            cur_line = line_val if line_val >= 1 else None
            col_str = loc_m.group("col")
            cur_col = int(col_str) if col_str is not None and int(col_str) > 0 else None
            continue

        # Strip comments safely (respecting string literals).
        no_comment = strip_comment(raw_line, comment_markers=comment_markers)
        no_comment_stripped = no_comment.strip()
        if not no_comment_stripped:
            if not filter_comments:
                entries.append(_RawEntry(raw_line.rstrip(), "comment", None, None, None))
            continue

        # Symbol assignments like `@feat.00 = 0`.
        if _ASSIGN_RE.match(no_comment_stripped):
            if not filter_directives:
                entries.append(_RawEntry(no_comment, "directive", None, None, None))
            continue

        # Quoted labels (e.g. Windows MSVC `"?square@vice_demo@@YAHH@Z":`).
        q_label_m = _QUOTED_LABEL_DEF_RE.match(no_comment_stripped)
        if q_label_m:
            lbl = q_label_m.group("label")
            is_local = _is_local_label_name(lbl, is_quoted=True)
            if not is_local:
                cur_file_id = None
                cur_line = None
                cur_col = None
            entries.append(
                _RawEntry(
                    text=f"{lbl}:",
                    kind="label",
                    raw_file_id=None,
                    source_line=None,
                    source_col=None,
                    label_name=lbl,
                    is_local_label=is_local,
                    is_quoted_label=True,
                )
            )
            continue

        # Unquoted labels (e.g. `add:`, `_ZN9vice_demo6squareEi:`, `.LBB0_1:`).
        u_label_m = _UNQUOTED_LABEL_DEF_RE.match(no_comment_stripped)
        if u_label_m:
            lbl = u_label_m.group("label")
            # Pure numeric local labels like `1:` are compiler-internal unless referenced.
            is_local = lbl.isdigit() or _is_local_label_name(lbl, is_quoted=False)
            if not is_local:
                cur_file_id = None
                cur_line = None
                cur_col = None
            entries.append(
                _RawEntry(
                    text=f"{lbl}:",
                    kind="label",
                    raw_file_id=None,
                    source_line=None,
                    source_col=None,
                    label_name=lbl,
                    is_local_label=is_local,
                    is_quoted_label=False,
                )
            )
            continue

        # Directives (lines starting with `.`).
        if no_comment_stripped.startswith("."):
            directive_tok = no_comment_stripped.split(None, 1)[0]
            if directive_tok in DATA_DIRECTIVES:
                referenced_labels.update(_collect_label_refs(no_comment_stripped))
                entries.append(
                    _RawEntry(
                        text=no_comment if filter_comments else raw_line.rstrip(),
                        kind="data",
                        raw_file_id=None,
                        source_line=None,
                        source_col=None,
                    )
                )
            elif not filter_directives:
                entries.append(
                    _RawEntry(
                        text=no_comment if filter_comments else raw_line.rstrip(),
                        kind="directive",
                        raw_file_id=None,
                        source_line=None,
                        source_col=None,
                    )
                )
            continue

        # Instruction line.
        referenced_labels.update(_collect_label_refs(no_comment_stripped))
        display_text = no_comment if filter_comments else raw_line.rstrip()
        entries.append(
            _RawEntry(
                text=display_text,
                kind="instruction",
                raw_file_id=cur_file_id,
                source_line=cur_line,
                source_col=cur_col,
            )
        )

    # Second pass: filter unused local labels and orphan data directives.
    filtered: list[_RawEntry] = []
    active_label_kept = False
    for entry in entries:
        if entry.kind == "label":
            assert entry.label_name is not None
            if (
                filter_unused_labels
                and entry.is_local_label
                and entry.label_name not in referenced_labels
            ):
                active_label_kept = False
                continue
            active_label_kept = True
            filtered.append(entry)
            continue

        if entry.kind == "data":
            if filter_directives and not active_label_kept:
                continue
            filtered.append(entry)
            continue

        if entry.kind == "instruction":
            active_label_kept = False
            filtered.append(entry)
            continue

        filtered.append(entry)

    # Batch demangle all mangled label names in ONE subprocess call.
    demangled_map: dict[str, str] = {}
    if demangle:
        mangled_names = [
            entry.label_name
            for entry in filtered
            if entry.kind == "label"
            and entry.label_name is not None
            and is_mangled(entry.label_name)
        ]
        if mangled_names:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled_names, abi=abi)

    # Build deduplicated file table (primary file at index 0).
    files, raw_to_file_id = _build_file_table(raw_files, source_path)

    truncated = False
    if len(filtered) > max_lines:
        filtered = filtered[:max_lines]
        truncated = True

    asm_lines: list[AsmLine] = []
    instruction_count = 0
    for idx, entry in enumerate(filtered, start=1):
        text = entry.text
        if entry.kind == "label" and entry.label_name is not None:
            demangled = demangled_map.get(entry.label_name)
            if demangled:
                text = f"{demangled}:"

        if entry.kind == "instruction":
            instruction_count += 1

        mapped_file_id: int | None = None
        mapped_line: int | None = None
        mapped_col: int | None = None
        if entry.raw_file_id is not None and entry.source_line is not None:
            mapped_file_id = raw_to_file_id.get(entry.raw_file_id)
            if mapped_file_id is not None:
                mapped_line = entry.source_line
                mapped_col = entry.source_col

        asm_lines.append(
            AsmLine(
                asm_line=idx,
                text=text,
                kind=entry.kind,
                source_file_id=mapped_file_id,
                source_line=mapped_line,
                source_col=mapped_col,
            )
        )

    lines_tuple = tuple(asm_lines)
    mappings = LineMappings.from_lines(lines_tuple, primary_file_id=0)
    return ParsedAssembly(
        files=files,
        lines=lines_tuple,
        mappings=mappings,
        instruction_count=instruction_count,
        truncated=truncated,
    )
