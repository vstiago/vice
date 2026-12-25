"""Unit tests for pure DWARF/PDB/objdump debug line-table parsers (#278)."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.debug_lines import (
    normalize_debug_path,
    parse_dwarfdump_debug_line,
    parse_objdump_line_numbers,
    parse_pdbutil_lines,
    select_primary_file,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "debug_lines"


def test_parse_elf_dwarf5_and_lookup_gaps() -> None:
    raw = (FIXTURES / "elf_dwarf5.dwarfdump.txt").read_text(encoding="utf-8")
    table = parse_dwarfdump_debug_line(raw)
    assert len(table) == 5
    assert table.unique_files() == ("/src/app/math.cpp", "/src/app/helper.h")

    assert table.lookup(0x0FFF) is None
    e0 = table.lookup(0x1000)
    assert e0 is not None and e0.file == "/src/app/math.cpp" and e0.line == 10
    e_mid = table.lookup(0x1008)
    assert e_mid is not None and e_mid.line == 11 and e_mid.column == 5
    e_inl = table.lookup(0x100C)
    assert e_inl is not None and e_inl.file == "/src/app/helper.h" and e_inl.line == 4
    # Past end_sequence returns None instead of bleeding into the next function.
    assert table.lookup(0x1020) is None
    assert table.lookup(0x2000) is None


def test_parse_macho_dwarf4() -> None:
    raw = (FIXTURES / "macho_dwarf4.dwarfdump.txt").read_text(encoding="utf-8")
    table = parse_dwarfdump_debug_line(raw)
    assert len(table) == 4
    assert table.unique_files() == ("/src/macos_app/dot.c",)
    e = table.lookup(0x100003F4A)
    assert e is not None and e.line == 7 and e.column == 12
    assert table.lookup(0x100003F60) is None


def test_parse_windows_pdb_lines() -> None:
    raw = (FIXTURES / "windows_coff.pdbutil.txt").read_text(encoding="utf-8")
    table = parse_pdbutil_lines(raw)
    assert len(table) == 4
    assert table.unique_files() == ("C:/src/win_app/math.cpp", "C:/src/win_app/helper.h")
    e = table.lookup(0x00000006)
    assert e is not None and e.file == "C:/src/win_app/math.cpp" and e.line == 11
    e_h = table.lookup(0x00000014)
    assert e_h is not None and e_h.file == "C:/src/win_app/helper.h" and e_h.line == 5


def test_parse_objdump_line_numbers_fallback() -> None:
    raw = (FIXTURES / "objdump_lines.txt").read_text(encoding="utf-8")
    table = parse_objdump_line_numbers(raw)
    assert len(table) == 6
    e = table.lookup(0x1004)
    assert e is not None and e.file == "/src/app/math.cpp" and e.line == 11
    e_h = table.lookup(0x1007)
    assert e_h is not None and e_h.file == "/src/app/helper.h" and e_h.line == 4


def test_normalize_and_select_primary_file() -> None:
    assert normalize_debug_path(r"C:\src\app\.\math.cpp") == "C:/src/app/math.cpp"
    files = ["/usr/include/c++/vector", "/src/app/helper.h", "/src/app/main.cpp"]
    assert select_primary_file(files, workspace_root="/src/app") == "/src/app/main.cpp"
    assert (
        select_primary_file(files, workspace_root="/src/app", source_path="/other/helper.h")
        == "/src/app/helper.h"
    )
    assert select_primary_file([]) is None
