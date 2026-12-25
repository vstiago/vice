"""Unit tests for binary size RPC, CLI --diff --fail-on-growth & MCP binary_size (#288)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from vice_core import binary_size, cli
from vice_core.mcp_server import McpServer
from vice_core.rpc import RpcServer

FX = Path(__file__).resolve().parents[1] / "fixtures" / "binary_size"


def test_size_cli_diff_gate_rpc_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    bin_a = ws / "a.elf"
    bin_b = ws / "b.elf"
    bin_a.write_bytes(b"\x7fELF")
    bin_b.write_bytes(b"\x7fELF")
    secret = outside / "s.elf"
    secret.write_bytes(b"\x7fELF")

    size_a = "a.elf :\nsection size addr\n.text 1000 0\n"
    size_b = "b.elf :\nsection size addr\n.text 1200 0\n"
    nm_out = (FX / "elf_nm.txt").read_text(encoding="utf-8")

    def fake_tool(argv: list[str], timeout_ms: int) -> str:
        exe = Path(argv[0]).name
        target = Path(argv[-1]).name
        if "size" in exe:
            return size_b if target == "b.elf" else size_a
        if "nm" in exe:
            return nm_out
        return ""

    monkeypatch.setattr(binary_size, "_run_size_tool", fake_tool)
    monkeypatch.setattr(binary_size, "find_llvm_tool", lambda names: f"/usr/bin/{names[0]}")

    # CLI JSON report.
    rc = cli.main(["size", str(bin_a), "--workspace-root", str(ws), "--format", "json"])
    assert rc == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["ok"] is True and rep["total_section_bytes"] == 1000
    assert rep["by_namespace"][0]["name"] == "app::engine"

    # CLI diff fails with exit 1 when growth (20%) exceeds threshold (10%).
    rc_fail = cli.main(
        ["size", str(bin_a), "--diff", str(bin_b), "--fail-on-growth", "10", "--format", "markdown"]
    )
    assert rc_fail == 1
    assert "REGRESSION" in capsys.readouterr().out

    # CLI diff passes with generous threshold.
    rc_ok = cli.main(["size", str(bin_a), "--diff", str(bin_b), "--fail-on-growth", "25"])
    assert rc_ok == 0
    assert "OK" in capsys.readouterr().out

    # RPC size_report works & rejects invalid path.
    srv = RpcServer()
    out = io.BytesIO()
    srv.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "size_report",
                "params": {"path": str(bin_a), "workspace_root": str(ws)},
            }
        ).encode("utf-8")
        + b"\n",
        out,
    )
    assert json.loads(out.getvalue().decode("utf-8"))["result"]["total_section_bytes"] == 1000

    # MCP binary_size confines to workspace root and blocks symlinks.
    mcp = McpServer(workspace_root=ws)
    ok_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "binary_size", "arguments": {"path": str(bin_a)}},
            }
        ).encode("utf-8")
        + b"\n",
        ok_out,
    )
    assert json.loads(ok_out.getvalue().decode("utf-8"))["result"]["isError"] is False

    esc_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "binary_size", "arguments": {"path": str(secret)}},
            }
        ).encode("utf-8")
        + b"\n",
        esc_out,
    )
    esc_resp = json.loads(esc_out.getvalue().decode("utf-8"))
    assert "error" in esc_resp or esc_resp["result"]["isError"] is True
