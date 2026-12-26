"""Unit tests for safe Git source retrieval (:ViceSnapshot git) and binary symbol inspection."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from vice_core.binary_inspect import (
    BinaryInspectError,
    disassemble_binary_symbol,
    list_binary_symbols,
    parse_nm_symbols,
    validate_symbol_name,
)
from vice_core.git_source import GitSourceError, read_file_at_git_ref, validate_git_ref
from vice_core.rpc import RpcServer


def test_validate_git_ref_accepts_safe_and_rejects_injection() -> None:
    for ok in ("HEAD", "HEAD~1", "HEAD^2", "main", "origin/main", "v0.4.0", "abc1234"):
        assert validate_git_ref(ok) == ok

    for bad in (
        "",
        "   ",
        "-f",
        "--upload-pack=id",
        "main..HEAD",
        "HEAD@{0}",
        "main;id",
        "main branch",
        "HEAD:foo",
        "ref\n--evil",
    ):
        with pytest.raises(GitSourceError):
            validate_git_ref(bad)


def test_read_file_at_git_ref_and_git_snapshot_rpc(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not installed")

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

    src = repo / "calc.py"
    src.write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v1"], cwd=repo, check=True)

    # Modify working copy to v2
    src.write_text("def f(x):\n    return x * x + 1\n", encoding="utf-8")

    text, label = read_file_at_git_ref(src, "HEAD")
    assert label == "git:HEAD"
    assert "return x + 1" in text

    # Outside repo fails cleanly
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(GitSourceError):
        read_file_at_git_ref(outside, "HEAD")

    # RPC git_snapshot compiles HEAD via stdlib python-dis
    srv = RpcServer()
    out = io.BytesIO()
    req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "git_snapshot",
                "params": {
                    "source_path": str(src),
                    "ref": "HEAD",
                    "compiler_id": "python-dis",
                    "filetype": "python",
                },
            }
        ).encode("utf-8")
        + b"\n"
    )
    srv.handle_line(req, out)
    deadline = time.monotonic() + 5.0
    while not out.getvalue() and time.monotonic() < deadline:
        time.sleep(0.01)
    for t in list(srv._threads):
        t.join(timeout=2.0)
    resp = json.loads(out.getvalue().decode("utf-8"))
    assert resp["id"] == 21
    assert resp["result"]["ok"] is True
    assert resp["result"]["label"] == "git:HEAD"
    assert resp["result"]["instruction_count"] > 0


def test_validate_symbol_name_and_parse_nm_symbols() -> None:
    assert validate_symbol_name("square") == "square"
    assert validate_symbol_name("_Z6squarei") == "_Z6squarei"

    for bad in ("", "   ", "--evil", "-d", "sym\n--flag", "a" * 600):
        with pytest.raises(BinaryInspectError):
            validate_symbol_name(bad)

    nm_out = (
        "0000000000000000 0000000000000010 T _Z6squarei\n"
        "0000000000000020 0000000000000008 t helper\n"
        "0000000000000000 0000000000000004 D global_var\n"
        "0000000000000004 0000000000000004 B bss_var\n"
    )
    syms = parse_nm_symbols(nm_out, demangle=False)
    assert len(syms) == 2
    assert syms[0].name == "_Z6squarei"
    assert syms[0].size == 16
    assert syms[1].name == "helper"
    assert syms[1].sym_type == "t"


def test_binary_inspect_live_object_file_and_rpc(tmp_path: Path) -> None:
    cc = shutil.which("clang") or shutil.which("gcc")
    nm = shutil.which("llvm-nm") or shutil.which("nm")
    objd = shutil.which("llvm-objdump") or shutil.which("objdump")
    if not (cc and nm and objd):
        pytest.skip("C compiler, nm, or objdump not installed")

    src = tmp_path / "sample.c"
    obj = tmp_path / "sample.o"
    src.write_text("int add_two(int a, int b) { return a + b; }\n", encoding="utf-8")
    subprocess.run([cc, "-O2", "-g1", "-c", str(src), "-o", str(obj)], check=True)

    sym_res = list_binary_symbols(obj, timeout_ms=60_000)
    assert sym_res.ok is True
    assert sym_res.mode == "symbols"
    names = [s.name for s in sym_res.symbols]
    assert any("add_two" in n for n in names)

    target_sym = next(n for n in names if "add_two" in n)
    dis_res = disassemble_binary_symbol(obj, target_sym, timeout_ms=60_000)
    assert dis_res.ok is True
    assert dis_res.mode == "disasm"
    assert len(dis_res.lines) >= 2

    # RPC inspect_binary (both symbol list and single-symbol disassembly)
    srv = RpcServer()
    out1 = io.BytesIO()
    srv.handle_line(
        (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 31,
                    "method": "inspect_binary",
                    "params": {"path": str(obj)},
                }
            ).encode("utf-8")
            + b"\n"
        ),
        out1,
    )
    deadline = time.monotonic() + 5.0
    while not out1.getvalue() and time.monotonic() < deadline:
        time.sleep(0.01)
    for t in list(srv._threads):
        t.join(timeout=2.0)
    r1 = json.loads(out1.getvalue().decode("utf-8"))
    assert r1["result"]["ok"] is True
    assert r1["result"]["mode"] == "symbols"

    out2 = io.BytesIO()
    srv.handle_line(
        (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 32,
                    "method": "inspect_binary",
                    "params": {"path": str(obj), "symbol": target_sym},
                }
            ).encode("utf-8")
            + b"\n"
        ),
        out2,
    )
    deadline = time.monotonic() + 5.0
    while not out2.getvalue() and time.monotonic() < deadline:
        time.sleep(0.01)
    for t in list(srv._threads):
        t.join(timeout=2.0)
    r2 = json.loads(out2.getvalue().decode("utf-8"))
    assert r2["result"]["ok"] is True
    assert r2["result"]["mode"] == "disasm"
    assert len(r2["result"]["lines"]) >= 2

    # Missing file returns ok=False cleanly
    missing = list_binary_symbols(tmp_path / "does_not_exist.o")
    assert missing.ok is False
