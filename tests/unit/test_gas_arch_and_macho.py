"""GAS parser correctness: per-architecture comment markers (#169) and Mach-O handling (#170)."""

from __future__ import annotations

from pathlib import Path

import pytest

from vice_core.parsers.gas import _detect_comment_markers, parse_gas_assembly

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
SOURCE = "tests/fixtures/sources/"


def _parse(rel: str, source: str) -> tuple[list[str], list[str], list[str]]:
    raw = (FIXTURES_DIR / rel).read_text(encoding="utf-8")
    parsed = parse_gas_assembly(raw, source_path=SOURCE + source, demangle=False)
    assert parsed.files == (SOURCE + source,)
    by_kind: dict[str, list[str]] = {"label": [], "instruction": [], "data": []}
    for line in parsed.lines:
        by_kind.setdefault(line.kind, []).append(line.text.strip())
    # asm_line numbers stay sequential and 1-based.
    assert [ln.asm_line for ln in parsed.lines] == list(range(1, len(parsed.lines) + 1))
    return by_kind["label"], by_kind["instruction"], by_kind["data"]


# --- #169: comment markers ---------------------------------------------------------------


def test_aarch64_hash_immediates_are_preserved() -> None:
    labels, instrs, data = _parse("linux_elf_aarch64/gas_aarch64_immediates.s", "arm_immediates.c")
    assert "ldr\tw8, [x0, #8]" in instrs
    assert "add\tw0, w8, #42" in instrs
    assert "ldrsw\tx9, [x8, w0, uxtw #2]" in instrs
    assert '.asciz\t"one # hash"' in data
    assert '.asciz\t"two; semi"' in data
    assert '.asciz\t"four // slash"' in data
    assert "load_field:" in labels and "describe:" in labels


def test_arm32_at_comments_are_stripped_and_immediates_kept() -> None:
    labels, instrs, data = _parse("linux_elf_arm32/gas_arm32.s", "arm_immediates.c")
    assert "ldr\tr0, [r0, #8]" in instrs
    assert "add\tr0, r0, #42" in instrs
    assert "ldr\tr0, [r1, r0, lsl #2]" in instrs
    assert not any("@" in text for text in instrs)
    assert '.asciz\t"three @ at"' in data
    assert ".LCPI1_0:" in labels


def test_x86_semicolon_is_a_statement_separator_not_a_comment() -> None:
    _labels, instrs, _data = _parse("linux_elf_x86_64/gas_x86_rep_prefix.s", "x86_rep_prefix.c")
    assert "rep; movsb" in instrs
    assert "lock; cmpxchgl %edx, (%rdi)" in instrs
    assert "rep" not in instrs and "lock" not in instrs


@pytest.mark.parametrize(
    ("text", "macho", "expected"),
    [
        ("\t.syntax unified\n\tmov r0, #1 @ c\n", False, ("@",)),
        ("\t.text\n\tadd w0, w0, #1 // c\n", False, ("//",)),
        ("\t.build_version macos, 14, 0\n; %bb.0:\n\tmov w0, #0 ; =0x0\n", True, (";",)),
        ("\tmovl $1, %eax # c\n\trep; movsb\n", False, ("#",)),
        ('\t.asciz "a // b"\n\tmovl $1, %eax # c\n', False, ("#",)),
    ],
)
def test_detect_comment_markers(text: str, macho: bool, expected: tuple[str, ...]) -> None:
    assert _detect_comment_markers(text, is_macho=macho) == expected


# --- #170: Mach-O ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "str_label"),
    [("macho_switch_x86_64.s", "L_.str"), ("macho_switch_arm64.s", "l_.str")],
)
def test_macho_keeps_string_data_and_hides_internal_labels(fixture: str, str_label: str) -> None:
    labels, _instrs, data = _parse(f"macos_macho/{fixture}", "macho_switch.cpp")
    assert f"{str_label}:" in labels and f"{str_label}.1:" in labels
    assert '.asciz\t"positive"' in data
    assert '.asciz\t"non-positive"' in data
    assert not any(lbl.startswith(("Ltmp", "Lfunc_", "Lset", "Ldebug", "Lsec")) for lbl in labels)
    # Nothing from __DWARF / __compact_unwind leaks through.
    assert not any("DW_" in d or "Lset" in d or "Lfunc" in d for d in data)


def test_macho_jump_table_and_its_targets_are_kept() -> None:
    labels, instrs, data = _parse("macos_macho/macho_switch_x86_64.s", "macho_switch.cpp")
    assert "LJTI1_0:" in labels
    assert "leaq\tLJTI1_0(%rip), %rcx" in instrs
    assert data.count(".long\tL1_0_set_3") == 1
    # Case blocks referenced only through `.set Lx, LBBy-LJTI` stay visible.
    for case in ("LBB1_3:", "LBB1_4:", "LBB1_5:", "LBB1_6:", "LBB1_7:"):
        assert case in labels


def test_section_stack_push_pop_previous() -> None:
    raw = "\n".join(
        [
            "\t.text",
            "f:",
            "\tnop",
            "\t.pushsection .debug_info",
            "\t.long 1",
            "\tbogus_debug_insn",
            "\t.popsection",
            "\tret",
            "\t.section __DWARF,__debug_line,regular,debug",
            "\tdwarf_insn",
            "\t.previous",
            "\tmov1",
            "\t.section __LD,__compact_unwind,regular,debug",
            "\tunwind_insn",
            "\t.section __TEXT,__text,regular,pure_instructions",
            "\tmov2",
        ]
    )
    parsed = parse_gas_assembly(raw, demangle=False)
    texts = [ln.text.strip() for ln in parsed.lines]
    assert texts == ["f:", "nop", "ret", "mov1", "mov2"]


def test_elf_partial_macho_snippet_labels_still_recognised() -> None:
    raw = '\t.text\nf:\n\tleaq\tL_.str(%rip), %rax\nLtmp0:\n\tret\nL_.str:\n\t.asciz\t"x"\n'
    parsed = parse_gas_assembly(raw, demangle=False)
    texts = [ln.text.strip() for ln in parsed.lines]
    assert texts == ["f:", "leaq\tL_.str(%rip), %rax", "ret", "L_.str:", '.asciz\t"x"']


def test_rustc_stdin_anon_is_primary_even_after_inlined_core_file() -> None:
    # Mach-O rustc output declares inlined libcore as ``.file 1`` and the stdin crate
    # root ``<anon>`` as ``.file 2``; the crate root must still be the primary file.
    raw = (FIXTURES_DIR / "rust" / "square_macos_aarch64.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(raw, source_path="square.rs")
    assert parsed.files[0] == "<anon>"
    assert 4 in parsed.mappings.source_to_asm
    assert 2262 not in parsed.mappings.source_to_asm
