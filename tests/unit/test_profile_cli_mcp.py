"""Unit tests for `vice profile` CLI and `profile_hotspots` MCP tool (#285)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from vice_core import cli
from vice_core.mcp_server import McpServer

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "profile"


@pytest.mark.parametrize("fmt", ["text", "json", "markdown"])
def test_cli_profile_formats(tmp_path: Path, capsys: Any, fmt: str) -> None:
    prof = tmp_path / "samples.csv"
    prof.write_text((FIXTURES / "samples.csv").read_text(encoding="utf-8"), encoding="utf-8")
    rc = cli.main(["profile", str(prof), "--workspace-root", str(tmp_path), "--format", fmt])
    assert rc == 0
    out = capsys.readouterr().out
    if fmt == "json":
        payload = json.loads(out)
        assert payload["ok"] is True
        assert payload["total_samples"] == 1000.0
    elif fmt == "markdown":
        assert "| Symbol |" in out and "`compute`" in out
    else:
        assert "compute" in out and "60.0%" in out


def test_mcp_profile_hotspots_and_escape_rejection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    prof = ws / "samples.csv"
    prof.write_text((FIXTURES / "samples.csv").read_text(encoding="utf-8"), encoding="utf-8")
    secret = outside / "secret.csv"
    secret.write_text("symbol,offset,samples\nsecret,0,99\n", encoding="utf-8")

    mcp = McpServer(workspace_root=ws)
    ok_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "profile_hotspots",
                    "arguments": {"path": str(prof), "top_n": 2},
                },
            }
        ).encode("utf-8")
        + b"\n",
        ok_out,
    )
    resp = json.loads(ok_out.getvalue().decode("utf-8"))
    assert resp["result"]["isError"] is False
    assert resp["result"]["structuredContent"]["hotspots"][0]["pct"] == 60.0

    # Escape attempt must return an error.
    bad_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "profile_hotspots",
                    "arguments": {"path": str(secret)},
                },
            }
        ).encode("utf-8")
        + b"\n",
        bad_out,
    )
    bad_resp = json.loads(bad_out.getvalue().decode("utf-8"))
    assert "error" in bad_resp or bad_resp["result"]["isError"] is True

    # Inside-workspace symlink must also be rejected.
    link = ws / "link.csv"
    try:
        link.symlink_to(prof)
    except OSError:
        pytest.skip("symlinks not permitted in this environment")
    sym_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "profile_hotspots", "arguments": {"path": str(link)}},
            }
        ).encode("utf-8")
        + b"\n",
        sym_out,
    )
    sym_resp = json.loads(sym_out.getvalue().decode("utf-8"))
    assert "error" in sym_resp or sym_resp["result"]["isError"] is True
    assert "symlink" in json.dumps(sym_resp).lower()
