"""Unit tests for MCP v3 (inspect_binary + CUDA/MLIR policy) and CLI parity (diff --git, inspect)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from vice_core.cli import main as cli_main
from vice_core.mcp_server import McpServer


def _mcp_call(
    srv: McpServer, method: str, params: dict[str, Any], req_id: int = 1
) -> dict[str, Any]:
    out = io.BytesIO()
    raw = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode(
        "utf-8"
    )
    srv.handle_line(raw + b"\n", out)
    return json.loads(out.getvalue().decode("utf-8"))  # type: ignore[no-any-return]


def test_mcp_lists_inspect_binary_and_enforces_workspace_confinement(tmp_path: Path) -> None:
    srv = McpServer(workspace_root=tmp_path)
    listed = _mcp_call(srv, "tools/list", {})
    names = [t["name"] for t in listed["result"]["tools"]]
    assert "inspect_binary" in names
    assert "profile_hotspots" in names
    assert "binary_size" in names
    assert len(names) == 9

    # Path escape outside workspace_root MUST be rejected.
    escaped = _mcp_call(
        srv,
        "tools/call",
        {"name": "inspect_binary", "arguments": {"path": "../outside.o"}},
        req_id=2,
    )
    assert "error" in escaped
    assert "outside" in escaped["error"]["message"].lower()

    # Unsafe symbol name MUST be rejected.
    dummy_bin = tmp_path / "dummy.o"
    dummy_bin.write_bytes(b"\x7fELF")
    bad_sym = _mcp_call(
        srv,
        "tools/call",
        {"name": "inspect_binary", "arguments": {"path": str(dummy_bin), "symbol": "--evil"}},
        req_id=3,
    )
    assert "error" in bad_sym


@pytest.mark.parametrize(
    ("compiler_id", "bad_args"),
    [
        ("cuda-ptx", ["-Xcompiler", "-wrapper,/bin/sh"]),
        ("cuda-ptx", ["-ccbin", "/tmp/evil"]),
        ("cuda-ptx", ["-o", "/tmp/out.ptx"]),
        ("mlir", ["--load-pass-plugin=/tmp/evil.so"]),
        ("mlir", ["-o", "/tmp/out.mlir"]),
    ],
)
def test_mcp_rejects_dangerous_cuda_and_mlir_flags(
    tmp_path: Path, compiler_id: str, bad_args: list[str]
) -> None:
    srv = McpServer(workspace_root=tmp_path)
    resp = _mcp_call(
        srv,
        "tools/call",
        {
            "name": "compile_code",
            "arguments": {
                "source_text": "module {}",
                "compiler_id": compiler_id,
                "extra_args": bad_args,
            },
        },
    )
    assert "error" in resp
    assert "disallowed" in resp["error"]["message"].lower()


def test_cli_diff_git_ref(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not installed")

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

    src = repo / "mod.py"
    src.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "mod.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v1"], cwd=repo, check=True)

    # Modify working copy
    src.write_text("def f(x):\n    return x * 2 + 1\n", encoding="utf-8")

    rc = cli_main(
        ["diff", "--git", "HEAD", str(src), "--compiler", "python-dis", "--format", "json"]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["left_label"] == "git:HEAD"


def test_cli_and_mcp_inspect_live_object_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cc = shutil.which("clang") or shutil.which("gcc")
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    objd = shutil.which("llvm-objdump") or shutil.which("objdump")
    if not (cc and nm and objd):
        pytest.skip("C compiler, nm, or objdump not installed")

    src = tmp_path / "mul.c"
    obj = tmp_path / "mul.o"
    src.write_text("int mul_two(int a, int b) { return a * b; }\n", encoding="utf-8")
    subprocess.run([cc, "-O2", "-g1", "-c", str(src), "-o", str(obj)], check=True)

    # CLI symbol list
    rc1 = cli_main(["inspect", str(obj), "--format", "json"])
    assert rc1 == 0
    syms_payload = json.loads(capsys.readouterr().out)
    assert syms_payload["ok"] is True
    sym_names = [s["name"] for s in syms_payload["symbols"]]
    target_sym = next(n for n in sym_names if "mul_two" in n)

    # CLI single-symbol disassembly
    rc2 = cli_main(["inspect", str(obj), target_sym, "--format", "text"])
    assert rc2 == 0
    assert "mul_two" in capsys.readouterr().out

    # MCP inspect_binary inside workspace_root
    srv = McpServer(workspace_root=tmp_path)
    mcp_res = _mcp_call(
        srv,
        "tools/call",
        {"name": "inspect_binary", "arguments": {"path": str(obj), "symbol": target_sym}},
    )
    assert mcp_res["result"]["isError"] is False
    assert len(mcp_res["result"]["structuredContent"]["lines"]) >= 2
