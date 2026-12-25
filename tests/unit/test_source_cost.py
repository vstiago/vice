"""Unit tests for vice_core.source_cost (pure per-source-line cost aggregation)."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.gas import parse_gas_assembly
from vice_core.parsers.llvm_mca import McaInstructionMetric, parse_llvm_mca_metrics
from vice_core.parsers.ptx import parse_ptx_assembly
from vice_core.schema import AsmLine, CompilationResult, CompilerInfo
from vice_core.source_cost import (
    _bucket_heat,
    aggregate_asm_lines,
    compute_source_cost,
    format_source_cost_markdown,
    format_source_cost_text,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
_DUMMY_COMP = CompilerInfo(id="clang", executable="clang")


def test_x86_64_fixture_with_inlined_attribution() -> None:
    raw = (FIXTURES / "linux_elf_x86_64" / "with_include_dwarf5_O2.s").read_text(encoding="utf-8")
    parsed = parse_gas_assembly(raw, source_path="main.cpp")
    res = CompilationResult(ok=True, compiler=_DUMMY_COMP, files=parsed.files, lines=parsed.lines)
    report = compute_source_cost(res)
    assert report.ok
    assert report.total_instructions > 0
    assert report.lines
    assert report.to_dict()["total_instructions"] == report.total_instructions
    # Header/inlined file_id > 0 entries exist in with_include_dwarf5_O2.s.
    fids = {item.file_id for item in report.lines}
    assert 0 in fids
    primary_only = compute_source_cost(res, file_id=0)
    assert all(item.file_id == 0 for item in primary_only.lines)
    assert primary_only.lines
    assert any(item.heat in ("cool", "warm", "hot") for item in primary_only.lines)


def test_arm64_and_ptx_fixtures() -> None:
    arm_raw = (FIXTURES / "linux_elf_aarch64" / "math_cpp_O2.s").read_text(encoding="utf-8")
    arm_parsed = parse_gas_assembly(arm_raw, source_path="math.cpp")
    arm_report = aggregate_asm_lines(arm_parsed.lines, files=arm_parsed.files)
    assert arm_report.ok and arm_report.total_instructions > 0 and arm_report.lines

    ptx_raw = (FIXTURES / "cuda" / "saxpy.ptx").read_text(encoding="utf-8")
    ptx_parsed = parse_ptx_assembly(ptx_raw, source_path="saxpy.cu")
    ptx_report = aggregate_asm_lines(ptx_parsed.lines, files=ptx_parsed.files)
    assert ptx_report.ok and ptx_report.total_instructions > 0 and ptx_report.lines


def test_mca_bytes_inlined_and_label_reset() -> None:
    lines = (
        AsmLine(1, "foo:", "label"),
        AsmLine(2, "  401000: 55 48 89 e5  push rbp", "instruction", 0, 1),
        AsmLine(3, "  401004: d503201f  nop", "instruction", 0, 2),
        AsmLine(4, "  imul rax, rbx", "instruction", 1, 10),  # attributed to primary line 2
        AsmLine(5, "  # comment", "comment", 0, 2),
        AsmLine(6, "  mov eax, 1", "instruction", None, None),  # counted in totals only
        AsmLine(7, "bar:", "label"),  # resets last_primary_line
        AsmLine(8, "  add eax, 1", "instruction", 1, 20),  # inlinee only, no callsite
    )
    mca = (
        McaInstructionMetric(2, 1, 1, 0.5, "push rbp", "cool"),
        McaInstructionMetric(3, 1, 1, 0.25, "nop", "cool"),
        McaInstructionMetric(4, 1, 3, 1.0, "imul rax, rbx", "warm"),
        McaInstructionMetric(8, 1, 10, 2.0, "add eax, 1", "hot"),
    )
    report = aggregate_asm_lines(
        lines,
        files=("main.cpp", "helper.h"),
        mca_metrics=mca,
    )
    assert report.has_bytes and report.has_mca
    assert report.total_instructions == 5
    assert report.total_bytes == 8  # 4 bytes (x86 hex) + 4 bytes (word)
    assert report.total_mca_latency == 15
    by_key = {(r.file_id, r.line): r for r in report.lines}
    assert by_key[(0, 1)].badge == "[1 insn · 4B · 1c]"
    assert by_key[(0, 2)].instruction_count == 2  # own + inlined
    assert by_key[(0, 2)].inlined_instruction_count == 1
    assert by_key[(0, 2)].mca_latency == 4
    assert by_key[(0, 2)].badge == "[2 insns · 4B · 4c · +1 inl]"
    assert by_key[(1, 10)].instruction_count == 1
    assert by_key[(1, 20)].heat == "hot"
    assert by_key[(0, 1)].heat == "cool"

    # Explicit byte_counts override text inference.
    override = aggregate_asm_lines(lines, files=("main.cpp", "helper.h"), byte_counts={2: 12})
    assert override.total_bytes == 12


def test_real_mca_fixture_join() -> None:
    mca_raw = (FIXTURES / "llvm_mca" / "math_cpp_O2.mca.txt").read_text(encoding="utf-8")
    metrics = parse_llvm_mca_metrics(mca_raw)
    assert metrics
    lines = tuple(
        AsmLine(m.asm_line, m.instruction, "instruction", 0, (i % 3) + 1)
        for i, m in enumerate(metrics)
    )
    report = aggregate_asm_lines(lines, files=("math.cpp",), mca_metrics=metrics)
    assert report.has_mca and report.total_mca_latency > 0


def test_bucket_edge_cases_and_formatters() -> None:
    assert _bucket_heat([]) == []
    assert _bucket_heat([3.0, 3.0]) == ["cool", "cool"]
    assert _bucket_heat([1.0, 2.0, 3.0, 10.0]) == ["cool", "warm", "warm", "hot"]

    err_report = compute_source_cost(
        CompilationResult.failure(compiler=_DUMMY_COMP, error_kind="compile_error")
    )
    assert not err_report.ok and err_report.error == "compile_error"
    assert "error: compile_error" in format_source_cost_text(err_report)
    assert "**Error:** compile_error" in format_source_cost_markdown(err_report)

    ok_lines = (
        AsmLine(1, "  nop", "instruction", 0, 1),
        AsmLine(2, "  nop", "instruction", 0, 2),
        AsmLine(3, "  nop", "instruction", 0, 2),
    )
    plain = aggregate_asm_lines(ok_lines, files=())
    txt = format_source_cost_text(plain)
    assert "total: 3 insns" in txt and "line 2" in txt
    md = format_source_cost_markdown(plain)
    assert "| File | Line | Heat | Insns | Inlined |" in md and "file#0" in md

    rich = aggregate_asm_lines(
        ok_lines,
        files=("a.c",),
        byte_counts={1: 1, 2: 2, 3: 3},
        mca_metrics=(McaInstructionMetric(2, 1, 4, 1.0, "nop", "warm"),),
    )
    assert "B" in format_source_cost_text(rich) and "c" in format_source_cost_text(rich)
    rich_md = format_source_cost_markdown(rich)
    assert "| Bytes | Cycles |" in rich_md
