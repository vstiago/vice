"""Unit tests for source-mapped binary inspection via DWARF/PDB line tables (#279)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from vice_core import binary_inspect, cli
from vice_core.parsers.debug_lines import parse_dwarfdump_debug_line
from vice_core.rpc import RpcServer
from vice_core.schema import AsmLine

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "debug_lines"


def test_enrich_asm_with_debug_lines_and_primary_selection() -> None:
    dwarfdump = (FIXTURES / "elf_dwarf5.dwarfdump.txt").read_text(encoding="utf-8")
    table = parse_dwarfdump_debug_line(dwarfdump)

    raw_lines = (
        AsmLine(1, "compute:", "label"),
        AsmLine(2, "  1000: 55   push rbp", "instruction"),
        AsmLine(3, "  100c: 83   add eax, 1", "instruction"),
        AsmLine(4, "  1014: c3   ret", "instruction"),
    )
    lines, files, mappings = binary_inspect.enrich_asm_with_debug_lines(
        raw_lines,
        (),
        table,
        workspace_root="/src/app",
        source_path="/src/app/math.cpp",
    )
    assert files == ("/src/app/math.cpp", "/src/app/helper.h")
    assert lines[1].source_file_id == 0 and lines[1].source_line == 10
    assert lines[2].source_file_id == 1 and lines[2].source_line == 4
    assert lines[3].source_file_id == 0 and lines[3].source_line == 12
    assert dict(mappings.source_to_asm) == {10: (2,), 12: (4,)}


def test_cli_inspect_json_and_rpc_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bin_file = tmp_path / "app.elf"
    bin_file.write_bytes(b"\x7fELF")
    objdump_out = (FIXTURES / "objdump_lines.txt").read_text(encoding="utf-8")
    dwarfdump_out = (FIXTURES / "elf_dwarf5.dwarfdump.txt").read_text(encoding="utf-8")

    def fake_run(argv: list[str], **_: Any) -> Any:
        from vice_core.runner import CapturedRun

        exe = Path(argv[0]).name
        out = dwarfdump_out if "dwarfdump" in exe else objdump_out
        return CapturedRun(exit_code=0, stdout_bytes=out.encode("utf-8"), stderr_bytes=b"")

    monkeypatch.setattr(binary_inspect, "run_captured_subprocess", fake_run)
    monkeypatch.setattr(
        binary_inspect,
        "find_llvm_tool",
        lambda names: f"/usr/bin/{names[0]}",
    )

    rc = cli.main(
        [
            "inspect",
            str(bin_file),
            "compute",
            "--workspace-root",
            "/src/app",
            "--format",
            "json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["files"][0] == "/src/app/math.cpp"
    assert payload["mappings"]["source_to_asm"]["10"] == [2, 3]
    assert payload["mappings"]["source_to_asm"]["11"] == [4]

    # RPC validation rejects non-string source_path / workspace_root, string bools, and bad syntax.
    srv = RpcServer()
    for bad in (
        {"path": str(bin_file), "symbol": "compute", "source_path": 123},
        {"path": str(bin_file), "symbol": "compute", "workspace_root": ["bad"]},
        {"path": str(bin_file), "symbol": "compute", "debug_lines": "false"},
        {"path": str(bin_file), "symbol": "compute", "demangle": "false"},
        {"path": str(bin_file), "symbol": "compute", "syntax": "mips"},
    ):
        err_out = io.BytesIO()
        srv.handle_line(
            json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": "inspect_binary", "params": bad}
            ).encode("utf-8")
            + b"\n",
            err_out,
        )
        assert json.loads(err_out.getvalue().decode("utf-8"))["error"]["code"] == -32602

    # --no-debug-lines skips dwarfdump/pdbutil completely.
    called_tools: list[str] = []

    def track_run(argv: list[str], **_: Any) -> Any:
        from vice_core.runner import CapturedRun

        called_tools.append(Path(argv[0]).name)
        return CapturedRun(exit_code=0, stdout_bytes=objdump_out.encode("utf-8"), stderr_bytes=b"")

    monkeypatch.setattr(binary_inspect, "run_captured_subprocess", track_run)
    rc2 = cli.main(["inspect", str(bin_file), "compute", "--no-debug-lines", "--format", "json"])
    assert rc2 == 0
    capsys.readouterr()
    assert not any("dwarfdump" in t or "pdbutil" in t for t in called_tools)


def test_load_debug_line_table_and_mcp_block_symlinked_sibling_pdb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vice_core.mcp_server import McpServer

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    exe = ws / "app.exe"
    exe.write_bytes(b"MZ")
    secret_pdb = outside / "secret.pdb"
    secret_pdb.write_bytes(b"PDB")
    sym_pdb = ws / "app.pdb"
    try:
        sym_pdb.symlink_to(secret_pdb)
    except OSError:
        pytest.skip("symlinks not permitted in this environment")

    invoked: list[list[str]] = []

    def spy_run(argv: list[str], **_: Any) -> Any:
        from vice_core.runner import CapturedRun

        invoked.append(argv)
        return CapturedRun(exit_code=0, stdout_bytes=b"", stderr_bytes=b"")

    monkeypatch.setattr(binary_inspect, "run_captured_subprocess", spy_run)
    monkeypatch.setattr(binary_inspect, "find_llvm_tool", lambda names: f"/usr/bin/{names[0]}")

    table = binary_inspect.load_debug_line_table(
        exe,
        confine_root=ws,
        pdbutil_override="/usr/bin/llvm-pdbutil",
        dwarfdump_override="/usr/bin/llvm-dwarfdump",
    )
    assert not table
    assert not any("pdbutil" in argv[0] for argv in invoked)

    mcp = McpServer(workspace_root=ws)
    mcp_out = io.BytesIO()
    mcp.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "inspect_binary",
                    "arguments": {"path": str(exe), "symbol": "compute"},
                },
            }
        ).encode("utf-8")
        + b"\n",
        mcp_out,
    )
    assert not any("pdbutil" in argv[0] for argv in invoked)
