"""Unit tests for the GAS/COFF/CodeView assembly parser against golden fixtures."""

from __future__ import annotations

from pathlib import Path

from vice_core.demangle import Demangler
from vice_core.parsers.gas import parse_gas_assembly, strip_comment

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def _offline_demangler() -> Demangler:
    """Deterministic demangler stub so unit tests run identically with or without llvm-cxxfilt."""
    dem = Demangler(auto_discover=False)
    dem._cache[("msvc", "?square@vice_demo@@YAHH@Z")] = "int vice_demo::square(int)"
    dem._cache[("msvc", "?compute@vice_demo@@YAHHH@Z")] = "int vice_demo::compute(int, int)"
    dem._cache[("msvc", "?use_helper@@YAHH@Z")] = "int use_helper(int)"
    dem._cache[("msvc", "?greeting@@YAPEBDXZ")] = "char const * greeting(void)"
    dem._cache[("itanium", "_ZN9vice_demo6squareEi")] = "vice_demo::square(int)"
    dem._cache[("itanium", "_ZN9vice_demo7computeEii")] = "vice_demo::compute(int, int)"
    dem._cache[("itanium", "_Z10use_helperi")] = "use_helper(int)"
    return dem


def test_strip_comment_preserves_string_literals() -> None:
    assert strip_comment('\t.asciz\t"hello # world" # trailing') == '\t.asciz\t"hello # world"'
    assert strip_comment("\tmov eax, 1 // arm comment") == "\tmov eax, 1"
    assert strip_comment("\t# full comment") == ""


def test_windows_codeview_cpp_o2_fixture() -> None:
    raw = (FIXTURES_DIR / "windows_msvc_clang/math_cpp_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(
        raw,
        source_path="math_cpp.cpp",
        demangler=_offline_demangler(),
    )

    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "int vice_demo::square(int):" in labels
    assert "int vice_demo::compute(int, int):" in labels
    # Debug section (.debug$S) and internal .Lfunc_begin0/.Ltmp0 labels must be stripped.
    assert not any(".Lfunc_begin0" in line.text for line in parsed.lines)
    assert not any("S_OBJNAME" in line.text for line in parsed.lines)
    assert not any("@feat.00" in line.text for line in parsed.lines)

    # Primary file at index 0, mapped lines present for line 4 (square) and line 8 (compute).
    assert parsed.files[0].endswith("math_cpp.cpp")
    assert 4 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert parsed.instruction_count > 5


def test_windows_codeview_plain_c_functions_preserved() -> None:
    raw = (FIXTURES_DIR / "windows_msvc_clang/math_c_O0.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(raw, source_path="math_c.c", demangler=_offline_demangler())
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "add:" in labels
    assert "main:" in labels
    assert parsed.instruction_count > 10


def test_windows_codeview_include_isolation() -> None:
    raw = (FIXTURES_DIR / "windows_msvc_clang/with_include_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(
        raw,
        source_path="with_include.cpp",
        demangler=_offline_demangler(),
    )
    assert parsed.files[0].endswith("with_include.cpp")
    assert any(f.endswith("helper.h") for f in parsed.files[1:])

    # Header instructions must map to file_id != 0 and NOT pollute source_to_asm for primary file!
    helper_lines = [line for line in parsed.lines if line.source_file_id == 1]
    primary_lines = [line for line in parsed.lines if line.source_file_id == 0]
    assert len(helper_lines) > 0
    assert len(primary_lines) > 0
    for helper_line in helper_lines:
        assert helper_line.asm_line in parsed.mappings.asm_to_source
        assert parsed.mappings.asm_to_source[helper_line.asm_line].file_id == 1
        for asm_list in parsed.mappings.source_to_asm.values():
            assert helper_line.asm_line not in asm_list

    # Branch target `.LBB0_1:` referenced by `jle .LBB0_1` must be kept.
    assert any(line.text == ".LBB0_1:" for line in parsed.lines)


def test_windows_utf8_string_literal_label_and_data_preserved() -> None:
    raw = (FIXTURES_DIR / "windows_msvc_clang/utf8_strings_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(
        raw,
        source_path="utf8_strings.cpp",
        demangler=_offline_demangler(),
    )
    assert any(line.kind == "data" and ".asciz" in line.text for line in parsed.lines)
    # .debug$S also has `.asciz "clang version ..."` — must NOT leak into output!
    assert not any("clang version" in line.text for line in parsed.lines)


def test_linux_dwarf4_and_dwarf5_x86_64_fixtures() -> None:
    for rel in (
        "linux_elf_x86_64/math_cpp_dwarf4_O2.s",
        "linux_elf_x86_64/math_cpp_dwarf5_O2.s",
    ):
        raw = (FIXTURES_DIR / rel).read_text(encoding="utf-8")
        parsed = parse_gas_assembly(raw, source_path="math_cpp.cpp", demangler=_offline_demangler())
        labels = [line.text for line in parsed.lines if line.kind == "label"]
        assert "vice_demo::square(int):" in labels
        assert "vice_demo::compute(int, int):" in labels
        assert parsed.files[0].endswith("math_cpp.cpp")
        assert 4 in parsed.mappings.source_to_asm
        assert 8 in parsed.mappings.source_to_asm
        assert not any("DW_TAG_compile_unit" in line.text for line in parsed.lines)


def test_linux_dwarf5_include_isolation() -> None:
    raw = (FIXTURES_DIR / "linux_elf_x86_64/with_include_dwarf5_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(
        raw,
        source_path="with_include.cpp",
        demangler=_offline_demangler(),
    )
    assert parsed.files[0].endswith("with_include.cpp")
    assert any(f.endswith("helper.h") for f in parsed.files[1:])
    assert any(line.source_file_id == 1 for line in parsed.lines)
    assert any(line.source_file_id == 0 for line in parsed.lines)


def test_linux_aarch64_comments_and_instructions() -> None:
    raw = (FIXTURES_DIR / "linux_elf_aarch64/math_cpp_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(raw, source_path="math_cpp.cpp", demangler=_offline_demangler())
    assert any("mul\tw0, w0, w0" in line.text for line in parsed.lines)
    assert not any("//" in line.text for line in parsed.lines)
    assert 4 in parsed.mappings.source_to_asm


def test_multi_label_reference_and_max_lines_truncation() -> None:
    sample = """\t.text
\t.file 1 "test.c"
foo:
\t.loc 1 1 0
\tcmp eax, 0
\tje .L1 # jump to .L1 or .L2
\tmov rax, .L1 - .L2
.L1:
\tret
.L2:
\tret
.L_UNUSED:
\tnop
"""
    parsed = parse_gas_assembly(sample, source_path="test.c", demangler=_offline_demangler())
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "foo:" in labels
    assert ".L1:" in labels
    assert ".L2:" in labels
    assert ".L_UNUSED:" not in labels

    capped = parse_gas_assembly(
        sample,
        source_path="test.c",
        demangler=_offline_demangler(),
        max_lines=3,
    )
    assert capped.truncated is True
    assert len(capped.lines) == 3
