"""Regression tests for hardened FlagPolicy validation and placeholder scoping (#340)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from vice_core import ci_manifest
from vice_core.adapters import cuda as cuda_mod
from vice_core.adapters import objdump as objdump_mod
from vice_core.adapters.amdgpu import AmdgpuAdapter
from vice_core.adapters.c_cpp import ClangAdapter
from vice_core.adapters.cuda import CudaPtxAdapter, CudaSassAdapter
from vice_core.adapters.custom import CustomAdapter
from vice_core.adapters.go import GoAdapter
from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.msvc import MsvcAdapter
from vice_core.adapters.nim_odin import OdinAdapter
from vice_core.adapters.objdump import ObjdumpAdapter
from vice_core.adapters.spirv import SpirvAdapter
from vice_core.adapters.swift import SwiftAdapter
from vice_core.adapters.wasm import WasmAdapter
from vice_core.adapters.zig import ZigAdapter
from vice_core.config import CustomCompilerConfig, WorkspaceTrustStore
from vice_core.flag_policy import (
    GNU_CC_POLICY,
    GNU_CC_PROJECT_DENIED,
    JAVAC_POLICY,
    LLVM_MCA_POLICY,
    MLIR_POLICY,
    NODE_V8_POLICY,
    ODIN_POLICY,
    RUSTC_POLICY,
    SWIFT_POLICY,
    ZIG_POLICY,
    FlagPolicy,
    FlagPolicyError,
    check_args,
    find_denied_flag,
    is_safe_value,
    match_denied_flag,
)
from vice_core.mcp_server import ERR_INVALID_PARAMS, McpServer
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest


def _mcp_call(server: McpServer, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    out = io.BytesIO()
    server.handle_line((json.dumps(msg) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


def test_node_v8_policy_joined_only_and_no_leading_dash() -> None:
    check_args(["--print-bytecode-filter=foo", "--print-bytecode-filter=*"], NODE_V8_POLICY)
    for bad in (
        ["--print-bytecode-filter", "foo"],
        ["--print-bytecode-filter=-flag"],
        ["--print-bytecode-filter=--no-lazy"],
        ["-print-bytecode-filter", "*"],
    ):
        with pytest.raises(FlagPolicyError):
            check_args(bad, NODE_V8_POLICY)


@pytest.mark.parametrize(
    ("policy", "good", "bad_cases"),
    [
        (
            GNU_CC_POLICY,
            ["--target=x86_64-linux-gnu", "-target", "aarch64-linux-gnu"],
            [["--target=-bad"], ["-target", "-bad"]],
        ),
        (
            LLVM_MCA_POLICY,
            ["-mcpu=skylake", "-mtriple=x86_64-linux-gnu"],
            [
                ["-mcpu=-bad"],
                ["-mtriple=-bad"],
                ["-skip-unsupported-instructions=-bad"],
                ["-mcpu", "-bad"],
            ],
        ),
        (
            JAVAC_POLICY,
            ["-encoding", "UTF-8", "--encoding=ISO-8859-1"],
            [["-encoding", "-bad"], ["--encoding=-bad"]],
        ),
        (
            RUSTC_POLICY,
            ["--target=x86_64-unknown-linux-gnu", "-A", "dead_code", "-W", "clippy::all"],
            [["--target=-bad"], ["-target", "-bad"], ["-A", "-bad"], ["-W", "-bad"]],
        ),
        (
            ZIG_POLICY,
            ["-target", "x86_64-linux", "-mcpu=baseline"],
            [["-target", "-bad"], ["-mcpu=-bad"], ["-mcpu", "-bad"]],
        ),
        (
            MLIR_POLICY,
            ["--pass-pipeline=builtin.module(func.func(canonicalize))"],
            [["--pass-pipeline=-bad"], ["--pass-pipeline", "-bad"]],
        ),
        (
            SWIFT_POLICY,
            ["-target", "arm64-apple-macosx14.0"],
            [["-target", "-bad"]],
        ),
        (
            ODIN_POLICY,
            ["-microarch:native", "-target:linux_amd64"],
            [["-microarch:-bad"], ["-target:-bad"]],
        ),
    ],
)
def test_value_flags_reject_leading_dash(
    policy: FlagPolicy,
    good: list[str],
    bad_cases: list[list[str]],
) -> None:
    assert is_safe_value("skylake") is True
    assert is_safe_value("-skylake") is False
    check_args(good, policy)
    for bad in bad_cases:
        with pytest.raises(FlagPolicyError):
            check_args(bad, policy)


def test_gnu_f_valued_enforces_per_flag_regexes() -> None:
    check_args(
        [
            "-fabi-version=17",
            "-falign-functions=16",
            "-fcf-protection=full",
            "-fdiagnostics-color=never",
            "-ffp-contract=fast",
            "-flto=thin",
            "-fsanitize=address,undefined",
            "-fstrict-flex-arrays=3",
            "-ftls-model=initial-exec",
            "-ftrivial-auto-var-init=zero",
            "-fvisibility=hidden",
        ],
        GNU_CC_POLICY,
    )
    for bad in (
        "-fabi-version=abc",
        "-falign-functions=fast",
        "-fcf-protection=bogus",
        "-fdiagnostics-color=rainbow",
        "-ffp-contract=maybe",
        "-flto=invalid",
        "-fstrict-flex-arrays=9",
        "-ftls-model=custom",
        "-ftrivial-auto-var-init=random",
        "-fvisibility=world",
        "-fsanitize=-address",
        "-fno-sanitize=-address",
        "-fsanitize-recover=-all",
        "-fsanitize-trap=-all",
        "-fzero-call-used-regs=-used",
    ):
        with pytest.raises(FlagPolicyError):
            check_args([bad], GNU_CC_POLICY)


@pytest.mark.parametrize(
    ("args", "expected_consumed"),
    [
        (["--prefix", "/alt"], 2),
        (["--prefix=/alt"], 1),
        (["-prefix=/alt"], 1),
        (["-mllvm", "-opt"], 2),
        (["-Wp,-DFOO"], 1),
        (["-Xpreprocessor", "-DFOO"], 2),
        (["-Wa,-al"], 1),
        (["-Xassembler", "-x"], 2),
        (["-ftime-trace"], 1),
        (["-ftime-trace=out.json"], 1),
        (["-Xclang", "-load", "--Xclang", "mod.so"], 4),
    ],
)
def test_gnu_cc_project_denied_expanded_and_normalized(
    args: list[str],
    expected_consumed: int,
) -> None:
    assert match_denied_flag(args, 0, GNU_CC_PROJECT_DENIED) == expected_consumed
    assert find_denied_flag(args, GNU_CC_PROJECT_DENIED) == args[0]


def test_gnu_cc_project_denied_preserves_normal_warnings() -> None:
    for ok_flag in (["-Wall"], ["-Wextra"], ["-Wpedantic"], ["-Werror=return-type"]):
        assert find_denied_flag(ok_flag, GNU_CC_PROJECT_DENIED) is None


def test_mcp_and_ci_reject_hardened_invalid_flags(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    for compiler_id, bad_args in (
        ("node-v8", ["--print-bytecode-filter", "foo"]),
        ("node-v8", ["--print-bytecode-filter=-bad"]),
        ("gcc", ["-fvisibility=invalid"]),
        ("gcc", ["--target=-bad"]),
    ):
        resp = _mcp_call(
            srv,
            "compile_code",
            {"source_text": "", "compiler_id": compiler_id, "extra_args": bad_args},
        )
        assert resp["error"]["code"] == ERR_INVALID_PARAMS, (compiler_id, bad_args, resp)
        assert "Disallowed compiler flag" in resp["error"]["message"]

    src = tmp_path / "a.cpp"
    src.write_text("int f() { return 0; }\n", encoding="utf-8")
    manifest = tmp_path / ".vice-ci.toml"
    manifest.write_text(
        '[[diff]]\nfile = "a.cpp"\ncompiler = "gcc"\nargs = ["-fabi-version=bad"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ci_manifest.CiManifestError, match="Disallowed"):
        ci_manifest.load_ci_manifest(manifest, workspace_root=tmp_path, registry=reg)


def test_command_spec_template_indices_bounds_and_runner_scoping() -> None:
    with pytest.raises(ValueError, match="out of range"):
        CommandSpec(argv=("echo", "{input}"), template_indices=(2,))
    with pytest.raises(ValueError, match="out of range"):
        CommandSpec(argv=("echo", "{input}"), template_indices=(True,))

    printer = "import json, sys; print(json.dumps(sys.argv[1:]))"
    spec = CommandSpec(
        argv=(
            sys.executable,
            "-c",
            printer,
            "-DUSER_IN={input}",
            "-DUSER_OUT={output}",
            "-DUSER_REM={remarks}",
            "{input}",
            "{output}",
            "{remarks}",
        ),
        input_mode="file",
        output_mode="file",
        remarks_placeholder="{remarks}",
        template_indices=(6, 7, 8),
    )
    res = run_command_spec(spec, "content\n")
    assert res.exit_code == 0, res.stderr
    passed = json.loads(res.stdout)
    assert passed[0] == "-DUSER_IN={input}"
    assert passed[1] == "-DUSER_OUT={output}"
    assert passed[2] == "-DUSER_REM={remarks}"
    assert "{input}" not in passed[3]
    assert "{output}" not in passed[4]
    assert "{remarks}" not in passed[5]

    # Backward compatibility when template_indices is None.
    legacy = CommandSpec(
        argv=(sys.executable, "-c", printer, "{input}"),
        input_mode="file",
        output_mode="stdout",
    )
    legacy_res = run_command_spec(legacy, "content\n")
    assert legacy_res.exit_code == 0
    assert "{input}" not in json.loads(legacy_res.stdout)[0]


def test_adapters_exclude_caller_args_from_template_indices() -> None:
    sentinel_args = ("-DFOO={input}", "-DBAR={output}", "-DBAZ={remarks}")
    custom_cfg = CustomCompilerConfig(
        id="custom-cc",
        name="Custom CC",
        executable="/usr/bin/custom-cc",
        args=("-o", "{output}", "{input}"),
        input_mode="file",
        output_mode="file",
    )
    adapters: tuple[Any, ...] = (
        ClangAdapter(adapter_id="clang", executable_override="/usr/bin/clang"),
        ZigAdapter(executable_override="/usr/bin/zig"),
        SwiftAdapter(executable_override="/usr/bin/swiftc"),
        MsvcAdapter(executable_override="cl.exe"),
        GoAdapter(executable_override="/usr/bin/go"),
        OdinAdapter(executable_override="/usr/bin/odin"),
        AmdgpuAdapter(executable_override="/usr/bin/hipcc"),
        CudaPtxAdapter(executable_override="/usr/bin/nvcc"),
        CudaSassAdapter(nvcc_override="/usr/bin/nvcc", disassembler_override="/usr/bin/cuobjdump"),
        ObjdumpAdapter(compiler_override="/usr/bin/clang", objdump_override="/usr/bin/objdump"),
        WasmAdapter(compiler_override="/usr/bin/clang", objdump_override="/usr/bin/wasm2wat"),
        JavaAdapter(javac_override="/usr/bin/javac", javap_override="/usr/bin/javap"),
        CustomAdapter(custom_cfg),
        SpirvAdapter(frontend_override="/usr/bin/glslangValidator"),
        SpirvAdapter(frontend_override="/usr/bin/dxc"),
        SpirvAdapter(frontend_override="/usr/bin/clspv"),
    )
    for adapter in adapters:
        req = CompileRequest(source_text="", source_path="main.src", extra_args=sentinel_args)
        spec = adapter.build_command(req, project_args=("-DPROJ={output}",))
        assert spec.template_indices is not None, adapter.id
        eligible = frozenset(spec.template_indices)
        for idx, tok in enumerate(spec.argv):
            if tok in sentinel_args or tok == "-DPROJ={output}":
                assert idx not in eligible, (adapter.id, idx, tok, spec.argv)
        if isinstance(adapter, CustomAdapter):
            assert eligible == frozenset({1, 2, 3})
        if spec.input_mode == "file" and spec.input_placeholder in spec.argv:
            assert spec.argv.index(spec.input_placeholder) in eligible, adapter.id
        if spec.output_mode == "file":
            caller_tokens = (*sentinel_args, "-DPROJ={output}")
            out_idxs = [i for i, t in enumerate(spec.argv) if spec.output_placeholder in t]
            assert all(i in eligible for i in out_idxs if spec.argv[i] not in caller_tokens), (
                adapter.id
            )

    # ClangAdapter with remarks="all" marks only the remark placeholder slot.
    clang = ClangAdapter(adapter_id="clang", executable_override="/usr/bin/clang")
    rem_req = CompileRequest(
        source_text="",
        source_path="main.cpp",
        extra_args=sentinel_args,
        remarks="all",
    )
    rem_spec = clang.build_command(rem_req)
    assert rem_spec.template_indices is not None
    rem_eligible = frozenset(rem_spec.template_indices)
    for idx, tok in enumerate(rem_spec.argv):
        if tok in sentinel_args:
            assert idx not in rem_eligible
    if rem_spec.remarks_placeholder:
        rem_idxs = [i for i, t in enumerate(rem_spec.argv) if rem_spec.remarks_placeholder in t]
        assert any(i in rem_eligible for i in rem_idxs)


def test_cuda_sass_and_objdump_execute_leave_caller_placeholders_verbatim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel_args = ("-DFOO={output}", "-DBAR={input}")

    sass_captured: list[CommandSpec] = []

    def _fake_cuda_run(spec: CommandSpec, source_text: str, **kwargs: Any) -> RunResult:
        sass_captured.append(spec)
        return RunResult(exit_code=1, stdout="", stderr="stop", raw_bytes=0)

    monkeypatch.setattr(cuda_mod, "run_command_spec", _fake_cuda_run)
    sass = CudaSassAdapter(
        nvcc_override="/usr/bin/nvcc",
        disassembler_override="/usr/bin/cuobjdump",
    )
    sass_req = CompileRequest(source_text="", source_path="k.cu", extra_args=sentinel_args)
    sass.execute(sass_req, sass.build_command(sass_req))
    assert "-DFOO={output}" in sass_captured[0].argv
    assert "-DBAR={input}" in sass_captured[0].argv
    assert sass_captured[0].argv[-1] != "{input}"
    assert sass_captured[0].argv[-2] != "{output}"

    obj_captured: list[CommandSpec] = []

    def _fake_obj_run(spec: CommandSpec, source_text: str, **kwargs: Any) -> RunResult:
        obj_captured.append(spec)
        return RunResult(exit_code=1, stdout="", stderr="stop", raw_bytes=0)

    monkeypatch.setattr(objdump_mod, "run_command_spec", _fake_obj_run)
    objd = ObjdumpAdapter(
        compiler_override="/usr/bin/clang",
        objdump_override="/usr/bin/objdump",
    )
    obj_req = CompileRequest(source_text="", source_path="m.cpp", extra_args=sentinel_args)
    objd.execute(obj_req, objd.build_command(obj_req))
    assert "-DFOO={output}" in obj_captured[0].argv
    assert "-DBAR={input}" in obj_captured[0].argv
    assert obj_captured[0].argv[-1] != "{output}"
