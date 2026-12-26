"""Unit tests for parallel compiler matrix runner, RPC, CLI & cancellation (#269)."""

from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core import cli, matrix
from vice_core.config import WorkspaceTrustStore
from vice_core.matrix import (
    MatrixEntrySpec,
    format_matrix_markdown,
    format_matrix_text,
    run_compiler_matrix,
)
from vice_core.registry import CompilerRegistry
from vice_core.rpc import RpcServer
from vice_core.schema import AsmLine, CompilationResult, CompileRequest, CompilerInfo


def _make_result(
    compiler_id: str, insns: int, *, ok: bool = True, mca_lines: tuple[str, ...] = ()
) -> CompilationResult:
    comp = CompilerInfo(id=compiler_id, executable=compiler_id, version="1.0", target="x86_64")
    if not ok:
        return CompilationResult.failure(compiler=comp, error_kind="compile_error")
    if mca_lines:
        return CompilationResult(
            ok=True,
            compiler=comp,
            files=("<stdin>",),
            lines=tuple(AsmLine(i + 1, t, "instruction") for i, t in enumerate(mca_lines)),
        )
    lines = [AsmLine(i + 1, "  nop", "instruction", 0, 1) for i in range(insns)]
    if insns >= 2:
        lines[0] = AsmLine(1, "  call foo", "instruction", 0, 1)
    return CompilationResult(ok=True, compiler=comp, files=("<stdin>",), lines=tuple(lines))


def test_run_compiler_matrix_parallel_best_worst_and_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vice_core.runner import CapturedRun

    started = threading.Barrier(2, timeout=2.0)
    mca_inputs: list[str] = []

    def fake_compile(req: CompileRequest, **_: object) -> CompilationResult:
        assert req.compiler_id != "llvm-mca"
        if req.compiler_id in ("gcc", "clang"):
            started.wait()
        if req.compiler_id == "gcc":
            return _make_result("gcc", 4)
        if req.compiler_id == "clang":
            return _make_result("clang", 2)
        return _make_result(req.compiler_id, 0, ok=False)

    def fake_mca(argv: list[str], *, stdin_bytes: bytes | None = None, **_: object) -> CapturedRun:
        assert argv[0] == "/fake/llvm-mca"
        mca_inputs.append((stdin_bytes or b"").decode("utf-8"))
        return CapturedRun(
            exit_code=0,
            stdout_bytes=b"Iterations: 100\nBlock RThroughput: 1.5\nIPC: 2.0\n",
            stderr_bytes=b"",
        )

    monkeypatch.setattr(matrix, "find_llvm_tool", lambda names: "/fake/llvm-mca")
    monkeypatch.setattr(matrix, "run_captured_subprocess", fake_mca)

    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml", load_plugins=False)
    report = run_compiler_matrix(
        "int f() { return 0; }\n",
        [
            MatrixEntrySpec("gcc", ("-O2",)),
            MatrixEntrySpec("clang", ("-O3",)),
            MatrixEntrySpec("broken"),
        ],
        include_mca=True,
        registry=reg,
        compile_fn=fake_compile,
    )
    assert report.ok is True
    assert report.best_index == 1  # clang: 2 insns
    assert report.worst_index == 0  # gcc: 4 insns
    assert report.entries[2].ok is False and report.entries[2].error == "compile_error"
    assert len(mca_inputs) == 2

    data = report.to_dict()
    assert data["entries"][1]["metrics"]["instruction_count"] == 2
    assert data["entries"][1]["metrics"]["mca"]["block_rthroughput"] == 1.5

    txt = format_matrix_text(report)
    assert "* clang -O3" in txt and "! gcc -O2" in txt and "RThr" in txt
    md = format_matrix_markdown(report)
    assert "`clang -O3` (best)" in md and "`gcc -O2` (worst)" in md and "compile_error" in md


def test_run_compiler_matrix_cancellation() -> None:
    cancel = threading.Event()

    def slow_compile(req: CompileRequest, **kwargs: object) -> CompilationResult:
        ev = kwargs.get("cancel_event")
        assert isinstance(ev, threading.Event)
        if req.compiler_id == "fast":
            cancel.set()
            return _make_result("fast", 1)
        for _ in range(50):
            if ev.is_set():
                return CompilationResult.failure(
                    compiler=CompilerInfo(id=req.compiler_id, executable=req.compiler_id),
                    error_kind="cancelled",
                )
            time.sleep(0.01)
        return _make_result(req.compiler_id, 5)

    report = run_compiler_matrix(
        "int x;\n",
        [MatrixEntrySpec("fast"), MatrixEntrySpec("slow")],
        cancel_event=cancel,
        compile_fn=slow_compile,
    )
    assert report.cancelled is True and report.ok is False
    assert report.entries[1].error == "cancelled"


def test_rpc_compile_matrix_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        matrix,
        "compile_source",
        lambda req, **_: _make_result(req.compiler_id, 3 if req.compiler_id == "gcc" else 1),
    )
    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml", load_plugins=False)
    srv = RpcServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    in_buf = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "compile_matrix",
                "params": {
                    "pane_id": "m1",
                    "source_text": "int f(){return 0;}",
                    "compilers": ["gcc", {"compiler_id": "clang", "extra_args": ["-O3"]}],
                },
            }
        ).encode("utf-8")
        + b"\n"
    )
    out = io.BytesIO()
    srv.handle_line(in_buf, out)
    deadline = time.monotonic() + 5.0
    while not out.getvalue() and time.monotonic() < deadline:
        time.sleep(0.01)
    for t in list(srv._threads):
        t.join(timeout=2.0)
    resp = json.loads(out.getvalue().decode("utf-8"))
    assert resp["result"]["ok"] is True
    assert resp["result"]["best_index"] == 1
    assert resp["result"]["worst_index"] == 0

    bad_params: list[dict[str, Any]] = [
        {"compilers": ["gcc"]},
        {"source_text": "int x;", "compilers": "gcc"},
        {"source_text": "int x;", "compilers": []},
        {"source_text": "int x;", "compilers": [{"compiler_id": "   "}]},
        {"source_text": "int x;", "compilers": [{"compiler_id": "gcc", "label": {"bad": 1}}]},
        {"source_text": "int x;", "preset": 123},
        {"source_text": "int x;", "pane_id": 42, "compilers": ["gcc"]},
    ]
    for idx, bp in enumerate(bad_params, start=2):
        err_out = io.BytesIO()
        req = json.dumps(
            {"jsonrpc": "2.0", "id": idx, "method": "compile_matrix", "params": bp}
        ).encode("utf-8")
        srv.handle_line(req + b"\n", err_out)
        err_resp = json.loads(err_out.getvalue().decode("utf-8"))
        assert err_resp["error"]["code"] == -32602, f"Expected -32602 for {bp}: {err_resp}"


@pytest.mark.parametrize("fmt", ["text", "json", "markdown"])
def test_cli_matrix_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any, fmt: str
) -> None:
    src = tmp_path / "a.cpp"
    src.write_text("int f() { return 0; }\n", encoding="utf-8")
    monkeypatch.setattr(
        matrix,
        "compile_source",
        lambda req, **_: _make_result(req.compiler_id, 5 if req.compiler_id == "gcc" else 2),
    )
    rc = cli.main(["matrix", str(src), "--compilers", "gcc,clang", "--format", fmt])
    assert rc == 0
    out = capsys.readouterr().out
    if fmt == "json":
        payload = json.loads(out)
        assert payload["best_index"] == 1 and payload["worst_index"] == 0
    elif fmt == "markdown":
        assert "| Compiler | Insns |" in out
    else:
        assert "* clang" in out and "! gcc" in out
