"""Unit tests for LuaJIT bytecode parser, adapter & FlagPolicy (#302)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from vice_core.adapters import luajit as luajit_mod
from vice_core.adapters.luajit import LuaJitAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.luajit import parse_luajit_bytecode
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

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


def test_parse_luajit_resets_source_line_and_supports_long_pc() -> None:
    raw = (
        "-- BYTECODE -- a.lua:1-5\n"
        "0001 [3] ADDVV    2   0   1\n"
        "-- BYTECODE -- a.lua:6-10\n"
        "10000    RET1     0   2\n"
    )
    parsed = parse_luajit_bytecode(raw, primary_file="a.lua")
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(insns) == 2
    assert insns[0].source_line == 3
    assert insns[1].source_line is None
    assert insns[1].text.startswith("  10000  RET1")


def test_luajit_registry_routing_and_aliases() -> None:
    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias in ("luajit", "lua"):
        adapter = reg.get(alias)
        assert adapter is not None and adapter.id == "luajit"
    # Confirm auto-routing resolves .lua when luajit is reported available.
    lj = reg.get("luajit")
    assert lj is not None and "lua" in lj.languages


def test_luajit_execute_forwards_project_args(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[CommandSpec] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        max_output_bytes: int,
        cancel_event: object = None,
    ) -> RunResult:
        captured.append(spec)
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(luajit_mod, "run_command_spec", _fake_run)
    adapter = LuaJitAdapter(executable_override="/usr/bin/luajit")
    req = CompileRequest(
        source_text="return 1\n",
        source_path="one.lua",
        compiler_id="luajit",
        extra_args=("-O2",),
    )
    spec = adapter.build_command(req, project_args=("-joff",))
    adapter.execute(req, spec)
    assert len(captured) == 1
    argv = captured[0].argv
    bl_idx = argv.index("-bl")
    dd_idx = argv.index("--")
    assert argv[bl_idx + 1 : dd_idx] == ("-joff", "-O2")


def test_luajit_flag_policy_blocks_exec_flags() -> None:
    pol = LuaJitAdapter().flag_policy()
    for bad in (["-e", "os.execute('id')"], ["-l", "evil"], ["-b", "out.bc"], ["-bl"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)
    check_args(["-O2", "-joff"], pol)


@pytest.mark.skipif(shutil.which("luajit") is None, reason="luajit not installed")
def test_luajit_live() -> None:
    adapter = LuaJitAdapter()
    req = CompileRequest(
        source_text="local function add(a, b)\n  return a + b\nend\nreturn add\n",
        source_path="add.lua",
        compiler_id="luajit",
        timeout_ms=60_000,
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
