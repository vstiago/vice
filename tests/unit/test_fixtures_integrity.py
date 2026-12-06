"""Verify golden fixture corpus completeness and key format markers."""

from __future__ import annotations

from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"

EXPECTED_MARKERS: dict[str, tuple[str, ...]] = {
    "windows_msvc_clang/math_c_O0.s": (".cv_file", ".cv_loc", "add:", "main:"),
    "windows_msvc_clang/math_cpp_O0.s": (".cv_file", ".cv_loc", '"?square@vice_demo@@YAHH@Z":'),
    "windows_msvc_clang/math_cpp_O2.s": (".cv_file", ".cv_loc", '"?compute@vice_demo@@YAHHH@Z":'),
    "windows_msvc_clang/with_include_O2.s": (".cv_file", "helper.h", "with_include.cpp"),
    "windows_msvc_clang/utf8_strings_O2.s": (".cv_file", "greeting"),
    "linux_elf_x86_64/math_c_dwarf4_O0.s": (".file", ".loc", "add:", "main:"),
    "linux_elf_x86_64/math_cpp_dwarf4_O2.s": (".file", ".loc", "_ZN9vice_demo6squareEi:"),
    "linux_elf_x86_64/math_cpp_dwarf5_O2.s": (".file\t0", ".loc", "_ZN9vice_demo7computeEii:"),
    "linux_elf_x86_64/with_include_dwarf5_O2.s": (".file", "helper.h", "with_include.cpp"),
    "linux_elf_aarch64/math_cpp_O2.s": (".loc", "//", "_ZN9vice_demo6squareEi:"),
    "llvm_ir/math_cpp_O1.ll": ("define ", "!dbg", "!DILocation"),
    "diagnostics/clang_syntax_error.stderr.txt": ("error:", "syntax_error.cpp"),
}


def test_golden_fixtures_exist_and_contain_expected_markers() -> None:
    for rel_path, markers in EXPECTED_MARKERS.items():
        path = FIXTURES_DIR / rel_path
        assert path.is_file(), f"Missing fixture: {rel_path}"
        content = path.read_text(encoding="utf-8")
        for marker in markers:
            assert marker in content, f"Expected marker {marker!r} missing from {rel_path}"


def test_no_personal_paths_leaked_in_any_fixture() -> None:
    """Scan EVERY fixture file under tests/fixtures/ for personal user paths."""
    all_files = sorted(p for p in FIXTURES_DIR.rglob("*") if p.is_file())
    assert len(all_files) >= 20
    for path in all_files:
        rel = path.relative_to(FIXTURES_DIR)
        content = path.read_text(encoding="utf-8", errors="replace")
        assert "C:\\Users\\" not in content, f"Personal path leaked into {rel}"
        assert "C:\\\\Users\\\\" not in content, f"Escaped personal path leaked into {rel}"
        assert "C:/Users/" not in content, f"POSIX personal path leaked into {rel}"
