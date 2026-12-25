"""Unit tests for AMDGPU & SPIR-V opcode lookup and MCP schema (#307)."""

from __future__ import annotations

from vice_core.mcp_server import TOOLS_SPEC
from vice_core.opcodes import explain_opcode, extract_mnemonic_from_line


def test_amdgpu_opcode_lookup_and_suffix_fallback() -> None:
    info = explain_opcode("v_add_f32_e32 v0, v1, v2", compiler_id="amdgpu")
    assert info is not None and info.arch == "amdgpu" and info.mnemonic == "v_add_f32"
    info_e64 = explain_opcode("v_add_co_u32_e64", target="amdgcn-amd-amdhsa")
    assert info_e64 is not None and info_e64.mnemonic == "v_add_co_u32"
    info_dpp = explain_opcode("v_mul_f32_dpp", arch="amdgpu")
    assert info_dpp is not None and info_dpp.mnemonic == "v_mul_f32"
    info_sdwa = explain_opcode("v_fma_f32_sdwa", arch="amdgpu")
    assert info_sdwa is not None and info_sdwa.mnemonic == "v_fma_f32"
    info_vop3 = explain_opcode("v_add_f32_vop3", arch="amdgpu")
    assert info_vop3 is not None and info_vop3.mnemonic == "v_add_f32"
    info_vop3p = explain_opcode("v_fma_f32_vop3p", arch="amdgpu")
    assert info_vop3p is not None and info_vop3p.mnemonic == "v_fma_f32"
    info_auto = explain_opcode("v_add_f32_e32 v0, v1, v2", arch="auto")
    assert info_auto is not None and info_auto.arch == "amdgpu"
    wait = explain_opcode("s_waitcnt vmcnt(0)", arch="auto")
    assert wait is not None and wait.arch == "amdgpu"
    assert explain_opcode("definitely_not_an_opcode_xyz", arch="amdgpu") is None
    assert explain_opcode("OpDoesNotExistXYZ", arch="spirv") is None


def test_spirv_opcode_lookup_and_assignment_extraction() -> None:
    assert extract_mnemonic_from_line("  %12 = OpFAdd %float %10 %11") == "OpFAdd"
    info = explain_opcode("  %12 = OpFAdd %float %10 %11", compiler_id="spirv")
    assert info is not None and info.arch == "spirv" and info.mnemonic == "OpFAdd"
    info_tgt = explain_opcode("OpLoad", target="spirv")
    assert info_tgt is not None and info_tgt.arch == "spirv"
    info_auto = explain_opcode("OpBranchConditional", arch="auto")
    assert info_auto is not None and info_auto.arch == "spirv"
    # Case-insensitive explicit arch lookup
    info_lower = explain_opcode("opreturn", arch="spirv")
    assert info_lower is not None and info_lower.mnemonic == "OpReturn"


def test_mcp_explain_opcode_schema_includes_gpu_arches() -> None:
    tool = next(t for t in TOOLS_SPEC if t["name"] == "explain_opcode")
    enum = tool["inputSchema"]["properties"]["arch"]["enum"]
    assert "amdgpu" in enum and "spirv" in enum
