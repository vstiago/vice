"""Pure debug line-table parsers for linked, LTO, and release binaries (#278).

Supports:
- ``llvm-dwarfdump --debug-line`` (DWARF v4 and v5, ELF and Mach-O)
- ``llvm-pdbutil dump --l`` (Windows COFF/PDB line tables)
- ``llvm-objdump --line-numbers`` / GNU ``objdump -d -l`` fallback

All parsers are pure, stdlib-only, and free of ReDoS backtracking.
"""

from __future__ import annotations

import bisect
import os
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# DWARF debug_line header & table patterns (anchored, linear-time).
_CU_HDR_RE = re.compile(r"^debug_line\[0x[0-9a-fA-F]+\]:\s*$")
_VERSION_RE = re.compile(r"^\s*version:\s*(\d+)\s*$")
_INC_DIR_RE = re.compile(r'^\s*include_directories\[\s*(\d+)\s*\]\s*=\s*"([^"]*)"\s*$')
_FILE_HDR_RE = re.compile(r"^\s*file_names\[\s*(\d+)\s*\]:\s*$")
_FILE_NAME_RE = re.compile(r'^\s*name:\s*"([^"]*)"\s*$')
_FILE_DIR_IDX_RE = re.compile(r"^\s*dir_index:\s*(\d+)\s*$")
_DWARF_ROW_RE = re.compile(
    r"^\s*0x(?P<addr>[0-9a-fA-F]+)\s+(?P<line>\d+)\s+(?P<col>\d+)"
    r"\s+(?P<file>\d+)\s+\d+\s+\d+(?:\s+\d+)?(?P<flags>(?:\s+[A-Za-z_]\w*)*)\s*$"
)

# llvm-pdbutil dump --l patterns.
_PDB_FILE_HDR_RE = re.compile(
    r"^\s*(?P<file>(?:[A-Za-z]:)?[^(\r\n]+?\.[A-Za-z0-9_+]+)\s+\([A-Z0-9-]+:"
)
_PDB_SEG_OFF_RE = re.compile(
    r"^\s*(?:(?P<seg>[0-9a-fA-F]{4}):)?(?P<off>[0-9a-fA-F]{8})\s+"
    r"(?:line\s+(?P<line1>\d+)|(?P<line2>\d+):(?P<col2>\d+)|(?P<line3>\d+))"
    r"(?:\s|$)"
)
_PDB_ALT_ADDR_RE = re.compile(
    r"^\s*0x(?P<addr>[0-9a-fA-F]+)\s+-\s+(?P<line>\d+)(?::(?P<col>\d+))?(?:\s|$)"
)
_PDB_MOD_FILE_RE = re.compile(r"^\s*(?P<off>[0-9a-fA-F]+)\s*\|\s*(?P<line>\d+)\s*$")

# llvm-objdump --line-numbers / GNU objdump -d -l patterns.
_OBJDUMP_LOC_RE = re.compile(
    r"^(?:;\s*)?(?P<file>(?:[A-Za-z]:)?[^\r\n:]+?):(?P<line>\d+)(?:\s*\(.*\))?\s*$"
)
_OBJDUMP_INST_ADDR_RE = re.compile(r"^\s*(?P<addr>[0-9a-fA-F]+):\s+[0-9a-fA-F]{2,8}\s+")
_OBJDUMP_SEC_RE = re.compile(r"^(?:Disassembly of section |.*file format )")
_OBJDUMP_FUNC_HDR_RE = re.compile(r"^[0-9a-fA-F]+\s+<.+>:\s*$")


def normalize_debug_path(path: str) -> str:
    """Normalize a debug-info file path to forward slashes without redundant ``./``."""
    cleaned = path.strip().replace("\\", "/")
    if not cleaned:
        return ""
    drive = ""
    if len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha():
        drive = cleaned[:2]
        cleaned = cleaned[2:]
    if cleaned.startswith("//"):
        norm = "//" + posixpath.normpath(cleaned[2:]).lstrip("/")
    else:
        norm = posixpath.normpath(cleaned)
    if norm == ".":
        return ""
    return f"{drive}{norm}"


