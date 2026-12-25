"""Unit & live side-effect-safety tests for Node/V8 Ignition bytecode adapter (#301)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from vice_core.adapters.node_v8 import NodeV8Adapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.v8_bytecode import parse_v8_bytecode
from vice_core.schema import CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "v8_bytecode" / "sample.txt"


def test_parse_v8_bytecode_fixture() -> None:
    src = "function add(a, b) {\n  return a + b;\n}\n"
    raw = FX.read_text(encoding="utf-8")
    parsed = parse_v8_bytecode(raw, primary_file="add.js", source_text=src)
    assert parsed.files == ("add.js",)
    labels = [ln for ln in parsed.lines if ln.kind == "label"]
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert labels and labels[0].text == "add:"
    assert len(insns) == 3
    assert "Ldar a1" in insns[0].text
    assert "Add a0, [0]" in insns[1].text
    assert insns[0].source_line == 1
    assert insns[2].source_line == 2


def test_node_v8_flag_policy_blocks_exec_flags() -> None:
    adapter = NodeV8Adapter()
    pol = adapter.flag_policy()
    for bad in (["-e", "1"], ["--eval=1"], ["-r", "fs"], ["--import", "x"], ["-p", "1"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)
    check_args(["--print-bytecode-filter=add"], pol)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_node_v8_live_never_executes_top_level_side_effects(tmp_path: Path) -> None:
    marker = tmp_path / "pwned.txt"
    src = (
        "function mul(a, b) {\n"
        "  return a * b;\n"
        "}\n"
        f'require("fs").writeFileSync({str(marker)!r}, "boom");\n'
        'throw new Error("MUST_NOT_RUN");\n'
    )
    adapter = NodeV8Adapter()
    req = CompileRequest(source_text=src, source_path="mul.js", compiler_id="node-v8")
    spec = adapter.build_command(req)
    res = adapter.execute(req, spec)
    assert res.exit_code == 0, res.stderr
    assert not marker.exists(), "Top-level JS MUST NOT execute during bytecode inspection!"
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "label" and ln.text == "mul:" for ln in parsed.lines)
    assert any("Mul" in ln.text for ln in parsed.lines)
