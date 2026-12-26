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
- ``compile``: replies with the Schema v1 ``CompilationResult`` JSON fixture named
  by ``VICE_FAKE_COMPILE_FIXTURE`` (``request_id``/``buffer_tick`` echoed and
  ``remarks`` filtered by the request's ``remarks`` mode, like ``vice serve``).
- ``last_compile``: replies with the params of the most recent ``compile``.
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


_REMARK_MODE_KINDS = {
    "off": (),
    "missed": ("missed",),
    "passed": ("passed",),
    "analysis": ("analysis",),
    "all": ("missed", "passed", "analysis"),
}


def _fake_compile(req_id: object, params: dict[str, object]) -> dict[str, object]:
    fixture = os.environ.get("VICE_FAKE_COMPILE_FIXTURE", "")
    with open(fixture, encoding="utf-8") as fh:
        result = dict(json.load(fh))
    result["request_id"] = req_id
    result["buffer_tick"] = params.get("buffer_tick")
    kinds = _REMARK_MODE_KINDS.get(str(params.get("remarks", "off")), ())
    remarks = result.get("remarks", [])
    if isinstance(remarks, list):
        result["remarks"] = [r for r in remarks if isinstance(r, dict) and r.get("kind") in kinds]
    return result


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
    last_compile: dict[str, object] = {}
    last_matrix: dict[str, object] = {}
    last_explain: dict[str, object] = {}
    last_trust: dict[str, object] = {}
    trust_count = 0
    discover_cfg: dict[str, object] | None = None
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
        elif method == "compile":
            params = msg.get("params")
            last_compile = dict(params) if isinstance(params, dict) else {}
            _write(_result(req_id, _fake_compile(req_id, last_compile)))
        elif method == "last_compile":
            _write(_result(req_id, last_compile))
        elif method == "trust":
            params = msg.get("params")
            last_trust = dict(params) if isinstance(params, dict) else {}
            trust_count += 1
            _write(_result(req_id, {"trusted": True, "path": last_trust.get("path", "")}))
        elif method == "last_trust":
            _write(_result(req_id, {"path": last_trust.get("path", ""), "count": trust_count}))
        elif method == "set_discover_untrusted":
            params = msg.get("params")
            discover_cfg = dict(params) if isinstance(params, dict) else None
            _write(_result(req_id, {"ok": True}))
        elif method == "discover_untrusted" and discover_cfg is not None:
            if "error" in discover_cfg:
                _write(_encode({"jsonrpc": "2.0", "id": req_id, "error": discover_cfg["error"]}))
            else:
                _write(_result(req_id, discover_cfg.get("result", {})))
        elif method == "source_cost":
            _write(
                _result(
                    req_id,
                    {
                        "ok": True,
                        "total_instructions": 7,
                        "total_bytes": 0,
                        "total_mca_latency": 0,
                        "has_bytes": False,
                        "has_mca": False,
                        "files": ["loops.c"],
                        "lines": [
                            {
                                "file_id": 0,
                                "line": 3,
                                "instruction_count": 1,
                                "byte_count": 0,
                                "mca_latency": 0,
                                "mca_rthroughput": 0.0,
                                "inlined_instruction_count": 0,
                                "heat": "cool",
                                "badge": "[1 insn]",
                            },
                            {
                                "file_id": 0,
                                "line": 5,
                                "instruction_count": 6,
                                "byte_count": 0,
                                "mca_latency": 0,
                                "mca_rthroughput": 0.0,
                                "inlined_instruction_count": 0,
                                "heat": "hot",
                                "badge": "[6 insns]",
                            },
                        ],
                    },
                )
            )
        elif method == "compile_matrix":
            m_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            last_matrix = dict(m_params)
            if "--vice-force-error" in (m_params.get("extra_args") or []):
                _write(
                    _encode(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32602, "message": "forced matrix error"},
                        }
                    )
                )
                continue
            _write(
                _result(
                    req_id,
                    {
                        "ok": True,
                        "best_index": 1,
                        "worst_index": 0,
                        "elapsed_ms": 12,
                        "cancelled": False,
                        "entries": [
                            {
                                "label": "gcc -O2",
                                "compiler_id": "gcc",
                                "extra_args": ["-O2"],
                                "ok": True,
                                "compile_ms": 8,
                                "metrics": {
                                    "instruction_count": 12,
                                    "branch_count": 2,
                                    "call_count": 1,
                                    "simd_count": 0,
                                    "memory_op_count": 3,
                                    "label_count": 2,
                                },
                                "error": None,
                            },
                            {
                                "label": "clang -O2",
                                "compiler_id": "clang",
                                "extra_args": ["-O2"],
                                "ok": True,
                                "compile_ms": 5,
                                "metrics": {
                                    "instruction_count": 4,
                                    "branch_count": 0,
                                    "call_count": 0,
                                    "simd_count": 2,
                                    "memory_op_count": 1,
                                    "label_count": 1,
                                },
                                "error": None,
                            },
                        ],
                    },
                )
            )
        elif method == "last_matrix":
            _write(_result(req_id, last_matrix))
        elif method == "explain_opcode":
            e_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            last_explain = dict(e_params)
            _write(
                _result(
                    req_id,
                    {
                        "found": True,
                        "query": str(e_params.get("line") or ""),
                        "lines": [f"target={e_params.get('target', '')}"],
                    },
                )
            )
        elif method == "last_explain":
            _write(_result(req_id, last_explain))
        elif method == "list_compilers":
            _write(
                _result(
                    req_id,
                    {
                        "compilers": [
                            {
                                "id": "gcc",
                                "source": "builtin",
                                "available": True,
                                "target": "x86_64-linux-gnu",
                                "executable": "/usr/bin/gcc",
                            }
                        ]
                    },
                )
            )
        elif method == "opt_pipeline":
            o_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            o_args = o_params.get("extra_args") or []
            if "--vice-force-error" in o_args:
                _write(_result(req_id, {"ok": False, "error": "forced passes error\nsecond line"}))
                continue
            if "--vice-cancel" in o_args:
                _write(
                    _encode(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32800, "message": "cancelled"},
                        }
                    )
                )
                continue
            if "--vice-empty" in o_args:
                _write(_result(req_id, {"ok": True, "passes": []}))
                continue
            _write(
                _result(
                    req_id,
                    {
                        "ok": True,
                        "total_raw_passes": 2,
                        "args": o_args,
                        "compile_ms": 4,
                        "passes": [
                            {
                                "name": "InstCombine",
                                "scope": "function",
                                "changed": True,
                                "ir_lines": ["define i32 @f() {", "  ret i32 0", "}"],
                            },
                            {
                                "name": "SimplifyCFG",
                                "scope": "function",
                                "changed": True,
                                "ir_lines": ["define i32 @f() {", "  ret i32 1", "}"],
                            },
                        ],
                    },
                )
            )
        elif method == "inspect_binary":
            i_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            sym = str(i_params.get("symbol") or "sum_loop")
            if sym == "other_path_sym":
                src_path = "/other/project/loops.c"
            else:
                src_path = str(i_params.get("source_path") or "/src/app/loops.c")
            if sym == "sym_list":
                _write(
                    _result(
                        req_id,
                        {
                            "ok": True,
                            "path": str(i_params.get("path") or "/src/app/a.out"),
                            "mode": "symbols",
                            "symbol": None,
                            "symbols": [
                                {
                                    "name": "sum_loop",
                                    "demangled": "sum_loop",
                                    "address": "0x1000",
                                    "size": 16,
                                    "sym_type": "T",
                                }
                            ],
                            "lines": [],
                            "files": [],
                            "truncated": False,
                            "error": None,
                        },
                    )
                )
                continue
            inspect_payload: dict[str, object] = {
                "ok": True,
                "path": str(i_params.get("path") or "/src/app/a.out"),
                "mode": "disasm",
                "symbol": None if sym == "null_sym" else sym,
                "symbols": [],
                "files": [src_path],
                "lines": [
                    {
                        "asm_line": 1,
                        "text": "sum_loop:",
                        "kind": "label",
                        "source_file_id": None,
                        "source_line": None,
                    },
                    {
                        "asm_line": 2,
                        "text": "  1000: 31 c0  xor eax, eax",
                        "kind": "instruction",
                        "source_file_id": 0,
                        "source_line": 3,
                    },
                    {
                        "asm_line": 3,
                        "text": "  1002: 03 07  add eax, [rdi]",
                        "kind": "instruction",
                        "source_file_id": 0,
                        "source_line": 5,
                    },
                ],
                "mappings": {
                    "source_to_asm": {"3": [2], "5": [3]},
                    "asm_to_source": {
                        "2": {"file_id": 0, "line": 3},
                        "3": {"file_id": 0, "line": 5},
                    },
                },
                "truncated": False,
                "error": None,
            }
            if sym == "arm64_sym":
                inspect_payload["target"] = "aarch64-linux-gnu"
            _write(_result(req_id, inspect_payload))
        elif method == "profile_overlay":
            p_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            if str(p_params.get("path", "")).endswith("force_error.csv"):
                _write(
                    _encode(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32602, "message": "forced profile error"},
                        }
                    )
                )
                continue
            _write(
                _result(
                    req_id,
                    {
                        "ok": True,
                        "format": "csv",
                        "total_samples": 1000.0,
                        "asm_lines": [
                            {
                                "target_kind": "asm",
                                "line": 2,
                                "file": "",
                                "samples": 750.0,
                                "pct": 75.0,
                                "heat": "hot",
                                "badge": "[75.0%]",
                            }
                        ],
                        "source_lines": [
                            {
                                "target_kind": "source",
                                "line": 3,
                                "file": "",
                                "samples": 250.0,
                                "pct": 25.0,
                                "heat": "warm",
                                "badge": "[25.0%]",
                            },
                            {
                                "target_kind": "source",
                                "line": 5,
                                "file": "",
                                "samples": 750.0,
                                "pct": 75.0,
                                "heat": "hot",
                                "badge": "[75.0%]",
                            },
                            {
                                "target_kind": "source",
                                "line": 1,
                                "file": "/other/foreign/header.h",
                                "samples": 100.0,
                                "pct": 10.0,
                                "heat": "cool",
                                "badge": "[10.0%]",
                            },
                        ],
                        "hotspots": [
                            {
                                "symbol": "sum_loop",
                                "file": "",
                                "line": 5,
                                "asm_line": 2,
                                "address": "0x1004",
                                "samples": 750.0,
                                "pct": 75.0,
                                "cumulative_pct": 75.0,
                                "heat": "hot",
                                "badge": "[75.0%]",
                            }
                        ],
                        "files": [],
                        "truncated": False,
                        "error": None,
                    },
                )
            )
        elif method == "size_report":
            s_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            s_path = str(s_params.get("path") or "/src/app/app.elf")
            if "fail_size" in s_path:
                _write(
                    _result(
                        req_id,
                        {"ok": False, "path": s_path, "error": "fake size failure"},
                    )
                )
                continue
            _write(
                _result(
                    req_id,
                    {
                        "ok": True,
                        "path": s_path,
                        "total_section_bytes": 1520,
                        "total_symbol_bytes": 384,
                        "sections": [
                            {
                                "name": ".text",
                                "size": 1200,
                                "address": "0x1000",
                                "section_type": "",
                            },
                            {
                                "name": ".rodata",
                                "size": 320,
                                "address": "0x2000",
                                "section_type": "",
                            },
                        ],
                        "symbols": [
                            {
                                "name": "_ZN3app3runEv",
                                "demangled": "app::run()",
                                "namespace": "app",
                                "template_group": "app::run",
                                "size": 256,
                                "address": "0x1000",
                                "sym_type": "T",
                            },
                            {
                                "name": "main",
                                "demangled": "main",
                                "namespace": "(global)",
                                "template_group": "main",
                                "size": 128,
                                "address": "0x1100",
                                "sym_type": "T",
                            },
                        ],
                        "by_namespace": [
                            {"name": "app", "size": 256, "count": 1},
                            {"name": "(global)", "size": 128, "count": 1},
                        ],
                        "by_template": [],
                        "error": None,
                    },
                )
            )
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
