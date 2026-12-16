"""Robustness tests for the ``vice serve`` NDJSON JSON-RPC worker (#174)."""

from __future__ import annotations

import io
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core import rpc as rpc_mod
from vice_core.adapters.custom import CustomAdapter
from vice_core.config import CustomCompilerConfig, WorkspaceTrustStore
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.rpc import (
    ERR_CANCELLED,
    ERR_INTERNAL,
    ERR_INVALID_PARAMS,
    ERR_INVALID_REQUEST,
    RpcServer,
)
from vice_core.schema import VALID_ERROR_KINDS, CompilationResult, CompileRequest, CompilerInfo


class _ThreadSafeBuffer(io.BytesIO):
    """BytesIO guarded by a lock so tests can poll it while worker threads write."""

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


def _wait_for(buf: _ThreadSafeBuffer, count: int, timeout: float = 5.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msgs = buf.messages()
        if len(msgs) >= count:
            return msgs
        time.sleep(0.01)
    return buf.messages()


def _req(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj).encode("utf-8") + b"\n"


class _SlowDetectAdapter(CustomAdapter):
    """Custom adapter whose availability probe blocks (simulates a slow toolchain probe)."""

    def __init__(self, delay: float) -> None:
        super().__init__(
            CustomCompilerConfig(
                id="slow_probe",
                name="Slow Probe",
                executable=sys.executable,
                args=["-c", "print('x')"],
                languages=("cpp",),
                parser="passthrough",
            )
        )
        self._delay = delay

    def detect(self) -> Any:
        time.sleep(self._delay)
        return super().detect()


def _server(tmp_path: Path, reg: CompilerRegistry | None = None) -> RpcServer:
    return RpcServer(
        registry=reg or CompilerRegistry(load_defaults=False),
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )


def test_injected_exception_yields_internal_error_and_server_keeps_serving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(tmp_path)
    target = tmp_path / ".vice.toml"
    target.write_text("flags = []\n", encoding="utf-8")

    def _boom(_path: Path) -> str:
        raise PermissionError("denied")

    monkeypatch.setattr(server._trust_store, "trust", _boom)
    requests = (
        _req({"jsonrpc": "2.0", "id": 1, "method": "trust", "params": {"path": str(target)}})
        + _req({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        + _req({"jsonrpc": "2.0", "id": 3, "method": "shutdown"})
    )
    out = io.BytesIO()
    assert server.serve(io.BytesIO(requests), out) == 0
    msgs = {m["id"]: m for m in (json.loads(x) for x in out.getvalue().splitlines())}
    assert msgs[1]["error"]["code"] == ERR_INTERNAL
    assert "PermissionError" in msgs[1]["error"]["message"]
    assert msgs[2]["result"]["pong"] is True
    assert msgs[3]["result"]["ok"] is True


def test_worker_exception_yields_internal_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(tmp_path)

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("worker exploded")

    monkeypatch.setattr(rpc_mod, "compile_source", _boom)
    out = _ThreadSafeBuffer()
    server.handle_line(
        _req({"jsonrpc": "2.0", "id": 7, "method": "compile", "params": {"source_text": "x"}}),
        out,
    )
    msgs = _wait_for(out, 1)
    assert msgs[0]["id"] == 7
    assert msgs[0]["error"]["code"] == ERR_INTERNAL
    assert "worker exploded" in msgs[0]["error"]["message"]


def test_notifications_never_produce_output(tmp_path: Path) -> None:
    server = _server(tmp_path)
    out = io.BytesIO()
    for msg in (
        {"jsonrpc": "2.0", "method": "does_not_exist"},
        {"jsonrpc": "2.0", "method": "cancel", "params": {"pane_id": "p"}},
        {"jsonrpc": "2.0", "method": "trust", "params": {}},
        {"jsonrpc": "2.0", "method": "ping"},
        {"jsonrpc": "2.0", "method": "diff", "params": {"left_lines": 1}},
        {"jsonrpc": "2.0", "method": "opt_pipeline", "params": {"source_text": 3}},
        {"jsonrpc": "2.0", "method": "compile", "params": {"source_text": 3}},
        {"jsonrpc": "2.0", "method": "ping", "params": []},
    ):
        assert server.handle_line(_req(msg), out) is True
    time.sleep(0.05)
    assert out.getvalue() == b""

    # A request with an explicit id still gets an error reply.
    server.handle_line(_req({"jsonrpc": "2.0", "id": 9, "method": "does_not_exist"}), out)
    assert json.loads(out.getvalue())["id"] == 9


def test_unparseable_and_invalid_messages_still_reply_with_null_id(tmp_path: Path) -> None:
    server = _server(tmp_path)
    out = io.BytesIO()
    server.handle_line(b"[1, 2]\n", out)
    server.handle_line(b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n', out)
    msgs = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [m["error"]["code"] for m in msgs] == [ERR_INVALID_REQUEST, ERR_INVALID_REQUEST]
    assert all(m["id"] is None for m in msgs)


@pytest.mark.parametrize("name", ["changed_only", "strip_metadata", "demangle"])
def test_opt_pipeline_rejects_non_boolean_flags(tmp_path: Path, name: str) -> None:
    server = _server(tmp_path)
    out = io.BytesIO()
    server.handle_line(
        _req(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "opt_pipeline",
                "params": {"source_text": "int f(){return 0;}", name: "false"},
            }
        ),
        out,
    )
    msg = json.loads(out.getvalue())
    assert msg["error"]["code"] == ERR_INVALID_PARAMS
    assert name in msg["error"]["message"]


def test_list_compilers_runs_off_reader_thread_and_honours_cancel(tmp_path: Path) -> None:
    reg = CompilerRegistry(load_defaults=False)
    reg.register(_SlowDetectAdapter(delay=0.6))
    server = _server(tmp_path, reg)
    out = _ThreadSafeBuffer()

    start = time.monotonic()
    server.handle_line(_req({"jsonrpc": "2.0", "id": 1, "method": "list_compilers"}), out)
    server.handle_line(
        _req({"jsonrpc": "2.0", "id": 2, "method": "cancel", "params": {"request_id": 1}}), out
    )
    # The reader thread was not blocked by the slow probe.
    assert time.monotonic() - start < 0.4
    first = out.messages()
    assert first and first[0]["id"] == 2 and first[0]["result"]["cancelled"] is True

    msgs = {m["id"]: m for m in _wait_for(out, 2)}
    assert msgs[1]["error"]["code"] == ERR_CANCELLED


def test_health_is_async_and_completes_through_shutdown(tmp_path: Path) -> None:
    reg = CompilerRegistry(load_defaults=False)
    reg.register(_SlowDetectAdapter(delay=0.2))
    server = _server(tmp_path, reg)
    requests = _req({"jsonrpc": "2.0", "id": "h", "method": "health"}) + _req(
        {"jsonrpc": "2.0", "id": "s", "method": "shutdown"}
    )
    out = _ThreadSafeBuffer()
    assert server.serve(io.BytesIO(requests), out) == 0
    msgs = {m["id"]: m for m in out.messages()}
    assert msgs["s"]["result"]["ok"] is True
    assert msgs["h"]["result"]["compilers"][0]["id"] == "slow_probe"


def test_shutdown_uses_single_join_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rpc_mod, "SHUTDOWN_JOIN_DEADLINE_S", 0.3)
    monkeypatch.setattr(rpc_mod, "SHUTDOWN_FINISH_DEADLINE_S", 0.3)
    server = _server(tmp_path)
    release = threading.Event()
    out = _ThreadSafeBuffer()
    for idx in range(4):
        server._spawn_job(
            out,
            idx,
            f"pane-{idx}",
            lambda _job: release.wait(5.0),
            "cancelled",
            finish_on_shutdown=True,
        )
    start = time.monotonic()
    server.serve(io.BytesIO(b""), out)
    elapsed = time.monotonic() - start
    release.set()
    # Four sequential per-thread timeouts would take >= 1.2 s.
    assert elapsed < 0.9


def test_cancelled_run_reports_cancelled_error_kind(tmp_path: Path) -> None:
    assert "cancelled" in VALID_ERROR_KINDS
    reg = CompilerRegistry(load_defaults=False)
    reg.register(
        CustomAdapter(
            CustomCompilerConfig(
                id="echo",
                name="Echo",
                executable=sys.executable,
                args=["-c", "import sys; print(sys.stdin.read())"],
                languages=("cpp",),
                parser="passthrough",
            )
        )
    )
    cancel = threading.Event()
    cancel.set()
    res = compile_source(
        CompileRequest(source_text="nop", compiler_id="echo"),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        cancel_event=cancel,
    )
    assert res.ok is False
    assert res.error_kind == "cancelled"
    assert CompilationResult.from_dict(res.to_dict()).error_kind == "cancelled"


def test_cancelled_error_kind_schema_round_trip() -> None:
    res = CompilationResult.failure(
        compiler=CompilerInfo(id="x", executable="x"), error_kind="cancelled"
    )
    assert CompilationResult.from_json(res.to_json()).error_kind == "cancelled"
