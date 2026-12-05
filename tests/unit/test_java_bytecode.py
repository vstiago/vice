"""Unit tests for pure javap bytecode parser and javac diagnostics."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.diagnostics import parse_diagnostics
from vice_core.parsers.javap import parse_javap_bytecode

FIXTURES_JAVA = Path(__file__).resolve().parents[1] / "fixtures" / "java"


def test_parse_javap_golden_fixture_and_linenumber_table() -> None:
    raw = (FIXTURES_JAVA / "MathDemo.javap.txt").read_text(encoding="utf-8")
    parsed = parse_javap_bytecode(raw)

    assert parsed.files == ("MathDemo.java",)
    labels = [line.text for line in parsed.lines if line.kind == "label"]
    assert "public class MathDemo:" in labels
    assert "public static int square(int):" in labels
    assert "public static int sumLoop(int):" in labels

    # Exact instruction count: 3 (ctor) + 4 (square) + 15 (sumLoop) = 22
    assert parsed.instruction_count == 22

    # Verify LineNumberTable back-patching onto exact bytecode offsets
    square_imul = [
        line for line in parsed.lines if "imul" in line.text and line.kind == "instruction"
    ]
    assert len(square_imul) == 1
    assert square_imul[0].source_line == 3

    loop_iadd = [
        line for line in parsed.lines if "iadd" in line.text and line.kind == "instruction"
    ]
    assert len(loop_iadd) == 1
    assert loop_iadd[0].source_line == 9

    loop_iinc = [
        line for line in parsed.lines if "iinc" in line.text and line.kind == "instruction"
    ]
    assert len(loop_iinc) == 1
    assert loop_iinc[0].source_line == 8

    loop_ret = [
        line for line in parsed.lines if "20: ireturn" in line.text and line.kind == "instruction"
    ]
    assert len(loop_ret) == 1
    assert loop_ret[0].source_line == 11

    # LocalVariableTable rows must not leak as instructions
    assert not any("Signature" in line.text for line in parsed.lines)
    assert 3 in parsed.mappings.source_to_asm
    assert 8 in parsed.mappings.source_to_asm
    assert 9 in parsed.mappings.source_to_asm
    assert 11 in parsed.mappings.source_to_asm


def test_parse_javac_error_and_warning_diagnostics_fixture() -> None:
    stderr = (FIXTURES_JAVA / "javac_error.stderr.txt").read_text(encoding="utf-8")
    diags = parse_diagnostics(stderr)
    assert len(diags) == 2
    assert diags[0].file == "MathDemo.java"
    assert diags[0].line == 3
    assert diags[0].severity == "error"
    assert "expected" in diags[0].message
    assert diags[1].line == 6
    assert diags[1].severity == "warning"
