"""Regression tests for line-0 parser guards, AMDGPU demangling, preprocess GCC flag, and CLI explain."""

from __future__ import annotations

import json

import pytest

from vice_core.adapters.preprocess import PreprocessAdapter, parse_preprocessed_output
from vice_core.cli import main as cli_main
from vice_core.parsers import amdgpu as amdgpu_parser
from vice_core.parsers.luajit import parse_luajit_bytecode
from vice_core.parsers.spirv import parse_spirv_disassembly
from vice_core.schema import CompileRequest


def test_amdgpu_line0_maps_to_none_and_resumes() -> None:
    asm = '.file 1 "kernel.hip"\n.loc 1 0 0\n  s_waitcnt vmcnt(0)\n.loc 1 7 3\n  s_endpgm\n'
    parsed = amdgpu_parser.parse_amdgpu_assembly(asm, primary_file="kernel.hip")
    assert len(parsed.lines) == 2
    assert parsed.lines[0].source_file_id is None
    assert parsed.lines[0].source_line is None
    assert parsed.lines[0].source_col is None
    assert parsed.lines[1].source_file_id == 0
    assert parsed.lines[1].source_line == 7
    assert parsed.lines[1].source_col == 3


def test_spirv_line0_maps_to_none_and_resumes() -> None:
    spv = (
        '%1 = OpString "shader.comp"\n'
        "OpLine %1 0 0\n"
        "%2 = OpLoad %float %ptr\n"
        "OpLine %1 12 4\n"
        "OpReturn\n"
    )
    parsed = parse_spirv_disassembly(spv, primary_file="shader.comp")
    assert len(parsed.lines) == 2
    assert parsed.lines[0].source_file_id is None
    assert parsed.lines[0].source_line is None
    assert parsed.lines[0].source_col is None
    assert parsed.lines[1].source_file_id == 0
    assert parsed.lines[1].source_line == 12
    assert parsed.lines[1].source_col == 4


def test_luajit_line0_maps_to_none_and_resumes() -> None:
    bc = "-- BYTECODE -- test.lua:0-5\n0001 [0] KSHORT 0 1\n0002 [4] RET1 0 2\n"
    parsed = parse_luajit_bytecode(bc, primary_file="test.lua")
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(insns) == 2
    assert insns[0].source_file_id is None
    assert insns[0].source_line is None
    assert insns[1].source_file_id == 0
    assert insns[1].source_line == 4


def test_preprocess_line0_maps_to_none_and_resumes() -> None:
    raw = '# 0 "<stdin>"\nint a = 1;\n# 5 "<stdin>"\nint b = 2;\n'
    parsed = parse_preprocessed_output(raw, primary_file="<stdin>")
    assert len(parsed.lines) == 2
    assert parsed.lines[0].source_file_id is None
    assert parsed.lines[0].source_line is None
    assert parsed.lines[1].source_file_id == 0
    assert parsed.lines[1].source_line == 5


def test_amdgpu_falls_back_to_default_demangler(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeDemangler:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def demangle_many(self, symbols: list[str]) -> dict[str, str]:
            self.calls.append(list(symbols))
            return {sym: "ns::kernel(float*)" for sym in symbols}

    fake = _FakeDemangler()
    monkeypatch.setattr(amdgpu_parser, "get_default_demangler", lambda: fake)
    asm = "_ZN2ns6kernelEPf:\n  s_endpgm\n"
    parsed = amdgpu_parser.parse_amdgpu_assembly(asm, demangle=True, demangler=None)
    assert fake.calls == [["_ZN2ns6kernelEPf"]]
    assert parsed.lines[0].text == "ns::kernel(float*):"


@pytest.mark.parametrize(
    ("exe", "probed_version", "expected_flag", "unexpected_flag"),
    [
        ("/nonexistent/g++", "", "-fdiagnostics-color=never", "-fno-color-diagnostics"),
        ("/nonexistent/clang++", "", "-fno-color-diagnostics", "-fdiagnostics-color=never"),
        (
            "/nonexistent/cc",
            "gcc (GCC) 13.2.0",
            "-fdiagnostics-color=never",
            "-fno-color-diagnostics",
        ),
        (
            "/nonexistent/cc",
            "clang version 18.1.0",
            "-fno-color-diagnostics",
            "-fdiagnostics-color=never",
        ),
    ],
)
def test_preprocess_no_color_flag_matches_driver(
    monkeypatch: pytest.MonkeyPatch,
    exe: str,
    probed_version: str,
    expected_flag: str,
    unexpected_flag: str,
) -> None:
    adapter = PreprocessAdapter(executable_override=exe)
    monkeypatch.setattr(adapter, "_resolve_driver", lambda _lang: exe)
    monkeypatch.setattr(adapter, "_get_version_and_target", lambda _exe: (probed_version, ""))
    spec = adapter.build_command(CompileRequest(source_text="int x;\n", compiler_id="preprocess"))
    assert expected_flag in spec.argv
    assert unexpected_flag not in spec.argv


@pytest.mark.parametrize(
    ("arch", "mnemonic"),
    [
        ("amdgpu", "s_waitcnt"),
        ("spirv", "OpFAdd"),
    ],
)
def test_cli_explain_accepts_amdgpu_and_spirv_arch(
    capsys: pytest.CaptureFixture[str],
    arch: str,
    mnemonic: str,
) -> None:
    rc = cli_main(["explain", "--arch", arch, "--format", "json", mnemonic])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["found"] is True
    assert payload["arch"] == arch
