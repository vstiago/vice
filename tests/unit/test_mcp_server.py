"""Unit and end-to-end stdio tests for the stdlib-only MCP server (`vice mcp`)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from vice_core.config import WorkspaceTrustStore
from vice_core.mcp_server import McpServer
from vice_core.registry import CompilerRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC_DIR = REPO_ROOT / "src"


def test_mcp_initialize_list_tools_and_list_compilers(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    server = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    requests = (
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}\n'
        b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_compilers","arguments":{}}}\n'
    )
    out = io.BytesIO()
    assert server.serve(io.BytesIO(requests), out) == 0

    raw = out.getvalue()
    assert b"\r\n" not in raw
    responses = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
    # Notification produces no response -> 3 responses for IDs 1, 2, 3.
    assert [r["id"] for r in responses] == [1, 2, 3]

    assert responses[0]["result"]["serverInfo"]["name"] == "vice"
    tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
    assert tool_names == [
        "compile_code",
        "compare_compilers",
        "compare_implementations",
        "analyze_performance",
        "explain_opcode",
        "inspect_binary",
        "profile_hotspots",
        "binary_size",
        "list_compilers",
    ]

    listed = responses[2]["result"]["structuredContent"]
    assert isinstance(listed["compilers"], list)
    assert any(c["id"] == "clang" for c in listed["compilers"])
    assert any(c["id"] == "rustc" for c in listed["compilers"])
    assert any(c["id"] == "objdump" for c in listed["compilers"])


@pytest.mark.requires_tool("clang")
def test_mcp_stdio_compile_and_compare_live_clang(tmp_path: Path) -> None:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)

    proc = subprocess.Popen(
        [sys.executable, "-m", "vice_core", "mcp"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None

    call_req = {
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {
            "name": "compare_compilers",
            "arguments": {
                "source_text": "int sq(int x) {\n    return x * x;\n}\n",
                "filetype": "cpp",
                "left_compiler": "clang",
                "left_args": ["-O0"],
                "right_compiler": "clang",
                "right_args": ["-O2"],
            },
        },
    }
    proc.stdin.write((json.dumps(call_req) + "\n").encode("utf-8"))
    proc.stdin.flush()
    proc.stdin.close()

    resp_raw = proc.stdout.readline()
    proc.wait(timeout=30.0)
    assert proc.returncode == 0
    assert b"\r\n" not in resp_raw

    resp = json.loads(resp_raw.decode("utf-8"))
    assert resp["id"] == 99
    assert resp["result"]["isError"] is False
    sc = resp["result"]["structuredContent"]
    assert sc["left"]["ok"] is True
    assert sc["right"]["ok"] is True
    assert (
        sc["semantic_diff"]["summary"]["left_total"] > sc["semantic_diff"]["summary"]["right_total"]
    )


def test_mcp_security_guards_and_python_dos_protection() -> None:
    srv = McpServer()

    def _call(msg: dict[str, object]) -> dict[str, object]:
        out = io.BytesIO()
        srv.handle_line((json.dumps(msg) + "\n").encode("utf-8"), out)
        return dict(json.loads(out.getvalue().decode("utf-8")))

    # Unsupported protocolVersion falls back to MCP_PROTOCOL_VERSION
    init_resp = _call(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }
    )
    assert init_resp["result"]["protocolVersion"] == "2024-11-05"  # type: ignore[index]

    # String "false" for boolean demangle must be rejected (not silently coerced to True)
    bad_bool = _call(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "compile_code",
                "arguments": {
                    "source_text": "x = 1\n",
                    "compiler_id": "python-dis",
                    "demangle": "false",
                },
            },
        }
    )
    assert "error" in bad_bool
    assert bad_bool["error"]["code"] == -32602  # type: ignore[index]

    # Dangerous flags (-fplugin=, -o, @rsp) must be rejected by MCP
    for bad_flag in ("-fplugin=./evil.so", "-o", "/Foevil.obj", "@evil.rsp", "-processor"):
        blocked = _call(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "compile_code",
                    "arguments": {
                        "source_text": "int f() { return 1; }\n",
                        "compiler_id": "clang",
                        "extra_args": [bad_flag],
                    },
                },
            }
        )
        assert "error" in blocked, f"Expected {bad_flag!r} to be blocked"
        assert blocked["error"]["code"] == -32602  # type: ignore[index]

    # Deeply nested Python code must return compile_error cleanly (not crash server)
    deep_expr = "(" * 2500 + "1" + ")" * 2500
    for cid in ("python-dis", "python-ast"):
        res = _call(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "compile_code",
                    "arguments": {"source_text": deep_expr, "compiler_id": cid},
                },
            }
        )
        assert "result" in res
        assert res["result"]["isError"] is True  # type: ignore[index]


def test_mcp_v2_explain_opcode_and_compare_implementations(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    def _call(name: str, arguments: dict[str, object], req_id: int = 1) -> dict[str, object]:
        out = io.BytesIO()
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        srv.handle_line((json.dumps(req) + "\n").encode("utf-8"), out)
        return dict(json.loads(out.getvalue().decode("utf-8")))

    # 1. explain_opcode (known & unknown)
    exp = _call("explain_opcode", {"mnemonic": "  cmovg eax, edx"}, req_id=10)
    sc = exp["result"]["structuredContent"]  # type: ignore[index]
    assert sc["found"] is True
    assert sc["mnemonic"] == "cmovg"
    assert sc["arch"] == "x86-64"

    exp_missing = _call("explain_opcode", {"mnemonic": "not_an_opcode_zzz"}, req_id=11)
    assert exp_missing["result"]["structuredContent"]["found"] is False  # type: ignore[index]

    # 2. compare_implementations on zero-dep Python bytecode with regression check
    cmp_resp = _call(
        "compare_implementations",
        {
            "code_a": "def f(x):\n    return x * 2\n",
            "code_b": "def f(x):\n    y = x + 1\n    z = y + 2\n    if z > 0:\n        return z * 2\n    return 0\n",
            "compiler_id": "python-dis",
            "max_regression_pct": 5,
        },
        req_id=12,
    )
    cmp_sc = cmp_resp["result"]["structuredContent"]  # type: ignore[index]
    assert cmp_sc["ok"] is True
    assert cmp_sc["regressed"] is True
    assert cmp_sc["deltas"]["instructions"] > 0
    assert "### vice Codegen Diff" in cmp_sc["markdown"]

    # 3. Invalid mcpu is rejected
    bad_mcpu = _call(
        "compare_implementations",
        {
            "code_a": "x = 1\n",
            "code_b": "x = 2\n",
            "compiler_id": "python-dis",
            "mcpu": "skylake; rm -rf /",
        },
        req_id=13,
    )
    assert "error" in bad_mcpu
    assert bad_mcpu["error"]["code"] == -32602  # type: ignore[index]


@pytest.mark.requires_tool("clang")
def test_mcp_v2_analyze_performance_live_clang(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)

    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))
    out = io.BytesIO()
    req = {
        "jsonrpc": "2.0",
        "id": 20,
        "method": "tools/call",
        "params": {
            "name": "analyze_performance",
            "arguments": {
                "source_text": (
                    "inline int sq(int x) { return x * x; }\n"
                    "int sum_sq(int a, int b) { return sq(a) + sq(b); }\n"
                ),
                "filetype": "cpp",
                "compiler_id": "clang",
                "extra_args": ["-O2"],
            },
        },
    }
    srv.handle_line((json.dumps(req) + "\n").encode("utf-8"), out)
    resp = json.loads(out.getvalue().decode("utf-8"))
    assert resp["result"]["isError"] is False
    sc = resp["result"]["structuredContent"]
    assert sc["ok"] is True
    assert sc["metrics"]["instruction_count"] >= 2
    assert isinstance(sc["remarks"], list)
    assert len(sc["remarks"]) >= 1
    # Structured Schema v1.x OptRemark dicts from parsers/opt_remarks.py.
    assert all(set(r) >= {"kind", "pass_name", "message", "file_id", "line"} for r in sc["remarks"])
    assert any(r["kind"] == "passed" and r["pass_name"] == "inline" for r in sc["remarks"])
    assert sc["remarks_summary"]["total"] == len(sc["remarks"])
    assert isinstance(sc["files"], list) and sc["files"]
    if sc["mca_available"]:
        assert sc["metrics"]["mca"]["block_rthroughput"] is not None


_REMARKS_FIXTURE = REPO_ROOT / "tests/fixtures/remarks/compile_result_loops.json"


def _mcp_call(
    srv: McpServer, name: str, args: dict[str, object], req_id: int = 1
) -> dict[str, object]:
    out = io.BytesIO()
    req = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }
    srv.handle_line((json.dumps(req) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


def test_mcp_tool_schemas_expose_remarks_modes(tmp_path: Path) -> None:
    from vice_core.mcp_server import TOOLS_SPEC

    by_name = {t["name"]: t for t in TOOLS_SPEC}
    perf = by_name["analyze_performance"]["inputSchema"]["properties"]
    assert perf["remarks"]["enum"] == ["missed", "passed", "analysis", "all"]
    assert perf["remarks"]["default"] == "all"
    assert "default" not in perf["remarks_pattern"]
    comp = by_name["compile_code"]["inputSchema"]["properties"]
    assert comp["remarks"]["enum"] == ["off", "missed", "passed", "analysis", "all"]
    assert comp["remarks"]["default"] == "off"
    assert "-Rpass" not in by_name["analyze_performance"]["description"]


def test_mcp_analyze_performance_reuses_structured_remarks_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """analyze_performance must forward the opt-in remarks mode and return Schema v1.x remarks."""
    import vice_core.mcp_server as mcp_mod
    from vice_core.schema import CompilationResult, CompileRequest, CompilerInfo

    fixture = CompilationResult.from_json(_REMARKS_FIXTURE.read_text(encoding="utf-8"))
    seen: list[CompileRequest] = []

    def fake_compile(req: CompileRequest, **_: object) -> CompilationResult:
        seen.append(req)
        if req.compiler_id == "llvm-mca":
            return CompilationResult(
                ok=False,
                error_kind="compiler_not_found",
                compiler=CompilerInfo(id="llvm-mca", executable="llvm-mca"),
            )
        kinds = {"all": {"missed", "passed", "analysis"}}.get(req.remarks, {req.remarks})
        return CompilationResult.from_dict(
            {
                **fixture.to_dict(),
                "remarks": [r.to_dict() for r in fixture.remarks if r.kind in kinds],
            }
        )

    monkeypatch.setattr(mcp_mod, "compile_source", fake_compile)
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    resp = _mcp_call(srv, "analyze_performance", {"source_text": "int f(void);\n"})
    sc = resp["result"]["structuredContent"]  # type: ignore[index]
    assert seen[0].remarks == "all"
    assert not any(a.startswith("-Rpass") for a in seen[0].extra_args)
    assert sc["remarks_summary"] == {
        "passed": 3,
        "missed": 4,
        "analysis": len(fixture.remarks) - 7,
        "total": len(fixture.remarks),
    }
    assert sc["remarks"][0] == fixture.remarks[0].to_dict()
    assert sc["files"] == list(fixture.files)

    seen.clear()
    resp = _mcp_call(
        srv,
        "analyze_performance",
        {"source_text": "x", "remarks": "missed", "remarks_pattern": "loop-*|unexist"},
        req_id=2,
    )
    sc = resp["result"]["structuredContent"]  # type: ignore[index]
    assert seen[0].remarks == "missed"
    assert [(r["kind"], r["pass_name"], r["line"]) for r in sc["remarks"]] == [
        ("missed", "loop-vectorize", 5)
    ]
    assert sc["remarks_summary"]["total"] == 1

    # Literal substring matching (no regex ReDoS surface).
    resp_lit = _mcp_call(
        srv,
        "analyze_performance",
        {"source_text": "x", "remarks": "missed", "remarks_pattern": "vectorize"},
        req_id=20,
    )
    sc_lit = resp_lit["result"]["structuredContent"]  # type: ignore[index]
    assert [r["pass_name"] for r in sc_lit["remarks"]] == ["loop-vectorize", "slp-vectorizer"]

    for bad in (
        {"remarks": "off"},
        {"remarks": "bogus"},
        {"remarks_pattern": ""},
        {"remarks_pattern": "a|"},
        {"remarks_pattern": "x" * 257},
        {"remarks_pattern": "|".join(f"p{i}" for i in range(17))},
    ):
        err = _mcp_call(srv, "analyze_performance", {"source_text": "x", **bad}, req_id=3)
        assert err["error"]["code"] == -32602, bad  # type: ignore[index]

    seen.clear()
    resp = _mcp_call(srv, "compile_code", {"source_text": "x", "remarks": "passed"}, req_id=4)
    assert seen[0].remarks == "passed"
    assert {r["kind"] for r in resp["result"]["structuredContent"]["remarks"]} == {"passed"}  # type: ignore[index]
    err = _mcp_call(srv, "compile_code", {"source_text": "x", "remarks": 3}, req_id=5)
    assert err["error"]["code"] == -32602  # type: ignore[index]