def _join_dir_and_file(directory: str, filename: str) -> str:
    norm_file = normalize_debug_path(filename)
    if not directory:
        return norm_file
    if norm_file.startswith("/") or (len(norm_file) >= 2 and norm_file[1] == ":"):
        return norm_file
    norm_dir = normalize_debug_path(directory)
    if not norm_dir:
        return norm_file
    sep = "" if norm_dir.endswith("/") else "/"
    return normalize_debug_path(f"{norm_dir}{sep}{norm_file}")


@dataclass(frozen=True)
class DebugLineEntry:
    """Single row from a DWARF, PDB, or objdump line-number table."""

    address: int
    file: str
    line: int
    column: int | None = None
    is_stmt: bool = True
    end_sequence: bool = False
    section: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "address": f"0x{self.address:x}",
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "is_stmt": self.is_stmt,
            "end_sequence": self.end_sequence,
        }
        if self.section is not None:
            payload["section"] = self.section
        return payload


@dataclass(frozen=True)
class DebugLineTable:
    """Sorted address-to-source mapping supporting O(log N) binary-search lookup."""

    entries: tuple[DebugLineEntry, ...] = ()
    _addresses: tuple[int, ...] = ()

    @classmethod
    def from_entries(cls, entries: Sequence[DebugLineEntry]) -> DebugLineTable:
        # Sort by address; for identical addresses keep end_sequence entries first
        # so a real line entry starting at the same address wins, and prefer lower
        # section indices (e.g. COFF section 1 / .text) over later sections.
        ordered = tuple(
            sorted(
                entries,
                key=lambda e: (
                    e.address,
                    0 if e.end_sequence else 1,
                    e.section if e.section is not None else 0,
                ),
            )
        )
        return cls(entries=ordered, _addresses=tuple(e.address for e in ordered))

    def lookup(self, address: int, *, section: int | None = None) -> DebugLineEntry | None:
        """Return the active source entry covering ``address``, or ``None``."""
        if not self.entries or address < self._addresses[0]:
            return None
        if section is not None:
            filtered = [e for e in self.entries if e.section == section and e.address <= address]
            if not filtered:
                return None
            entry = filtered[-1]
            if entry.end_sequence or entry.line <= 0 or not entry.file:
                return None
            return entry
        has_sections = any(e.section is not None for e in self.entries)
        if has_sections:
            sec1 = [e for e in self.entries if e.section in (None, 1) and e.address <= address]
            if sec1:
                entry = sec1[-1]
                if entry.end_sequence or entry.line <= 0 or not entry.file:
                    return None
                return entry
        idx = bisect.bisect_right(self._addresses, address) - 1
        entry = self.entries[idx]
        if entry.end_sequence or entry.line <= 0 or not entry.file:
            return None
        return entry

    def unique_files(self) -> tuple[str, ...]:
        seen: list[str] = []
        seen_set: set[str] = set()
        for entry in self.entries:
            if entry.end_sequence or not entry.file or entry.file in seen_set:
                continue
            seen_set.add(entry.file)
            seen.append(entry.file)
        return tuple(seen)

    def __len__(self) -> int:
        return len(self.entries)

    def __bool__(self) -> bool:
        return bool(self.entries)


