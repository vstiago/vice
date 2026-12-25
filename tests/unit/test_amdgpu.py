"""Unit tests for AMDGPU GCN/RDNA parser, adapter & FlagPolicy (#305)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from vice_core.adapters.amdgpu import AmdgpuAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.amdgpu import parse_amdgpu_assembly
from vice_core.registry import CompilerRegistry
from vice_core.schema import CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "amdgpu" / "sample.s"


def test_parse_amdgpu_fixture() -> None:
    parsed = parse_amdgpu_assembly(FX.read_text(encoding="utf-8"), primary_file="kernel.hip")
    assert parsed.files == ("kernel.hip",)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert "_Z5saxpyifPKfPf:" in labels
    assert len(insns) == 10
    assert insns[0].source_line == 2 and "s_load_b128" in insns[0].text
    assert insns[3].source_line == 3 and "v_lshlrev_b32_e32" in insns[3].text
    assert insns[8].source_line == 4 and "global_store_b32" in insns[8].text
    assert insns[9].text.strip() == "s_endpgm"
    # Metadata and debug sections are stripped when filter_directives=True.
    assert not any("amdhsa.version" in ln.text for ln in parsed.lines)
    assert not any(".long" in ln.text for ln in parsed.lines)


def test_parse_amdgpu_dwarf5_and_comments() -> None:
    raw = (
        '.file 1 "src" "vec.hip"\n'
        "vec_add:\n"
        "  .loc 1 10 4\n"
        "  v_add_f32_e32 v0, v1, v2 ; add lanes\n"
        "  s_endpgm // done\n"
    )
    parsed = parse_amdgpu_assembly(raw, primary_file="src/vec.hip")
    assert parsed.files == ("src/vec.hip",)
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(insns) == 2
    assert insns[0].source_line == 10 and insns[0].source_col == 4
    assert ";" not in insns[0].text
    assert "//" not in insns[1].text


def test_parse_amdgpu_exits_debug_section_on_shorthand() -> None:
    raw = '.section .debug_info,"",@progbits\n  .long 42\n.text\n  s_endpgm\n'
    parsed = parse_amdgpu_assembly(raw, primary_file="k.hip")
    insns = [ln.text.strip() for ln in parsed.lines if ln.kind == "instruction"]
    assert insns == ["s_endpgm"]


def test_amdgpu_build_command_and_policy() -> None:
    adapter = AmdgpuAdapter(executable_override="/usr/bin/clang++")
    req = CompileRequest(source_text="__global__ void k() {}", source_path="k.hip")
    spec = adapter.build_command(req, project_args=("--offload-arch=gfx90a",))
    assert "-x" in spec.argv and "hip" in spec.argv
    assert "--offload-arch=gfx90a" in spec.argv
    assert "--offload-arch=gfx1100" not in spec.argv
    assert "--cuda-device-only" in spec.argv
    assert "-S" in spec.argv

    # hipcc must NOT inject -x hip
    hipcc = AmdgpuAdapter(executable_override="/usr/bin/hipcc")
    hip_spec = hipcc.build_command(req)
    assert "-x" not in hip_spec.argv

    pol = adapter.flag_policy()
    check_args(
        [
            "-O3",
            "--offload-arch=gfx1100",
            "--offload-arch=gfx90a",
            "--offload-arch=gfx90c:xnack+",
            "-mcpu=gfx90a",
            "-mwavefrontsize64",
            "-D",
            "N=4",
            "-I",
            "include",
        ],
        pol,
    )
    for bad in (
        ["-o", "evil"],
        ["--hip-path=/tmp"],
        ["@args.rsp"],
        ["-fplugin=x.so"],
        ["-I", "/etc"],
        ["-I", "../escape"],
    ):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)


def test_amdgpu_registry_aliases() -> None:
    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias in ("amdgpu", "hip", "rocm", "amdgcn", "hipcc"):
        adapter = reg.get(alias)
        assert adapter is not None and adapter.id == "amdgpu"
    amd = reg.get("amdgpu")
    assert amd is not None and "hip" in amd.languages
    # Force detect available via monkeypatch equivalent on a fresh instance
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(AmdgpuAdapter(executable_override="/usr/bin/hipcc"))
    resolved = reg2.resolve("auto", source_path="kernel.hip")
    assert resolved is not None and resolved.id == "amdgpu"


@pytest.mark.skipif(shutil.which("hipcc") is None, reason="hipcc not installed")
def test_amdgpu_live_hipcc() -> None:
    from vice_core.runner import run_command_spec

    adapter = AmdgpuAdapter()
    req = CompileRequest(
        source_text="__global__ void k(float* p) { p[0] = 1.0f; }\n",
        source_path="k.hip",
        compiler_id="amdgpu",
        timeout_ms=60_000,
    )
    spec = adapter.build_command(req)
    assert spec.target == "amdgcn-amd-amdhsa"
    res = run_command_spec(spec, req.source_text, timeout_ms=req.timeout_ms)
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
