"""Unit tests for binary size RPC, CLI --diff --fail-on-growth & MCP binary_size (#288)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core import binary_size, cli
from vice_core.mcp_server import McpServer
from vice_core.parsers.binary_size import SectionSize, SymbolSize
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

    def fake_tool(argv: list[str], timeout_ms: int, **_: Any) -> str:
        _ = timeout_ms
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

    # RPC size_report works & rejects invalid params.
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
    deadline = time.monotonic() + 5.0
    while not out.getvalue() and time.monotonic() < deadline:
        time.sleep(0.01)
    for t in list(srv._threads):
        t.join(timeout=2.0)
    assert json.loads(out.getvalue().decode("utf-8"))["result"]["total_section_bytes"] == 1000

    for bad_id, bad_params in (
        (10, {}),
        (11, {"path": str(bin_a), "demangle": "false"}),
        (12, {"path": str(bin_a), "alloc_only": "true"}),
    ):
        bad_out = io.BytesIO()
        srv.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": bad_id,
                    "method": "size_report",
                    "params": bad_params,
                }
            ).encode("utf-8")
            + b"\n",
            bad_out,
        )
        assert "error" in json.loads(bad_out.getvalue().decode("utf-8"))

    # MCP binary_size confines to workspace root.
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


def test_mcp_binary_size_rejects_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    real_a = ws / "real_a.elf"
    real_a.write_bytes(b"\x7fELF")
    link_a = ws / "link_a.elf"
    try:
        os.symlink(real_a, link_a)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    monkeypatch.setattr(binary_size, "find_llvm_tool", lambda names: f"/usr/bin/{names[0]}")
    monkeypatch.setattr(
        binary_size,
        "_run_size_tool",
        lambda argv, timeout_ms, **_: "a.elf :\nsection size addr\n.text 100 0\n",
    )

    mcp = McpServer(workspace_root=ws)
    for req_id, args in (
        (1, {"path": str(link_a)}),
        (2, {"path": str(real_a), "diff_path": str(link_a)}),
    ):
        out = io.BytesIO()
        mcp.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": "binary_size", "arguments": args},
                }
            ).encode("utf-8")
            + b"\n",
            out,
        )
        resp = json.loads(out.getvalue().decode("utf-8"))
        assert "error" in resp or resp["result"]["isError"] is True
        if "result" in resp:
            assert "symlink" in resp["result"]["content"][0]["text"].lower()


def test_diff_binary_sizes_edge_cases() -> None:
    sym1 = SymbolSize("a", "foo()", "(global)", "foo", 100)
    sym2 = SymbolSize("b", "foo()", "(global)", "foo", 200)
    rep_a = binary_size.SizeReport(
        ok=True, path="a.elf", total_symbol_bytes=300, symbols=(sym1, sym2)
    )
    rep_b = binary_size.SizeReport(
        ok=True, path="b.elf", total_symbol_bytes=300, symbols=(sym2, sym1)
    )
    same = binary_size.diff_binary_sizes(rep_a, rep_b)
    assert same.ok is True and same.delta_bytes == 0 and same.symbol_deltas == ()

    # Duplicate sections sum instead of overwriting.
    sec1 = SectionSize(".text", 100)
    sec2 = SectionSize(".text", 200)
    srep_a = binary_size.SizeReport(
        ok=True, path="a.elf", total_section_bytes=300, sections=(sec1, sec2)
    )
    srep_b = binary_size.SizeReport(
        ok=True, path="b.elf", total_section_bytes=300, sections=(sec2, sec1)
    )
    sec_diff = binary_size.diff_binary_sizes(srep_a, srep_b)
    assert sec_diff.section_deltas == ()

    # Failed base report returns ok=False, regressed=False with error populated.
    bad = binary_size.SizeReport(ok=False, path="bad.elf", error="missing tool")
    bad_diff = binary_size.diff_binary_sizes(bad, rep_b, fail_on_growth_pct=0.0)
    assert bad_diff.ok is False and bad_diff.regressed is False and bad_diff.error == "missing tool"

    # Non-finite threshold raises BinarySizeError instead of failing open.
    with pytest.raises(binary_size.BinarySizeError):
        binary_size.diff_binary_sizes(rep_a, rep_b, fail_on_growth_pct=float("nan"))

    # Never mix section bytes with symbol bytes across sides.
    sec_only = binary_size.SizeReport(
        ok=True,
        path="s.elf",
        total_section_bytes=5000,
        total_symbol_bytes=300,
        sections=(SectionSize(".text", 5000),),
        symbols=(sym1, sym2),
    )
    mixed = binary_size.diff_binary_sizes(sec_only, rep_b)
    assert mixed.base_total_bytes == 300 and mixed.cand_total_bytes == 300


def test_run_size_tool_timeout_and_overflow(monkeypatch: pytest.MonkeyPatch) -> None:
    from vice_core import runner

    killed: list[float] = []

    class FakeTree:
        def __init__(self, proc: Any) -> None:
            self.proc = proc

        def kill(self, grace_s: float = 0.5) -> None:
            killed.append(grace_s)

        def close(self) -> None:
            return None

    class FakeProc:
        def __init__(self, payload: bytes, timeout: bool) -> None:
            self.stdin = None
            self.stdout = io.BytesIO(payload)
            self.stderr = io.BytesIO(b"")
            self._timeout = timeout
            self.returncode: int | None = None if timeout else 0

        def poll(self) -> int | None:
            return self.returncode

        def wait(self, timeout: float | None = None) -> int:
            if self._timeout:
                raise subprocess.TimeoutExpired(cmd=["nm"], timeout=timeout or 1.0)
            self.returncode = 0
            return 0

    monkeypatch.setattr(runner, "ProcessTree", FakeTree)

    # Timeout kills process tree and returns "".
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProc(b"ok", timeout=True))
    assert binary_size._run_size_tool(["nm", "x"], timeout_ms=1000) == ""
    assert killed

    # Stdout overflow kills process tree and returns "".
    killed.clear()
    monkeypatch.setattr(binary_size, "_MAX_TOOL_STDOUT_BYTES", 32)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProc(b"x" * 128, timeout=False))
    assert binary_size._run_size_tool(["nm", "x"], timeout_ms=1000) == ""
    assert killed
