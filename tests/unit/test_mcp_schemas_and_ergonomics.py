"""Unit tests for M17 17.5.3: MCP schemas, ergonomics, compact output, and new tools."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from vice_core import binary_size
from vice_core import mcp_server as mcp_mod
from vice_core import opt_pipeline as opt_pipeline_mod
from vice_core.config import WorkspaceTrustStore
from vice_core.flag_policy import adapter_flag_policy, check_args
from vice_core.mcp_server import (
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    TOOLS_SPEC,
    McpServer,
    _default_compare_args,
    _default_perf_args,
    _is_mcp_adapter_allowed,
)
from vice_core.parsers.opt_pipeline import OptPass, OptPipelineResult
from vice_core.registry import _BUILTIN_ADAPTER_SPECS, _BUILTIN_ALIASES, CompilerRegistry
from vice_core.schema import AsmLine, CompilationResult, CompileRequest, CompilerInfo


def _mcp_call(
    srv: McpServer,
    name: str,
    arguments: dict[str, Any],
    *,
    req_id: int = 1,
) -> dict[str, Any]:
    out = io.BytesIO()
    req = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    srv.handle_line((json.dumps(req) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


def test_mcp_all_11_tools_and_every_parameter_documented(tmp_path: Path) -> None:
    srv = McpServer(workspace_root=tmp_path)
    spec_names = [t["name"] for t in TOOLS_SPEC]
    assert len(spec_names) == 11
    assert set(spec_names) == set(srv._tool_handlers.keys())
    assert "eleven" in (mcp_mod.__doc__ or "").lower()
    for name in spec_names:
        assert name in (mcp_mod.__doc__ or ""), f"{name!r} missing from mcp_server docstring"

    for tool in TOOLS_SPEC:
        assert isinstance(tool.get("description"), str) and tool["description"].strip()
        props = tool["inputSchema"]["properties"]
        for param_name, param_schema in props.items():
            desc = param_schema.get("description")
            assert isinstance(desc, str) and desc.strip(), (
                f"{tool['name']}.{param_name} missing description"
            )

    # Every one of the 28 built-in adapters appears in compile_code's description.
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    compile_desc = next(t for t in TOOLS_SPEC if t["name"] == "compile_code")["description"]
    assert len(_BUILTIN_ADAPTER_SPECS) == 28
    for spec in _BUILTIN_ADAPTER_SPECS:
        assert spec.id in compile_desc, f"Adapter {spec.id!r} missing from compile_code description"
        adapter = reg.get(spec.id)
        assert adapter is not None
        if not _is_mcp_adapter_allowed(adapter):
            assert spec.id in compile_desc.split("disabled in untrusted MCP:")[1]


def test_mcp_compact_content_text_matches_structured_content(tmp_path: Path) -> None:
    srv = McpServer(workspace_root=tmp_path)
    resp = _mcp_call(srv, "explain_opcode", {"mnemonic": "nop"})
    res = resp["result"]
    assert res["isError"] is False
    text = res["content"][0]["text"]
    assert "\n" not in text
    assert json.loads(text) == res["structuredContent"]
    assert text == json.dumps(res["structuredContent"], ensure_ascii=False, separators=(",", ":"))


def test_mcp_compare_compilers_language_aware_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[CompileRequest] = []

    def fake_compile(req: CompileRequest, **_: Any) -> CompilationResult:
        seen.append(req)
        return CompilationResult(
            ok=True,
            compiler=CompilerInfo(id=req.compiler_id, executable="fake"),
            lines=(AsmLine(asm_line=1, text="nop", kind="instruction"),),
        )

    monkeypatch.setattr(mcp_mod, "compile_source", fake_compile)
    srv = McpServer(workspace_root=tmp_path)

    # C++ defaults to -O0 / -O3.
    seen.clear()
    _mcp_call(srv, "compare_compilers", {"source_text": "int f(){return 1;}", "filetype": "cpp"})
    assert [r.extra_args for r in seen] == [("-O0",), ("-O3",)]

    # Python defaults to [] / [] (no invalid -O0/-O3 flags).
    seen.clear()
    _mcp_call(srv, "compare_compilers", {"source_text": "x = 1\n", "filetype": "python"})
    assert [r.extra_args for r in seen] == [(), ()]

    # MSVC defaults to /Od / /O2.
    seen.clear()
    _mcp_call(
        srv,
        "compare_compilers",
        {"source_text": "int f(){return 1;}", "left_compiler": "msvc", "right_compiler": "msvc"},
    )
    assert [r.extra_args for r in seen] == [("/Od",), ("/O2",)]

    # Explicit args override language-aware defaults.
    seen.clear()
    _mcp_call(
        srv,
        "compare_compilers",
        {
            "source_text": "int f(){return 1;}",
            "filetype": "cpp",
            "left_args": ["-O1"],
            "right_args": ["-Os"],
        },
    )
    assert [r.extra_args for r in seen] == [("-O1",), ("-Os",)]


def test_mcp_analyze_performance_language_aware_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[CompileRequest] = []

    def fake_compile(req: CompileRequest, **_: Any) -> CompilationResult:
        seen.append(req)
        return CompilationResult(
            ok=True,
            compiler=CompilerInfo(id=req.compiler_id, executable="fake"),
            lines=(AsmLine(asm_line=1, text="LOAD_CONST 1", kind="instruction"),),
        )

    monkeypatch.setattr(mcp_mod, "compile_source", fake_compile)
    srv = McpServer(workspace_root=tmp_path)

    # Python skips -O2 and does not invoke llvm-mca.
    resp = _mcp_call(
        srv, "analyze_performance", {"source_text": "x = 1\n", "source_path": "mod.py"}
    )
    assert resp["result"]["isError"] is False
    assert len(seen) == 1
    assert seen[0].compiler_id == "auto"
    assert seen[0].extra_args == ()
    assert resp["result"]["structuredContent"]["mca_available"] is False

    # C++ defaults to -O2 and invokes llvm-mca.
    seen.clear()
    _mcp_call(srv, "analyze_performance", {"source_text": "int f(){return 1;}", "filetype": "cpp"})
    assert len(seen) == 2
    assert seen[0].extra_args == ("-O2",)
    assert seen[1].compiler_id == "llvm-mca"


def test_mcp_compare_implementations_supports_source_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    def fake_compare(**kwargs: Any) -> Any:
        from vice_core.codegen_diff import CodegenDiffResult, CodegenMetrics

        captured.update(kwargs)
        m = CodegenMetrics(
            instruction_count=1,
            branch_count=0,
            call_count=0,
            simd_count=0,
            memory_op_count=0,
            label_count=0,
        )
        return CodegenDiffResult(
            ok=True,
            left_label="before",
            right_label="after",
            compiler="clang",
            args=(),
            left_metrics=m,
            right_metrics=m,
        )

    monkeypatch.setattr(mcp_mod, "compare_code_versions", fake_compare)
    srv = McpServer(workspace_root=tmp_path)

    resp = _mcp_call(
        srv,
        "compare_implementations",
        {
            "code_a": "int a(){return 1;}",
            "code_b": "int b(){return 1;}",
            "source_path": "src/a.cpp",
        },
    )
    assert resp["result"]["isError"] is False
    expected = str((tmp_path / "src/a.cpp").resolve())
    assert captured["left_source_path"] == expected
    assert captured["right_source_path"] == expected

    # Escaping source_path is rejected with actionable isError: true (without leaking host root).
    esc = _mcp_call(
        srv,
        "compare_implementations",
        {"code_a": "x", "code_b": "y", "source_path": "../secret.cpp"},
    )
    assert esc["result"]["isError"] is True
    sc = esc["result"]["structuredContent"]
    assert sc["error_kind"] == "path_outside_workspace"
    assert sc["hint"]
    assert str(tmp_path) not in sc["error"]
    assert str(tmp_path) not in sc["hint"]


def test_mcp_protocol_errors_remain_jsonrpc_errors(tmp_path: Path) -> None:
    srv = McpServer(workspace_root=tmp_path)

    unknown = _mcp_call(srv, "no_such_tool", {})
    assert unknown["error"]["code"] == ERR_METHOD_NOT_FOUND

    bad_type = _mcp_call(srv, "compile_code", {"source_text": "x = 1", "demangle": "nope"})
    assert bad_type["error"]["code"] == ERR_INVALID_PARAMS


def test_mcp_opt_pipeline_tool_happy_path_and_policies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(**kwargs: Any) -> OptPipelineResult:
        seen.update(kwargs)
        return OptPipelineResult(
            ok=True,
            passes=(
                OptPass(
                    index=1,
                    raw_index=1,
                    name="canonicalize",
                    scope="module",
                    changed=True,
                    ir_lines=("module {}",),
                    diff_cues={},
                    added=0,
                    removed=0,
                    modified=0,
                ),
            ),
            total_raw_passes=1,
            changed_only=True,
            compile_ms=5,
            compiler="mlir-opt",
            args=("--canonicalize",),
        )

    monkeypatch.setattr(opt_pipeline_mod, "run_opt_pipeline", fake_run)
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        workspace_root=tmp_path,
    )

    ok_resp = _mcp_call(
        srv,
        "opt_pipeline",
        {
            "source_text": "module {}\n",
            "filetype": "mlir",
            "extra_args": ["--canonicalize"],
            "max_passes": 9999,
            "timeout_ms": 999999,
        },
    )
    assert ok_resp["result"]["isError"] is False
    assert ok_resp["result"]["structuredContent"]["passes"][0]["name"] == "canonicalize"
    assert seen["max_passes"] == 200
    assert seen["timeout_ms"] == 30_000
    assert seen["trust_store"] is srv._trust_store

    # Disallowed flag in opt_pipeline returns actionable isError: true.
    bad_flag = _mcp_call(
        srv,
        "opt_pipeline",
        {
            "source_text": "module {}\n",
            "filetype": "mlir",
            "extra_args": ["--load-pass-plugin=/tmp/evil.so"],
        },
    )
    assert bad_flag["result"]["isError"] is True
    assert bad_flag["result"]["structuredContent"]["error_kind"] == "flag_policy"
    assert bad_flag["result"]["structuredContent"]["hint"]

    # Disallowed clang flag in opt_pipeline returns actionable isError: true.
    bad_clang = _mcp_call(
        srv,
        "opt_pipeline",
        {
            "source_text": "int f(){return 1;}",
            "filetype": "cpp",
            "extra_args": ["-fplugin=./evil.so"],
        },
    )
    assert bad_clang["result"]["isError"] is True
    assert bad_clang["result"]["structuredContent"]["error_kind"] == "flag_policy"

    # Unsupported language returns actionable isError: true.
    bad_lang = _mcp_call(srv, "opt_pipeline", {"source_text": "x = 1\n", "filetype": "python"})
    assert bad_lang["result"]["isError"] is True
    assert bad_lang["result"]["structuredContent"]["error_kind"] == "unsupported_language"

    # Path escape returns actionable isError: true.
    bad_path = _mcp_call(
        srv, "opt_pipeline", {"source_text": "int f(){return 1;}", "source_path": "../x.cpp"}
    )
    assert bad_path["result"]["isError"] is True
    assert bad_path["result"]["structuredContent"]["error_kind"] == "path_outside_workspace"


def test_mcp_source_cost_tool_happy_path_and_policies(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        workspace_root=tmp_path,
    )

    resp = _mcp_call(
        srv,
        "source_cost",
        {
            "source_text": "def add(a, b):\n    return a + b\n",
            "compiler_id": "python-dis",
        },
    )
    assert resp["result"]["isError"] is False
    sc = resp["result"]["structuredContent"]
    assert sc["ok"] is True
    assert sc["total_instructions"] > 0
    assert resp["result"]["content"][0]["text"] == json.dumps(
        sc, ensure_ascii=False, separators=(",", ":")
    )

    # Disallowed flag rejected with isError: true.
    bad_flag = _mcp_call(
        srv,
        "source_cost",
        {"source_text": "int f(){return 1;}", "compiler_id": "clang", "extra_args": ["-o", "x"]},
    )
    assert bad_flag["result"]["isError"] is True
    assert bad_flag["result"]["structuredContent"]["error_kind"] == "flag_policy"

    # Untrusted/disabled adapter rejected with isError: true.
    bad_adapter = _mcp_call(srv, "source_cost", {"source_text": "", "compiler_id": "preprocess"})
    assert bad_adapter["result"]["isError"] is True
    assert bad_adapter["result"]["structuredContent"]["error_kind"] == "security_boundary"


def test_mcp_default_flags_pass_flag_policy_for_all_allowed_adapters_and_aliases(
    tmp_path: Path,
) -> None:
    """Non-mocked check: every allowed built-in adapter & alias default passes flag_policy."""
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    allowed_ids: list[str] = []
    for spec in _BUILTIN_ADAPTER_SPECS:
        adapter = reg.get(spec.id)
        assert adapter is not None
        if not _is_mcp_adapter_allowed(adapter):
            continue
        allowed_ids.append(spec.id)
        policy = adapter_flag_policy(adapter)
        lang = adapter.languages[0] if adapter.languages else "cpp"
        for args in (
            _default_compare_args(spec.id, lang, side="left", registry=reg),
            _default_compare_args(spec.id, lang, side="right", registry=reg),
            _default_perf_args(spec.id, lang, registry=reg),
        ):
            check_args(args, policy, source=f"default:{spec.id}")
        # Language-based auto routing must also satisfy the adapter's policy.
        for args in (
            _default_compare_args("auto", lang, side="left", registry=reg),
            _default_compare_args("auto", lang, side="right", registry=reg),
            _default_perf_args("auto", lang, registry=reg),
        ):
            if spec.id != "msvc":
                check_args(args, policy, source=f"auto:{lang}->{spec.id}")

    assert len(allowed_ids) == 24

    for alias, target_id in _BUILTIN_ALIASES.items():
        if target_id not in allowed_ids:
            continue
        adapter = reg.get(alias)
        assert adapter is not None
        policy = adapter_flag_policy(adapter)
        lang = adapter.languages[0] if adapter.languages else "cpp"
        left = _default_compare_args(alias, lang, side="left", registry=reg)
        right = _default_compare_args(alias, lang, side="right", registry=reg)
        perf = _default_perf_args(alias, lang, registry=reg)
        assert left == _default_compare_args(target_id, lang, side="left", registry=reg)
        assert right == _default_compare_args(target_id, lang, side="right", registry=reg)
        assert perf == _default_perf_args(target_id, lang, registry=reg)
        for args in (left, right, perf):
            check_args(args, policy, source=f"alias:{alias}")

    # Spot-check non-GNU languages produce their native flags.
    assert _default_compare_args("rustc", "rust", side="left", registry=reg) == (
        "-C",
        "opt-level=0",
    )
    assert _default_compare_args("zig", "zig", side="right", registry=reg) == ("-O", "ReleaseFast")
    assert _default_compare_args("swift", "swift", side="left", registry=reg) == ("-Onone",)
    assert _default_compare_args("ocaml", "ocaml", side="left", registry=reg) == ("-Oclassic",)
    assert _default_compare_args("odin", "odin", side="right", registry=reg) == ("-o:speed",)
    assert _default_perf_args("nim", "nim", registry=reg) == ("--opt:speed",)


def test_mcp_rejects_workspace_root_as_source_path(tmp_path: Path) -> None:
    srv = McpServer(workspace_root=tmp_path)
    for bad in (".", str(tmp_path)):
        resp = _mcp_call(srv, "compile_code", {"source_text": "x = 1\n", "source_path": bad})
        assert resp["result"]["isError"] is True
        assert resp["result"]["structuredContent"]["error_kind"] == "invalid_path"


def test_mcp_null_compiler_ids_and_mca_skip_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[CompileRequest] = []

    def fake_compile(req: CompileRequest, **_: Any) -> CompilationResult:
        seen.append(req)
        return CompilationResult(
            ok=False,
            error_kind="compile_error",
            compiler=CompilerInfo(id=req.compiler_id, executable="fake"),
        )

    monkeypatch.setattr(mcp_mod, "compile_source", fake_compile)
    srv = McpServer(workspace_root=tmp_path)

    _mcp_call(
        srv,
        "compare_compilers",
        {
            "source_text": "int f(){return 1;}",
            "filetype": "cpp",
            "left_compiler": None,
            "right_compiler": None,
        },
    )
    assert [r.compiler_id for r in seen] == ["auto", "auto"]
    assert [r.extra_args for r in seen] == [("-O0",), ("-O3",)]

    # analyze_performance skips llvm-mca when the primary compile fails.
    seen.clear()
    resp = _mcp_call(
        srv,
        "analyze_performance",
        {"source_text": "broken", "filetype": "cpp", "compiler_id": None},
    )
    assert resp["result"]["isError"] is True
    assert len(seen) == 1
    assert seen[0].compiler_id == "auto"


def test_mcp_binary_error_classification_distinguishes_non_path_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dummy = tmp_path / "a.elf"
    dummy.write_bytes(b"\x7fELF")
    srv = McpServer(workspace_root=tmp_path)

    bad_sym = _mcp_call(srv, "inspect_binary", {"path": "a.elf", "symbol": "--bad"})
    assert bad_sym["result"]["isError"] is True
    assert bad_sym["result"]["structuredContent"]["error_kind"] == "invalid_symbol"

    def fake_size(*_args: Any, **_kwargs: Any) -> Any:
        raise binary_size.BinarySizeError("fail_on_growth_pct must be a finite number")

    monkeypatch.setattr(binary_size, "analyze_binary_size", fake_size)
    bad_size = _mcp_call(srv, "binary_size", {"path": "a.elf"})
    assert bad_size["result"]["isError"] is True
    assert bad_size["result"]["structuredContent"]["error_kind"] == "binary_size_error"
