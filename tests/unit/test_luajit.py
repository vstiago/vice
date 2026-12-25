"""Unit tests for LuaJIT bytecode parser, adapter & FlagPolicy (#302)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from vice_core.adapters.luajit import LuaJitAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.luajit import parse_luajit_bytecode
from vice_core.schema import CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "luajit" / "sample.txt"


def test_parse_luajit_fixture() -> None:
    parsed = parse_luajit_bytecode(FX.read_text(encoding="utf-8"), primary_file="math.lua")
    assert parsed.files == ("math.lua",)
    labels = [ln for ln in parsed.lines if ln.kind == "label"]
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(labels) == 2
    assert len(insns) == 4
    assert insns[0].source_line is None and "ADDVV" in insns[0].text
    assert insns[1].source_line == 2 and "RET1" in insns[1].text
    assert insns[2].source_line == 1 and "FNEW" in insns[2].text


def test_luajit_flag_policy_blocks_exec_flags() -> None:
    pol = LuaJitAdapter().flag_policy()
    for bad in (["-e", "os.execute('id')"], ["-l", "evil"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)


@pytest.mark.skipif(shutil.which("luajit") is None, reason="luajit not installed")
def test_luajit_live() -> None:
    adapter = LuaJitAdapter()
    req = CompileRequest(
        source_text="local function add(a, b)\n  return a + b\nend\nreturn add\n",
        source_path="add.lua",
        compiler_id="luajit",
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
