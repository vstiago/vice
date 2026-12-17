"""MSVC MASM listing parser: CONST/_DATA data and exact noise-directive matching (#171)."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.masm import parse_masm_assembly

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "msvc" / "strings_const_O2.cod"


def _parse(**kwargs: bool) -> list[tuple[str, str, int | None]]:
    raw = FIXTURE.read_text(encoding="utf-8")
    parsed = parse_masm_assembly(raw, source_path="strings.cpp", demangle=False, **kwargs)
    assert parsed.files == ("C:/proj/strings.cpp",)
    assert [ln.asm_line for ln in parsed.lines] == list(range(1, len(parsed.lines) + 1))
    return [(ln.kind, ln.text.strip(), ln.source_line) for ln in parsed.lines]


def test_referenced_string_literals_are_kept_with_their_data() -> None:
    rows = _parse()
    texts = [t for _k, t, _l in rows]
    hello = texts.index("??_C@_05CJBACGMB@hello@:")
    assert rows[hello + 1] == ("data", "DB 'hello', 00H", None)
    long_lbl = texts.index("??_C@_0BC@KLMNOPQR@a?5long?5string?5literal@:")
    assert rows[long_lbl + 1][:2] == ("data", "DB 'a long string lit'")
    assert rows[long_lbl + 2][:2] == ("data", "DB\t'eral', 00H")


def test_unreferenced_string_literals_and_metadata_are_dropped() -> None:
    texts = [t for _k, t, _l in _parse()]
    assert not any("unused" in t for t in texts)
    assert not any("pdata" in t or "imagerel" in t for t in texts)
    assert not any(t.startswith(("PUBLIC", "EXTRN", "INCLUDELIB", "include")) for t in texts)
    assert "END" not in texts
    assert "$LN5:" not in texts


def test_symbols_starting_with_end_are_not_treated_as_the_end_directive() -> None:
    rows = _parse()
    texts = [t for _k, t, _l in rows]
    assert "ENDLOOP:" in texts
    assert "jle\t SHORT ENDLOOP" in texts
    assert "ENDMARK:" in texts
    assert rows[texts.index("ENDMARK:") + 1][:2] == ("data", "DD\t07H")


def test_instructions_keep_source_lines() -> None:
    rows = _parse()
    instrs = [(t, ln) for k, t, ln in rows if k == "instruction"]
    assert ("lea\t rax, OFFSET FLAT:??_C@_05CJBACGMB@hello@", 5) in instrs
    assert ("ret\t 0", 7) in instrs


def test_unused_label_filter_disabled_keeps_unreferenced_literal() -> None:
    texts = [t for _k, t, _l in _parse(filter_unused_labels=False)]
    assert "??_C@_06DMGDHPLO@unused@:" in texts
    assert "DB 'unused', 00H" in texts


def test_interleaved_source_line_markers() -> None:
    """Real MSVC /FAcs emits '; <N>   : <source>' instead of '; Line <N>'."""
    cod = (
        "_TEXT\tSEGMENT\n"
        "?square@vice_demo@@YAHH@Z PROC\n"
        "; File C:\\proj\\square.cpp\n"
        "; 2    : int square(int x) {\n"
        "  00000\t89 4c 24 08\t mov\t DWORD PTR [rsp+8], ecx\n"
        "; 3    :     return x * x;\n"
        "  00004\t0f af c1\t imul\t eax, ecx\n"
        "; 4    : }\n"
        "  00007\tc3\t\t ret\t 0\n"
        "?square@vice_demo@@YAHH@Z ENDP\n"
        "_TEXT\tENDS\n"
        "END\n"
    )
    parsed = parse_masm_assembly(cod, source_path="square.cpp", demangle=False)
    assert 2 in parsed.mappings.source_to_asm
    assert 3 in parsed.mappings.source_to_asm
    assert 4 in parsed.mappings.source_to_asm
