"""Unit tests for async RPC offloading, strict validation, caps & matrix accuracy (#350)."""

from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core import (
    binary_inspect,
    binary_size,
    cli,
    git_source,
    matrix,
    profile,
    rpc,
)
from vice_core.adapters.base import CompilerDescriptor
from vice_core.config import WorkspaceTrustStore
from vice_core.matrix import (
    MAX_MATRIX_ENTRIES,
    MatrixEntrySpec,
    run_compiler_matrix,
    select_default_matrix_compilers,
)
from vice_core.registry import CompilerRegistry
from vice_core.rpc import (
    ERR_BUSY,
    ERR_CANCELLED,
    ERR_INVALID_PARAMS,
    MAX_OPT_PIPELINE_PASSES,
    MAX_OPT_PIPELINE_TIMEOUT_MS,
    MIN_OPT_PIPELINE_PASSES,
    MIN_OPT_PIPELINE_TIMEOUT_MS,
    RpcServer,
)
from vice_core.runner import CapturedRun
from vice_core.schema import AsmLine, CompilationResult, CompileRequest, CompilerInfo


class _ThreadSafeBuffer(io.BytesIO):
    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()

    def write(self, data: Any) -> int:
        with self._lock:
            return super().write(data)

    def messages(self) -> list[dict[str, Any]]:
        with self._lock:
            raw = self.getvalue()
        return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line]


def _req(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj).encode("utf-8") + b"\n"


