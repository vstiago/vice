"""Unit and end-to-end stdio tests for vice CLI and binary NDJSON JSON-RPC worker."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from vice_core.adapters.custom import CustomAdapter
from vice_core.config import CustomCompilerConfig, WorkspaceTrustStore
from vice_core.registry import CompilerRegistry
from vice_core.rpc import ERR_CANCELLED, ERR_METHOD_NOT_FOUND, ERR_PARSE, RpcServer
from vice_core.schema import SCHEMA_VERSION, CompilationResult

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC_DIR = REPO_ROOT / "src"


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)
    return env


def test_rpc_ping_health_list_and_errors(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml")
    server = RpcServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    requests = (
        b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"health"}\n'
        b'{"jsonrpc":"2.0","id":3,"method":"list_compilers"}\n'
        b'{"jsonrpc":"2.0","id":4,"method":"does_not_exist"}\n'
        b"not valid json\n"
        b'{"jsonrpc":"2.0","id":5,"method":"shutdown"}\n'
    )
    out = io.BytesIO()
    exit_code = server.serve(io.BytesIO(requests), out)
    assert exit_code == 0

    raw_bytes = out.getvalue()
    # Strict NDJSON LF framing (no Windows CRLF corruption).
    assert b"\r\n" not in raw_bytes
    responses = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines()]
    assert len(responses) == 6

    assert responses[0]["id"] == 1
    assert responses[0]["result"]["pong"] is True
    assert responses[0]["result"]["schema_version"] == SCHEMA_VERSION

    assert responses[1]["id"] == 2
    assert "compilers" in responses[1]["result"]
    assert "demanglers" in responses[1]["result"]

    assert responses[2]["id"] == 3
    assert isinstance(responses[2]["result"]["compilers"], list)

    assert responses[3]["id"] == 4
    assert responses[3]["error"]["code"] == ERR_METHOD_NOT_FOUND

    assert responses[4]["error"]["code"] == ERR_PARSE

    assert responses[5]["id"] == 5
    assert responses[5]["result"]["ok"] is True


def test_rpc_cancels_superseded_pane_compile(tmp_path: Path) -> None:
    reg = CompilerRegistry(load_defaults=False)
    reg.register(
        CustomAdapter(
            CustomCompilerConfig(
                id="slow_echo",
                name="Slow Echo",
                executable=sys.executable,
                args=[
                    "-c",
                    "import sys, time; txt = sys.stdin.read().strip(); "
                    "time.sleep(2.0 if txt == 'slow' else 0.0); "
                    "print('fn:\\n\\tnop\\n' + txt)",
                ],
                languages=("cpp",),
                parser="passthrough",
            )
        )
    )
    server = RpcServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    out = io.BytesIO()
    # First request starts a 2-second compile on pane-1.
    server.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "compile",
                "params": {"pane_id": "pane-1", "compiler_id": "slow_echo", "source_text": "slow"},
            }
        ).encode("utf-8")
        + b"\n",
        out,
    )
    time.sleep(0.1)
    # Second request on the SAME pane-1 supersedes and cancels request 10 immediately.
    server.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "compile",
                "params": {"pane_id": "pane-1", "compiler_id": "slow_echo", "source_text": "fast"},
            }
        ).encode("utf-8")
        + b"\n",
        out,
    )
    # Wait for both workers to finish.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        lines = out.getvalue().decode("utf-8").splitlines()
        if len(lines) >= 2:
            break
        time.sleep(0.02)

    responses = {
        msg["id"]: msg
        for msg in (json.loads(line) for line in out.getvalue().decode("utf-8").splitlines())
    }
    assert 10 in responses and 11 in responses
    assert responses[10]["error"]["code"] == ERR_CANCELLED
    assert responses[11]["result"]["ok"] is True
    assert responses[11]["result"]["lines"][2]["text"] == "fast"


def test_zero_install_cli_and_serve_subprocess_e2e() -> None:
    """Verify `python -m vice_core` works directly via PYTHONPATH with zero pip install."""
    # 1. list-compilers --format json
    proc = subprocess.run(
        [sys.executable, "-m", "vice_core", "list-compilers", "--format", "json"],
        env=_subprocess_env(),
        capture_output=True,
        timeout=5.0,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    data = json.loads(proc.stdout.decode("utf-8"))
    assert "compilers" in data

    # 2. Persistent `vice serve` binary NDJSON stdio round-trip
    serve_proc = subprocess.Popen(
        [sys.executable, "-m", "vice_core", "serve"],
        env=_subprocess_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert serve_proc.stdin is not None and serve_proc.stdout is not None
    serve_proc.stdin.write(b'{"jsonrpc":"2.0","id":"p1","method":"ping"}\n')
    serve_proc.stdin.flush()
    pong_raw = serve_proc.stdout.readline()
    assert b"\r\n" not in pong_raw
    assert json.loads(pong_raw.decode("utf-8"))["result"]["pong"] is True

    serve_proc.stdin.write(b'{"jsonrpc":"2.0","id":"s1","method":"shutdown"}\n')
    serve_proc.stdin.flush()
    shut_raw = serve_proc.stdout.readline()
    assert json.loads(shut_raw.decode("utf-8"))["result"]["ok"] is True
    serve_proc.wait(timeout=3.0)
    assert serve_proc.returncode == 0


def test_cli_compile_json_with_real_clang(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml")
    clang = reg.get("clang")
    if clang is None or not clang.detect().available:
        pytest.skip("clang not installed on this machine")

    src = REPO_ROOT / "tests/fixtures/sources/math_cpp.cpp"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "vice_core",
            "compile",
            str(src),
            "--compiler",
            "clang",
            "--args",
            "-O2",
            "--timeout-ms",
            "30000",
            "--format",
            "json",
        ],
        env=_subprocess_env(),
        capture_output=True,
        timeout=35.0,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    result = CompilationResult.from_json(proc.stdout.decode("utf-8"))
    assert result.ok is True
    assert result.schema_version == SCHEMA_VERSION
    assert result.stats.instruction_count > 0
    assert any("square" in line.text for line in result.lines)
