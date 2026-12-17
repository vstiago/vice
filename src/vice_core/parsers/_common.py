"""Shared pure helpers for assembly/bytecode parsers.

Provides:
- Canonical path normalization and primary-file selection (index 0 in ``files[]``)
- Deduplicated file-table builders for both integer-keyed DWARF/LLVM tables and
  string-path tables (MASM, objdump, Plan 9, javap)
- Standardized ``ParsedAssembly`` finalization (``max_lines`` cap + ``LineMappings``)
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vice_core.schema import AsmLine, LineMappings

_HEADER_EXTS: tuple[str, ...] = (".h", ".hh", ".hpp", ".hxx", ".inl")
_STDIN_NAMES: frozenset[str] = frozenset({"<stdin>", "-", "<anon>"})
_RUNNER_TEMP_RE = re.compile(r"(?:^|/)vice_[^/]+/source\.[^/]+$")


@dataclass(frozen=True)
class ParsedAssembly:
    """Normalized output from any assembly, IR, or bytecode parser."""

    files: tuple[str, ...]
    lines: tuple[AsmLine, ...]
    mappings: LineMappings
    instruction_count: int
    truncated: bool = False


def normalize_path(path: str) -> str:
    """Normalize path separators and collapse redundant segments."""
    cleaned = path.strip().strip('"').replace("\\", "/")
    if cleaned in _STDIN_NAMES or cleaned.endswith("/<stdin>"):
        return "<stdin>"
    if cleaned == "<anon>" or cleaned.endswith("/<anon>"):
        return "<anon>"
    return cleaned


def basename_lower(path: str) -> str:
    return os.path.basename(path.replace("\\", "/")).lower()


def choose_primary_raw_file_id(
    raw_files: Mapping[int, str],
    source_path: str | None,
) -> int | None:
    """Pick the primary source file ID from an integer-keyed DWARF/DIFile table."""
    if not raw_files:
        return None

    # 1. Explicit stdin / rustc `<anon>` match.
    for fid, path in sorted(raw_files.items()):
        if path in _STDIN_NAMES:
            return fid

    # 2. Match requested source_path (full normalized path first, then basename).
    if source_path:
        target_norm = normalize_path(source_path).lower()
        target_base = basename_lower(source_path)
        for fid, path in sorted(raw_files.items()):
            low = path.lower()
            if low == target_norm or low.endswith("/" + target_norm):
                return fid
        for fid, path in sorted(raw_files.items()):
            if basename_lower(path) == target_base:
                return fid

    # 2b. Match vice runner temp input files (``.../vice_<rand>/source.<ext>``)
    #     when input_mode="file" compiles a buffer under a generated filename
    #     and the toolchain emits stdlib/builtin entries ahead of it.
    for fid, path in sorted(raw_files.items()):
        if _RUNNER_TEMP_RE.search(path.lower()):
            return fid

    # 3. Prefer first non-header file.
    for fid, path in sorted(raw_files.items()):
        if not path.lower().endswith(_HEADER_EXTS):
            return fid

    return min(raw_files)


def build_file_table(
    raw_files: Mapping[int, str],
    source_path: str | None,
) -> tuple[tuple[str, ...], dict[int, int]]:
    """Return deduplicated ``files[]`` with primary file at index 0 + ``raw_id -> file_id`` map."""
    if not raw_files:
        return (), {}

    primary_raw_id = choose_primary_raw_file_id(raw_files, source_path)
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


def build_ordered_file_table(
    seen_files: Sequence[str],
    source_path: str | None,
) -> tuple[tuple[str, ...], dict[str, int]]:
    """Return deduplicated ``files[]`` with primary file at index 0 + ``path -> file_id`` map."""
    if not seen_files:
        return (), {}
    raw_files = dict(enumerate(seen_files))
    ordered, raw_to_idx = build_file_table(raw_files, source_path)
    path_to_idx = {seen_files[raw_id]: idx for raw_id, idx in raw_to_idx.items()}
    return ordered, path_to_idx


def finalize_parsed_assembly(
    asm_lines: Sequence[AsmLine],
    files: tuple[str, ...],
    *,
    max_lines: int = 50_000,
    already_truncated: bool = False,
) -> ParsedAssembly:
    """Apply ``max_lines`` cap, build :class:`LineMappings`, and return :class:`ParsedAssembly`."""
    truncated = already_truncated
    if len(asm_lines) > max_lines:
        capped = tuple(asm_lines[:max_lines])
        truncated = True
    else:
        capped = tuple(asm_lines)
    mappings = LineMappings.from_lines(capped, primary_file_id=0)
    inst_count = sum(1 for ln in capped if ln.kind == "instruction")
    return ParsedAssembly(
        files=files,
        lines=capped,
        mappings=mappings,
        instruction_count=inst_count,
        truncated=truncated,
    )