def _wait_for(buf: _ThreadSafeBuffer, count: int, timeout: float = 5.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msgs = buf.messages()
        if len(msgs) >= count:
            return msgs
        time.sleep(0.01)
    return buf.messages()


def _server(
    tmp_path: Path,
    *,
    registry: CompilerRegistry | None = None,
    max_concurrent_jobs: int = 16,
) -> RpcServer:
    return RpcServer(
        registry=registry or CompilerRegistry(load_defaults=False),
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        max_concurrent_jobs=max_concurrent_jobs,
    )


class _DummyAdapter:
    def __init__(self, adapter_id: str, languages: tuple[str, ...], *, available: bool = True):
        self._id = adapter_id
        self._languages = languages
        self._available = available
        self.detect_calls = 0

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._id

    @property
    def languages(self) -> tuple[str, ...]:
        return self._languages

    def detect(self) -> CompilerDescriptor:
        self.detect_calls += 1
        return CompilerDescriptor(
            id=self._id,
            name=self._id,
            executable=self._id,
            languages=self._languages,
            available=self._available,
            source="builtin",
        )


def _assert_ping_and_cancel_responsive(
    server: RpcServer,
    method: str,
    params: dict[str, Any],
    started: threading.Event,
    release: threading.Event,
    cancel_seen: threading.Event,
) -> None:
    out = _ThreadSafeBuffer()
    t0 = time.monotonic()
    server.handle_line(_req({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}), out)
    assert started.wait(timeout=2.0), f"{method} did not enter worker"

    # ping must reply immediately while the worker is blocked.
    server.handle_line(_req({"jsonrpc": "2.0", "id": 2, "method": "ping"}), out)
    # cancel must reply immediately and set the job's cancel_event.
    server.handle_line(
        _req({"jsonrpc": "2.0", "id": 3, "method": "cancel", "params": {"request_id": 1}}),
        out,
    )
    assert time.monotonic() - t0 < 1.0
    release.set()

    msgs = {m["id"]: m for m in _wait_for(out, 3)}
    assert msgs[2]["result"]["pong"] is True
    assert msgs[3]["result"]["cancelled"] is True
    assert cancel_seen.is_set(), f"{method} did not receive cancel_event"
    assert msgs[1]["error"]["code"] == ERR_CANCELLED


def test_git_snapshot_is_async_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    cancel_seen = threading.Event()

    def slow_git(
        file_path: str | Path,
        ref: str = "HEAD",
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Any = None,
        **_: Any,
    ) -> tuple[str, str]:
        _ = (file_path, ref, on_process_start)
        started.set()
        release.wait(timeout=5.0)
        if cancel_event is not None and cancel_event.is_set():
            cancel_seen.set()
        return "int f() { return 0; }\n", "git:HEAD"

    monkeypatch.setattr(git_source, "read_file_at_git_ref", slow_git)
    srv = _server(tmp_path)
    _assert_ping_and_cancel_responsive(
        srv,
        "git_snapshot",
        {"source_path": str(tmp_path / "a.c"), "ref": "HEAD"},
        started,
        release,
        cancel_seen,
    )


def test_inspect_binary_is_async_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    cancel_seen = threading.Event()

    def slow_list(
        bin_path: str | Path,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Any = None,
        **_: Any,
    ) -> Any:
        _ = on_process_start
        started.set()
        release.wait(timeout=5.0)
        if cancel_event is not None and cancel_event.is_set():
            cancel_seen.set()
        return binary_inspect.BinaryInspectResult(ok=True, path=str(bin_path), mode="symbols")

    monkeypatch.setattr(binary_inspect, "list_binary_symbols", slow_list)
    srv = _server(tmp_path)
    _assert_ping_and_cancel_responsive(
        srv,
        "inspect_binary",
        {"path": str(tmp_path / "a.o")},
        started,
        release,
        cancel_seen,
    )


def test_profile_overlay_is_async_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vice_core.parsers.profile import ParsedProfile

    started = threading.Event()
    release = threading.Event()
    cancel_seen = threading.Event()

    def slow_profile(
        path: str | Path,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Any = None,
        **_: Any,
    ) -> ParsedProfile:
        _ = (path, on_process_start)
        started.set()
        release.wait(timeout=5.0)
        if cancel_event is not None and cancel_event.is_set():
            cancel_seen.set()
        return ParsedProfile(format="csv", samples=())

    monkeypatch.setattr(profile, "load_profile_file", slow_profile)
    srv = _server(tmp_path)
    _assert_ping_and_cancel_responsive(
        srv,
        "profile_overlay",
        {"path": str(tmp_path / "prof.csv"), "workspace_root": str(tmp_path)},
        started,
        release,
        cancel_seen,
    )


def test_size_report_is_async_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    cancel_seen = threading.Event()

    def slow_size(
        raw_path: str | Path,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Any = None,
        **_: Any,
    ) -> Any:
        _ = on_process_start
        started.set()
        release.wait(timeout=5.0)
        if cancel_event is not None and cancel_event.is_set():
            cancel_seen.set()
        return binary_size.SizeReport(ok=True, path=str(raw_path))

    monkeypatch.setattr(binary_size, "analyze_binary_size", slow_size)
    srv = _server(tmp_path)
    _assert_ping_and_cancel_responsive(
        srv,
        "size_report",
        {"path": str(tmp_path / "a.elf"), "workspace_root": str(tmp_path)},
        started,
        release,
        cancel_seen,
    )


def test_compile_matrix_default_discovery_is_async_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()
    cancel_seen = threading.Event()

    def slow_select(registry: CompilerRegistry, **_: Any) -> list[str]:
        _ = registry
        started.set()
        release.wait(timeout=5.0)
        return ["clang"]

    def fake_run(
        source_text: str,
        entries: Any,
        *,
        cancel_event: threading.Event | None = None,
        **_: Any,
    ) -> matrix.MatrixReport:
        _ = (source_text, entries)
        if cancel_event is not None and cancel_event.is_set():
            cancel_seen.set()
        return matrix.MatrixReport(ok=False, entries=(), cancelled=True)

    monkeypatch.setattr(matrix, "select_default_matrix_compilers", slow_select)
    monkeypatch.setattr(matrix, "run_compiler_matrix", fake_run)
    srv = _server(tmp_path)
    _assert_ping_and_cancel_responsive(
        srv,
        "compile_matrix",
        {"source_text": "int f() { return 0; }\n", "filetype": "c"},
        started,
        release,
        cancel_seen,
    )


def test_strict_bool_and_int_validation_and_opt_pipeline_clamping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv = _server(tmp_path)

    # 1. git_snapshot rejects string boolean demangle.
    for bad_demangle in ("false", "true", 1, 0):
        out = io.BytesIO()
        srv.handle_line(
            _req(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "git_snapshot",
                    "params": {"source_path": "a.c", "demangle": bad_demangle},
                }
            ),
            out,
        )
        assert json.loads(out.getvalue())["error"]["code"] == ERR_INVALID_PARAMS

    # 2. Integer validators reject booleans and non-ints.
    for method, params in (
        ("opt_pipeline", {"source_text": "int x;", "max_passes": True}),
        ("opt_pipeline", {"source_text": "int x;", "timeout_ms": False}),
        ("opt_pipeline", {"source_text": "int x;", "max_passes": "10"}),
        ("cfg_layout", {"lines": ["ret"], "max_lanes": True}),
        ("cfg_layout", {"lines": ["ret"], "max_lanes": "4"}),
        ("inspect_binary", {"path": "a.o", "max_lines": True}),
        ("inspect_binary", {"path": "a.o", "max_lines": "500"}),
        ("compile_matrix", {"source_text": "int x;", "timeout_ms": True}),
        ("profile_overlay", {"path": "p.csv", "top_n": True}),
    ):
        out = io.BytesIO()
        srv.handle_line(_req({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}), out)
        assert json.loads(out.getvalue())["error"]["code"] == ERR_INVALID_PARAMS, (method, params)

    # 3. opt_pipeline clamps max_passes and timeout_ms to safe bounds.
    captured: list[dict[str, Any]] = []

    class _FakeOptResult:
        def to_dict(self) -> dict[str, Any]:
            return {"ok": True, "passes": []}

    def fake_opt(**kwargs: Any) -> _FakeOptResult:
        captured.append(dict(kwargs))
        return _FakeOptResult()

    monkeypatch.setattr(rpc, "run_opt_pipeline", fake_opt)
    out = _ThreadSafeBuffer()
    srv.handle_line(
        _req(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "opt_pipeline",
                "params": {"source_text": "int x;", "max_passes": 999999, "timeout_ms": 9999999},
            }
        ),
        out,
    )
    srv.handle_line(
        _req(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "opt_pipeline",
                "params": {"source_text": "int x;", "max_passes": -5, "timeout_ms": 1},
            }
        ),
        out,
    )
    msgs = _wait_for(out, 2)
    assert len(msgs) == 2
    by_max = sorted((c["max_passes"], c["timeout_ms"]) for c in captured)
    assert by_max == [
        (MIN_OPT_PIPELINE_PASSES, MIN_OPT_PIPELINE_TIMEOUT_MS),
        (MAX_OPT_PIPELINE_PASSES, MAX_OPT_PIPELINE_TIMEOUT_MS),
    ]

    # 4. handlers dispatch dict is built once in __init__.
    assert srv._handlers is srv._handlers
    assert "ping" in srv._handlers and "size_report" in srv._handlers


