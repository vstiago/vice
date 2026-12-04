"""Unit and integration tests for LLVM IR !dbg parser and LlvmIrAdapter."""

from __future__ import annotations

from pathlib import Path

from vice_core.demangle import Demangler
from vice_core.parsers.llvm_ir import parse_llvm_ir

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def _offline_demangler() -> Demangler:
    dem = Demangler(auto_discover=False)
    dem._cache[("itanium", "_ZN9vice_demo6squareEi")] = "vice_demo::square(int)"
    dem._cache[("itanium", "_ZN9vice_demo7computeEii")] = "vice_demo::compute(int, int)"
    dem._cache[("itanium", "_Z10use_helperi")] = "use_helper(int)"
    return dem


def test_parse_llvm_ir_math_cpp_fixture() -> None:
    raw = (FIXTURES_DIR / "llvm_ir/math_cpp_O1.ll").read_text(encoding="utf-8")
    parsed = parse_llvm_ir(raw, source_path="math_cpp.cpp", demangler=_offline_demangler())

    assert parsed.files[0].endswith("math_cpp.cpp")
    assert parsed.instruction_count > 5

    # Mangled symbols demangled on define lines; metadata & attributes stripped.
    texts = [line.text for line in parsed.lines]
    assert any("vice_demo::square(int)" in t for t in texts)
    assert any("vice_demo::compute(int, int)" in t for t in texts)
    assert not any("!DILocation" in t for t in texts)
    assert not any("!dbg" in t for t in texts)
    assert not any(t.startswith("attributes #") for t in texts)

    # Line mappings populated from !dbg -> !DILocation!
    assert 4 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert 12 in parsed.mappings.source_to_asm


def test_parse_llvm_ir_include_isolation() -> None:
    raw = (FIXTURES_DIR / "llvm_ir/with_include_O1.ll").read_text(encoding="utf-8")
    parsed = parse_llvm_ir(raw, source_path="with_include.cpp", demangler=_offline_demangler())

    assert parsed.files[0].endswith("with_include.cpp")
    assert any(f.endswith("helper.h") for f in parsed.files[1:])

    # Primary file instructions map to file_id 0; inlined helper.h instructions map to file_id != 0.
    helper_lines = [line for line in parsed.lines if line.source_file_id not in (None, 0)]
    primary_lines = [line for line in parsed.lines if line.source_file_id == 0]
    assert len(helper_lines) > 0
    assert len(primary_lines) > 0
    for hline in helper_lines:
        for asm_list in parsed.mappings.source_to_asm.values():
            assert hline.asm_line not in asm_list


def test_parse_llvm_ir_max_lines_truncation() -> None:
    raw = (FIXTURES_DIR / "llvm_ir/math_cpp_O1.ll").read_text(encoding="utf-8")
    capped = parse_llvm_ir(raw, source_path="math_cpp.cpp", max_lines=4)
    assert capped.truncated is True
    assert len(capped.lines) == 4
