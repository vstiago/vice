"""Scriptable fake ``vice serve`` worker for headless editor RPC robustness tests.

Usage as ``g:vice_python_cmd = [python, this_file]``. The bootstrap probe appends
``-c 'import sys; print(...)'`` and the worker launch appends
``-m vice_core serve``; both are handled here.

Behaviour is selected by the request method:

- ``ping``: normal single-line response.
- ``split``: response written in several chunks with pauses (partial NDJSON).
- ``garbage``: a non-JSON line and a JSON non-object, then the response.
- ``hold``: no reply yet; the id is stored.
- ``flush``: replies to every held id AND this request in ONE write.
- ``hang``: never replies.
- ``crash``: exits immediately with status 3.
- ``pid``: replies with the worker process id.
- ``shutdown``: replies ``{"ok": true}`` and exits 0.
- anything else: JSON-RPC ``-32601`` error.

Notifications (no ``id``) are recorded but never answered. When
``VICE_FAKE_IGNORE_TERM=1`` the worker ignores SIGTERM and stdin EOF, so it only
exits on an explicit ``shutdown`` request (used to detect orphaned workers).
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time


def _write(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _encode(obj: dict[str, object]) -> bytes:
    return json.dumps(obj).encode("utf-8") + b"\n"


def _result(req_id: object, result: object) -> bytes:
    return _encode({"jsonrpc": "2.0", "id": req_id, "result": result})


def main() -> int:
    args = sys.argv[1:]
    if "-c" in args:
        # Bootstrap version probe.
        print(sys.version_info[0], sys.version_info[1])
        return 0

    ignore_term = os.environ.get("VICE_FAKE_IGNORE_TERM") == "1"
    if ignore_term and hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

    held: list[object] = []
    while True:
        raw = sys.stdin.buffer.readline()
        if not raw:
            if ignore_term:
                time.sleep(30)
            return 0
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue
        req_id = msg["id"]
        method = msg.get("method")

        if method == "ping":
            _write(_result(req_id, {"pong": True}))
        elif method == "split":
            payload = _result(req_id, {"split": True, "text": "x" * 64})
            for i in range(0, len(payload), 17):
                _write(payload[i : i + 17])
                time.sleep(0.03)
        elif method == "garbage":
            _write(b"this is not json\n[1, 2, 3]\n" + _result(req_id, {"after_garbage": True}))
        elif method == "hold":
            held.append(req_id)
        elif method == "flush":
            batch = b"".join(_result(h, {"held": True}) for h in held)
            held.clear()
            _write(batch + _result(req_id, {"flushed": True}))
        elif method == "hang":
            pass
        elif method == "crash":
            return 3
        elif method == "pid":
            _write(_result(req_id, {"pid": os.getpid()}))
        elif method == "shutdown":
            _write(_result(req_id, {"ok": True}))
            return 0
        else:
            _write(
                _encode(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"unknown method {method}"},
                    }
                )
            )


if __name__ == "__main__":
    sys.exit(main())