def test_concurrent_job_cap_and_matrix_entry_cap(tmp_path: Path) -> None:
    release = threading.Event()
    entered = threading.Event()
    srv = _server(tmp_path, max_concurrent_jobs=1)
    out = _ThreadSafeBuffer()

    def blocker(_job: Any) -> dict[str, Any]:
        entered.set()
        release.wait(timeout=5.0)
        return {"ok": True}

    srv._spawn_job(out, 1, "pane-1", blocker, "cancelled")
    assert entered.wait(timeout=2.0)

    # A second distinct pane exceeds max_concurrent_jobs -> ERR_BUSY.
    srv._spawn_job(out, 2, "pane-2", lambda _j: {"ok": True}, "cancelled")
    # ping is NEVER blocked by job cap.
    srv.handle_line(_req({"jsonrpc": "2.0", "id": 3, "method": "ping"}), out)
    release.set()

    msgs = {m["id"]: m for m in _wait_for(out, 3)}
    assert msgs[2]["error"]["code"] == ERR_BUSY
    assert msgs[3]["result"]["pong"] is True
    assert msgs[1]["result"]["ok"] is True

    # Matrix entry cap enforced in RPC and matrix.py.
    too_many = ["clang"] * (MAX_MATRIX_ENTRIES + 1)
    err_out = io.BytesIO()
    srv.handle_line(
        _req(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "compile_matrix",
                "params": {"source_text": "int x;", "compilers": too_many},
            }
        ),
        err_out,
    )
    assert json.loads(err_out.getvalue())["error"]["code"] == ERR_INVALID_PARAMS

    with pytest.raises(ValueError, match="Too many matrix entries"):
        run_compiler_matrix(
            "int x;",
            [MatrixEntrySpec(compiler_id="clang") for _ in range(MAX_MATRIX_ENTRIES + 1)],
        )


def test_default_matrix_compilers_filtered_by_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    reg = CompilerRegistry(load_defaults=False)
    gcc = _DummyAdapter("gcc", ("c", "cpp"))
    clang = _DummyAdapter("clang", ("c", "cpp"))
    rustc = _DummyAdapter("rustc", ("rust",))
    go = _DummyAdapter("go", ("go",))
    for a in (gcc, clang, rustc, go):
        reg.register(a)

    assert select_default_matrix_compilers(reg, filetype="rust") == ["rustc"]
    assert rustc.detect_calls == 1
    assert gcc.detect_calls == 0 and clang.detect_calls == 0 and go.detect_calls == 0

    assert select_default_matrix_compilers(reg, source_path="main.go") == ["go"]
    assert select_default_matrix_compilers(reg, source_path="lib.cpp") == ["gcc", "clang"]

    # CLI _cmd_matrix also filters defaults by inferred source language.
    src = tmp_path / "main.rs"
    src.write_text("pub fn f() -> i32 { 0 }\n", encoding="utf-8")
    seen_entries: list[str] = []

    def fake_matrix_run(source_text: str, entries: Any, **_: Any) -> matrix.MatrixReport:
        _ = source_text
        seen_entries.extend(e.compiler_id for e in entries)
        return matrix.MatrixReport(ok=True, entries=())

    monkeypatch.setattr(cli, "CompilerRegistry", lambda: reg)
    monkeypatch.setattr(matrix, "run_compiler_matrix", fake_matrix_run)
    rc = cli.main(["matrix", str(src), "--format", "json"])
    assert rc == 0
    capsys.readouterr()
    assert seen_entries == ["rustc"]


