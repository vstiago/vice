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
    assert tool_names == ["compile_code", "compare_compilers", "list_compilers"]

    listed = responses[2]["result"]["structuredContent"]
    assert isinstance(listed["compilers"], list)
    assert any(c["id"] == "clang" for c in listed["compilers"])
    assert any(c["id"] == "rustc" for c in listed["compilers"])
    assert any(c["id"] == "objdump" for c in listed["compilers"])


def test_mcp_stdio_compile_and_compare_live_clang(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    clang = reg.get("clang")
    if clang is None or not clang.detect().available:
        pytest.skip("clang not installed on this machine")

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