def parse_dwarfdump_debug_line(raw_text: str) -> DebugLineTable:
    """Parse ``llvm-dwarfdump --debug-line`` output for DWARF v4 and v5."""
    entries: list[DebugLineEntry] = []
    inc_dirs: dict[int, str] = {}
    file_names: dict[int, tuple[str, int]] = {}
    cur_file_idx: int | None = None
    cur_file_name = ""
    cur_file_dir_idx = 0
    dwarf_version = 4
    in_table = False

    def _flush_file() -> None:
        nonlocal cur_file_idx, cur_file_name, cur_file_dir_idx
        if cur_file_idx is not None and cur_file_name:
            file_names[cur_file_idx] = (cur_file_name, cur_file_dir_idx)
        cur_file_idx = None
        cur_file_name = ""
        cur_file_dir_idx = 0

    for line in raw_text.replace("\r\n", "\n").splitlines():
        if _CU_HDR_RE.match(line):
            _flush_file()
            inc_dirs = {}
            file_names = {}
            dwarf_version = 4
            in_table = False
            continue

        if not in_table:
            ver_m = _VERSION_RE.match(line)
            if ver_m:
                dwarf_version = int(ver_m.group(1))
                continue

            dir_m = _INC_DIR_RE.match(line)
            if dir_m:
                inc_dirs[int(dir_m.group(1))] = dir_m.group(2)
                continue

            fhdr_m = _FILE_HDR_RE.match(line)
            if fhdr_m:
                _flush_file()
                cur_file_idx = int(fhdr_m.group(1))
                continue

            if cur_file_idx is not None:
                fname_m = _FILE_NAME_RE.match(line)
                if fname_m:
                    cur_file_name = fname_m.group(1)
                    continue
                fdir_m = _FILE_DIR_IDX_RE.match(line)
                if fdir_m:
                    cur_file_dir_idx = int(fdir_m.group(1))
                    continue

            if line.lstrip().startswith("Address") and "Line" in line and "File" in line:
                _flush_file()
                in_table = True
                continue

        row_m = _DWARF_ROW_RE.match(line)
        if row_m is None:
            continue
        in_table = True
        addr = int(row_m.group("addr"), 16)
        line_no = int(row_m.group("line"))
        col_no = int(row_m.group("col"))
        file_idx = int(row_m.group("file"))
        flags = row_m.group("flags")
        is_end = "end_sequence" in flags
        is_stmt = "is_stmt" in flags

        # In DWARF v4, file_idx 1 maps to file_names[1] and dir_idx 0 means compilation dir.
        # In DWARF v5, file_idx 0 maps to file_names[0] and dir_idx 0 maps to inc_dirs[0].
        resolved = file_names.get(file_idx)
        fpath = ""
        if resolved is not None:
            raw_name, dir_idx = resolved
            if dwarf_version >= 5:
                directory = inc_dirs.get(dir_idx, "")
            else:
                directory = inc_dirs.get(dir_idx, "") if dir_idx > 0 else inc_dirs.get(0, "")
            fpath = _join_dir_and_file(directory, raw_name)

        entries.append(
            DebugLineEntry(
                address=addr,
                file=fpath,
                line=line_no,
                column=col_no if col_no > 0 else None,
                is_stmt=is_stmt,
                end_sequence=is_end,
            )
        )

    _flush_file()
    return DebugLineTable.from_entries(entries)


def parse_pdbutil_lines(raw_text: str) -> DebugLineTable:
    """Parse ``llvm-pdbutil dump --l`` line information into a :class:`DebugLineTable`."""
    entries: list[DebugLineEntry] = []
    cur_file = ""

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("LINES") or stripped.startswith("Mod ") or stripped.startswith("=="):
            continue

        file_m = _PDB_FILE_HDR_RE.match(line)
        if file_m:
            cur_file = normalize_debug_path(file_m.group("file"))
            continue

        if not cur_file:
            continue

        alt_m = _PDB_ALT_ADDR_RE.match(line)
        if alt_m:
            addr = int(alt_m.group("addr"), 16)
            line_no = int(alt_m.group("line"))
            col_s = alt_m.group("col")
            entries.append(
                DebugLineEntry(
                    address=addr,
                    file=cur_file,
                    line=line_no,
                    column=int(col_s) if col_s else None,
                    is_stmt=True,
                )
            )
            continue

        seg_m = _PDB_SEG_OFF_RE.match(line)
        if seg_m:
            seg_s = seg_m.group("seg")
            sec_num = int(seg_s, 16) if seg_s else None
            addr = int(seg_m.group("off"), 16)
            line_s = seg_m.group("line1") or seg_m.group("line2") or seg_m.group("line3")
            col_s = seg_m.group("col2")
            if line_s:
                line_no = int(line_s)
                if line_no > 0:
                    entries.append(
                        DebugLineEntry(
                            address=addr,
                            file=cur_file,
                            line=line_no,
                            column=int(col_s) if col_s else None,
                            is_stmt=True,
                            section=sec_num,
                        )
                    )
            continue

        mod_m = _PDB_MOD_FILE_RE.match(line)
        if mod_m:
            addr = int(mod_m.group("off"), 16)
            line_no = int(mod_m.group("line"))
            if line_no > 0:
                entries.append(
                    DebugLineEntry(
                        address=addr,
                        file=cur_file,
                        line=line_no,
                        column=None,
                        is_stmt=True,
                    )
                )

    return DebugLineTable.from_entries(entries)