def test_matrix_include_mca_analyzes_actual_compiled_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_calls: list[tuple[list[str], str]] = []

    def fake_compile(req: CompileRequest, **_: Any) -> CompilationResult:
        assert req.compiler_id != "llvm-mca"
        if req.compiler_id == "gcc":
            return CompilationResult(
                ok=True,
                compiler=CompilerInfo(
                    id="gcc", executable="gcc", version="13", target="x86_64-linux-gnu"
                ),
                files=("<stdin>",),
                lines=(AsmLine(1, "  mov eax, 1", "instruction", 0, 1),),
            )
        if req.compiler_id == "clang":
            return CompilationResult(
                ok=True,
                compiler=CompilerInfo(
                    id="clang", executable="clang", version="18", target="x86_64-linux-gnu"
                ),
                files=("<stdin>",),
                lines=(
                    AsmLine(1, "  xor eax, eax", "instruction", 0, 1),
                    AsmLine(2, "  ret", "instruction", 0, 1),
                ),
            )
        if req.compiler_id == "msvc":
            return CompilationResult(
                ok=True,
                compiler=CompilerInfo(
                    id="msvc", executable="cl.exe", version="19", target="x86_64-pc-windows-msvc"
                ),
                files=("<stdin>",),
                lines=(AsmLine(1, "  mov eax, 1", "instruction", 0, 1),),
            )
        return CompilationResult(
            ok=True,
            compiler=CompilerInfo(
                id="wasm", executable="wasm", version="1", target="wasm32-unknown-unknown"
            ),
            files=("<stdin>",),
            lines=(AsmLine(1, "  i32.const 1", "instruction", 0, 1),),
        )

    def fake_mca(argv: list[str], *, stdin_bytes: bytes | None = None, **_: Any) -> CapturedRun:
        text = (stdin_bytes or b"").decode("utf-8")
        seen_calls.append((argv, text))
        if "xor eax, eax" in text:
            return CapturedRun(
                exit_code=0,
                stdout_bytes=b"Iterations: 100\nBlock RThroughput: 0.5\nIPC: 3.0\n",
                stderr_bytes=b"",
            )
        return CapturedRun(
            exit_code=0,
            stdout_bytes=b"Iterations: 100\nBlock RThroughput: 2.0\nIPC: 1.0\n",
            stderr_bytes=b"",
        )

    monkeypatch.setattr(matrix, "find_llvm_tool", lambda names: "/usr/bin/llvm-mca")
    monkeypatch.setattr(matrix, "run_captured_subprocess", fake_mca)

    report = run_compiler_matrix(
        "int f() { return 0; }\n",
        [
            MatrixEntrySpec("gcc"),
            MatrixEntrySpec("clang"),
            MatrixEntrySpec("msvc"),
            MatrixEntrySpec("wasm"),
        ],
        syntax="intel",
        include_mca=True,
        compile_fn=fake_compile,
    )
    assert report.ok is True
    assert len(seen_calls) == 2  # msvc and wasm skipped cleanly
    gcc_mca = report.entries[0].metrics.mca if report.entries[0].metrics else None
    clang_mca = report.entries[1].metrics.mca if report.entries[1].metrics else None
    msvc_mca = report.entries[2].metrics.mca if report.entries[2].metrics else None
    wasm_mca = report.entries[3].metrics.mca if report.entries[3].metrics else None
    assert gcc_mca is not None and gcc_mca.block_rthroughput == 2.0
    assert clang_mca is not None and clang_mca.block_rthroughput == 0.5
    assert msvc_mca is None
    assert wasm_mca is None
    # Intel syntax marker prepended for x86 Intel asm sent to llvm-mca.
    assert all(text.startswith(".intel_syntax noprefix\n") for _, text in seen_calls)
    assert all("-mtriple=x86_64-linux-gnu" in argv for argv, _ in seen_calls)

    # Missing llvm-mca skips cleanly without error.
    monkeypatch.setattr(matrix, "find_llvm_tool", lambda names: None)
    report_no_mca = run_compiler_matrix(
        "int f() { return 0; }\n",
        [MatrixEntrySpec("gcc")],
        include_mca=True,
        compile_fn=fake_compile,
    )
    assert report_no_mca.ok is True
    assert report_no_mca.entries[0].metrics is not None
    assert report_no_mca.entries[0].metrics.mca is None
