"""Unit tests for profile sample mapping & heat bucketing (#282)."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.debug_lines import parse_dwarfdump_debug_line
from vice_core.parsers.profile import parse_perf_script, parse_profile_csv
from vice_core.profile import format_profile_markdown, format_profile_text, map_profile_samples
from vice_core.schema import AsmLine

PROFILE_FX = Path(__file__).resolve().parents[1] / "fixtures" / "profile"
DEBUG_FX = Path(__file__).resolve().parents[1] / "fixtures" / "debug_lines"


def test_map_samples_by_symbol_offset_and_debug_lines() -> None:
    prof = parse_perf_script((PROFILE_FX / "perf_script.txt").read_text(encoding="utf-8"))
    asm = (
        AsmLine(1, "compute:", "label"),
        AsmLine(2, "  401000: 55       push rbp", "instruction", 0, 10),
        AsmLine(3, "  401004: 0f af c7 imul eax, edi", "instruction", 0, 11),
        AsmLine(4, "  401007: 83 c0 01 add eax, 1", "instruction", 0, 12),
        AsmLine(5, "  40100a: c3       ret", "instruction", 0, 13),
    )
    report = map_profile_samples(prof, asm_lines=asm, files=("/src/app/math.cpp",))
    assert report.ok is True
    assert report.total_samples == 1050.0
    assert report.hotspots[0].symbol == "compute"
    assert report.hotspots[0].asm_line == 3
    assert report.hotspots[0].line == 11
    assert report.hotspots[0].heat == "hot"
    assert report.hotspots[0].badge == "[47.6%]"

    asm_by_line = {ln.line: ln for ln in report.asm_lines}
    assert asm_by_line[3].heat == "hot"
    assert round(asm_by_line[3].pct, 1) == 47.6

    # DebugLineTable fallback maps address-only samples.
    dbg = parse_dwarfdump_debug_line((DEBUG_FX / "elf_dwarf5.dwarfdump.txt").read_text("utf-8"))
    csv_prof = parse_profile_csv("symbol,offset,samples,address\ncompute,,800,0x100c\n")
    dbg_report = map_profile_samples(csv_prof, debug_lines=dbg)
    assert dbg_report.source_lines[0].file == "/src/app/helper.h"
    assert dbg_report.source_lines[0].line == 4

    txt = format_profile_text(report)
    assert "compute" in txt and "47.6%" in txt
    md = format_profile_markdown(report)
    assert "| `compute` |" in md and "| Symbol |" in md