def parse_objdump_line_numbers(raw_text: str) -> DebugLineTable:
    """Fallback parser for ``llvm-objdump --line-numbers`` / GNU ``objdump -d -l``."""
    entries: list[DebugLineEntry] = []
    cur_file = ""
    cur_line = 0
    in_disasm = False

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _OBJDUMP_SEC_RE.match(stripped):
            in_disasm = True
            cur_line = 0
            continue
        if stripped.startswith(";") and stripped.endswith(":"):
            continue
        if not in_disasm and _OBJDUMP_FUNC_HDR_RE.match(stripped):
            in_disasm = True
            cur_line = 0
            continue

        inst_m = _OBJDUMP_INST_ADDR_RE.match(line)
        if inst_m:
            if cur_file and cur_line > 0:
                entries.append(
                    DebugLineEntry(
                        address=int(inst_m.group("addr"), 16),
                        file=cur_file,
                        line=cur_line,
                        column=None,
                        is_stmt=True,
                    )
                )
            continue

        loc_m = _OBJDUMP_LOC_RE.match(stripped)
        if loc_m:
            fpath = normalize_debug_path(loc_m.group("file"))
            lno = int(loc_m.group("line"))
            if fpath and lno > 0:
                cur_file = fpath
                cur_line = lno

    return DebugLineTable.from_entries(entries)


def _is_under_root(path_str: str, root_norm: str) -> bool:
    p = normalize_debug_path(path_str)
    if not p or not root_norm:
        return False
    if root_norm == "/":
        return p.startswith("/")
    r = root_norm.rstrip("/")
    if not r:
        return False
    # Case-insensitive check for Windows drive paths.
    if (len(p) >= 2 and p[1] == ":") or (len(r) >= 2 and r[1] == ":"):
        p_cmp, r_cmp = p.lower(), r.lower()
    else:
        p_cmp, r_cmp = p, r
    return p_cmp == r_cmp or p_cmp.startswith(r_cmp + "/")


def select_primary_file(
    files: Sequence[str],
    *,
    workspace_root: str | Path | None = None,
    source_path: str | None = None,
) -> str | None:
    """Choose the primary source file for a linked binary disassembly.

    Priority:
    1. Exact normalized match with ``source_path`` (case-sensitive on POSIX)
    2. Basename match with ``source_path`` (preferring files inside ``workspace_root``)
    3. First non-header file inside ``workspace_root``
    4. First file inside ``workspace_root``
    5. ``files[0]``
    """
    if not files:
        return None
    root_norm = normalize_debug_path(str(workspace_root)) if workspace_root is not None else ""
    src_norm = normalize_debug_path(source_path) if source_path else ""

    if src_norm:
        is_win_src = len(src_norm) >= 2 and src_norm[1] == ":"
        for f in files:
            fn = normalize_debug_path(f)
            if (is_win_src or (len(fn) >= 2 and fn[1] == ":")) and fn.lower() == src_norm.lower():
                return f
            if fn == src_norm:
                return f
        base = os.path.basename(src_norm).lower()
        base_matches = [
            f for f in files if os.path.basename(normalize_debug_path(f)).lower() == base
        ]
        if base_matches:
            if root_norm:
                for f in base_matches:
                    if _is_under_root(f, root_norm):
                        return f
            return base_matches[0]

    if root_norm:
        in_root = [f for f in files if _is_under_root(f, root_norm)]
        header_exts = (".h", ".hpp", ".hh", ".hxx", ".inl")
        for f in in_root:
            if not f.lower().endswith(header_exts):
                return f
        if in_root:
            return in_root[0]

    return files[0]
