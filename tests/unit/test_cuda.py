"""Unit tests for CUDA PTX/SASS parsers, ptxas -v metrics, and CUDA adapters."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.ptx import parse_ptx_assembly, parse_ptxas_info

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "cuda"


def test_parse_ptx_golden_fixture() -> None:
    raw = (FIXTURES_DIR / "saxpy.ptx").read_text(encoding="utf-8")
    parsed = parse_ptx_assembly(raw, source_path="saxpy.cu", demangle=False)

    assert parsed.files == ("/proj/saxpy.cu",)
    assert parsed.instruction_count == 20
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "_Z5saxpyifPKfPf:" in labels
    # Referenced branch target kept; unreferenced $L__BB0_1 dropped.
    assert "$L__BB0_2:" in labels
    assert "$L__BB0_1:" not in labels
    # Debug section and boilerplate directives stripped.
    assert not any(".version" in ln.text or "0x00000001" in ln.text for ln in parsed.lines)
    # Predicated branch and FMA instruction preserved with source lines.
    assert any("@%p1 bra" in ln.text for ln in parsed.lines)
    assert any("fma.rn.f32" in ln.text for ln in parsed.lines)
    assert 3 in parsed.mappings.source_to_asm
    assert 4 in parsed.mappings.source_to_asm
    assert 5 in parsed.mappings.source_to_asm
    assert 6 in parsed.mappings.source_to_asm


def test_parse_ptx_keeps_directives_and_unused_labels_when_requested() -> None:
    raw = (FIXTURES_DIR / "saxpy.ptx").read_text(encoding="utf-8")
    parsed = parse_ptx_assembly(
        raw,
        source_path="saxpy.cu",
        demangle=False,
        filter_directives=False,
        filter_unused_labels=False,
    )
    texts = [ln.text for ln in parsed.lines]
    assert "$L__BB0_1:" in texts
    assert any(".version 8.4" in t for t in texts)
    assert any(".reg .f32" in t for t in texts)


def test_parse_ptxas_info_notes_and_spill_warnings() -> None:
    stderr = (
        "ptxas info    : 0 bytes gmem\n"
        "ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'\n"
        "ptxas info    : Function properties for _Z5saxpyifPKfPf\n"
        "    0 bytes stack frame, 0 bytes spill stores, 0 bytes spill loads\n"
        "ptxas info    : Used 16 registers, 384 bytes cmem[0], 1024 bytes smem\n"
        "ptxas info    : Compiling entry function '_Z5heavyPf' for 'sm_80'\n"
        "ptxas info    : Function properties for _Z5heavyPf\n"
        "    32 bytes stack frame, 16 bytes spill stores, 16 bytes spill loads\n"
        "ptxas info    : Used 64 registers, 128 bytes lmem, 384 bytes cmem[0]\n"
    )
    diags = parse_ptxas_info(stderr, source_path="saxpy.cu", demangle=False)
    assert len(diags) == 3
    # Clean saxpy kernel -> note with register + smem count
    assert diags[0].severity == "note"
    assert "16 registers" in diags[0].message
    assert "1024 B smem" in diags[0].message
    assert "[sm_80]" in diags[0].message
    # Heavy kernel -> warning for stack frame/spills AND warning for lmem > 0
    assert diags[1].severity == "warning"
    assert "register spill" in diags[1].message
    assert "32 B stack frame" in diags[1].message
    assert diags[2].severity == "warning"
    assert "128 B lmem" in diags[2].message
