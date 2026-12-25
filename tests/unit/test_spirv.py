"""Unit tests for SPIR-V parser, adapter, FlagPolicy & registry aliases (#306)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from vice_core.adapters import spirv as spirv_mod
from vice_core.adapters.spirv import SpirvAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.spirv import parse_spirv_disassembly
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "spirv" / "sample.spvasm"


def test_parse_spirv_fixture() -> None:
    parsed = parse_spirv_disassembly(FX.read_text(encoding="utf-8"), primary_file="saxpy.comp")
    assert parsed.files == ("saxpy.comp",)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "%main:" in labels
    assert "%5:" in labels
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    fadd = next(ln for ln in insns if "OpFAdd" in ln.text)
    assert fadd.source_line == 5 and fadd.source_file_id == 0
    ret = next(ln for ln in insns if "OpReturn" in ln.text)
    assert ret.source_line is None


def test_spirv_build_command_and_policy() -> None:
    adapter = SpirvAdapter(
        frontend_override="/usr/bin/glslangValidator",
        disassembler_override="/usr/bin/spirv-dis",
    )
    req = CompileRequest(source_text="void main() {}", source_path="k.comp")
    spec = adapter.build_command(req, project_args=("-Od", "--target-env=vulkan1.2"))
    assert "-V" in spec.argv and "-g" in spec.argv
    assert "-S" in spec.argv and "comp" in spec.argv
    assert "-Od" in spec.argv and "--target-env=vulkan1.2" in spec.argv

    pol = adapter.flag_policy()
    check_args(["-V", "-g", "-Od", "-S", "comp", "--target-env=vulkan1.3", "-D", "X=1"], pol)
    for bad in (["-o", "evil.spv"], ["-Fo", "evil.spv"], ["@args.rsp"], ["-fplugin=x.so"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)


def test_spirv_execute_forwards_project_args(monkeypatch: pytest.MonkeyPatch) -> None:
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
        if "-o" in spec.argv:
            spv = Path(spec.argv[spec.argv.index("-o") + 1])
            spv.write_bytes(b"fake")
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(spirv_mod, "run_command_spec", _fake_run)
    adapter = SpirvAdapter(
        frontend_override="/usr/bin/glslangValidator",
        disassembler_override="/usr/bin/spirv-dis",
    )
    req = CompileRequest(source_text="void main() {}", source_path="k.comp", extra_args=("-Od",))
    spec = adapter.build_command(req, project_args=("--target-env=vulkan1.2",))
    res = adapter.execute(req, spec)
    assert res.exit_code == 0
    assert len(captured) == 2
    assert "--target-env=vulkan1.2" in captured[0].argv
    assert "-Od" in captured[0].argv
    assert captured[1].argv[0] == "/usr/bin/spirv-dis"


def test_parse_spirv_edge_cases() -> None:
    raw = (
        '%9 = OpString "frag.glsl"\n'
        "OpSource GLSL 450 %9\n"
        "%main = OpFunction %void None %ft\n"
        "%entry = OpLabel\n"
        "OpLine %unknown 99 0\n"
        "%1 = OpLoad %float %a\n"
        "OpLine %9 12 3\n"
        "%2 = OpFAdd %float %1 %1\n"
        "OpNoLine\n"
        "OpReturn\n"
        "OpFunctionEnd\n"
    )
    parsed = parse_spirv_disassembly(raw, primary_file="frag.glsl")
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    load = next(ln for ln in insns if "OpLoad" in ln.text)
    assert load.source_line is None
    fadd = next(ln for ln in insns if "OpFAdd" in ln.text)
    assert fadd.source_line == 12 and fadd.source_col == 3
    ret = next(ln for ln in insns if "OpReturn" in ln.text)
    assert ret.source_line is None


def test_spirv_execute_preserves_stage_and_profile_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        for flag in ("-o", "-Fo"):
            if flag in spec.argv:
                Path(spec.argv[spec.argv.index(flag) + 1]).write_bytes(b"spv")
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(spirv_mod, "run_command_spec", _fake_run)

    # glslangValidator preserves -S frag
    gl = SpirvAdapter(
        frontend_override="/usr/bin/glslangValidator",
        disassembler_override="/usr/bin/spirv-dis",
    )
    gl_req = CompileRequest(source_text="void main() {}", source_path="s.frag", extra_args=("-Od",))
    gl_spec = gl.build_command(gl_req, project_args=("-S", "frag"))
    assert gl.execute(gl_req, gl_spec).exit_code == 0
    assert "-S" in captured[0].argv and "frag" in captured[0].argv
    assert "-Od" in captured[0].argv

    # dxc preserves -T ps_6_0
    captured.clear()
    dxc = SpirvAdapter(
        frontend_override="/usr/bin/dxc",
        disassembler_override="/usr/bin/spirv-dis",
    )
    dxc_req = CompileRequest(source_text="void main() {}", source_path="s.hlsl")
    dxc_spec = dxc.build_command(dxc_req, project_args=("-T", "ps_6_0"))
    assert dxc.execute(dxc_req, dxc_spec).exit_code == 0
    assert "-T" in captured[0].argv and "ps_6_0" in captured[0].argv
    assert "cs_6_0" not in captured[0].argv

    # clspv forwards project_args
    captured.clear()
    cl = SpirvAdapter(
        frontend_override="/usr/bin/clspv",
        disassembler_override="/usr/bin/spirv-dis",
    )
    cl_req = CompileRequest(source_text="kernel void k() {}", source_path="k.cl")
    cl_spec = cl.build_command(cl_req, project_args=("-O2",))
    assert cl.execute(cl_req, cl_spec).exit_code == 0
    assert "-O2" in captured[0].argv


def test_spirv_registry_aliases() -> None:
    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias in ("spirv", "spv", "spirv-dis", "glslang", "vulkan", "glsl", "hlsl", "opencl"):
        adapter = reg.get(alias)
        assert adapter is not None and adapter.id == "spirv"
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(
        SpirvAdapter(
            frontend_override="/usr/bin/glslangValidator",
            disassembler_override="/usr/bin/spirv-dis",
        )
    )
    for name in ("a.comp", "b.glsl", "c.vert", "d.frag", "e.hlsl", "f.cl"):
        resolved = reg2.resolve("auto", source_path=name)
        assert resolved is not None and resolved.id == "spirv"


@pytest.mark.skipif(
    shutil.which("glslangValidator") is None or shutil.which("spirv-dis") is None,
    reason="glslangValidator/spirv-dis not installed",
)
def test_spirv_live() -> None:
    adapter = SpirvAdapter()
    req = CompileRequest(
        source_text="#version 450\nlayout(local_size_x = 1) in;\nvoid main() {}\n",
        source_path="k.comp",
        compiler_id="spirv",
        timeout_ms=60_000,
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any("OpFunction" in ln.text for ln in parsed.lines)
