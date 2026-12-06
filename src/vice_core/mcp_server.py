"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server.

Exposes three structured compiler-exploration tools to MCP-compatible AI agents:
- ``compile_code``: compile source code and return Schema v1 assembly/IR + mappings
- ``compare_compilers``: compile with two compiler/flag specs + label-normalized diff
- ``list_compilers``: list available built-in, user ``compilers.toml``, and plugin compilers

Runs strictly on Python 3.11+ stdlib over binary UTF-8 NDJSON stdio.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from typing import Any, BinaryIO, cast

from vice_core import __version__
from vice_core.config import WorkspaceTrustStore
from vice_core.diff import semantic_diff
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest, SyntaxFlavor

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_MCP_VERSIONS: frozenset[str] = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})
JSONRPC_VERSION = "2.0"
MAX_MCP_LINE_BYTES = 16 * 1024 * 1024

_BLOCKED_MCP_EXACT_FLAGS: frozenset[str] = frozenset(
    {
        "-o",
        "-d",
        "-Xclang",
        "-plugin",
        "--plugin",
        "-processor",
        "-processorpath",
        "--out-dir",
        "-save-temps",
        "/Fo",
        "/Fa",
        "/Fe",
        "/Fd",
    }
)
_BLOCKED_MCP_FLAG_PREFIXES: tuple[str, ...] = (
    "-fplugin",
    "-specs=",
    "-femit-bin=",
    "-femit-asm=",
    "--out-dir=",
    "-o",
    "/Fo",
    "/Fa",
    "/Fe",
    "/Fd",
    "@",
)

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603

TOOLS_SPEC: tuple[dict[str, Any], ...] = (
    {
        "name": "compile_code",
        "description": (
            "Compile source code locally with vice-core (C, C++, LLVM IR, LLVM-MCA, WebAssembly, "
            "Python bytecode/AST, Java bytecode, Rust, MSVC, Zig, Go, objdump, or user-configured "
            "compilers) and return normalized Schema v1 output, source-to-output line mappings, "
            "and structured diagnostics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {"type": "string", "description": "Source code to compile"},
                "source_path": {
                    "type": "string",
                    "description": "Optional file path (enables relative #include and language inference)",
                },
                "filetype": {
                    "type": "string",
                    "description": "Optional language/filetype hint (e.g. c, cpp, python, java, rust, go, zig)",
                },
                "compiler_id": {
                    "type": "string",
                    "default": "auto",
                    "description": (
                        "Compiler ID (e.g. auto, clang, gcc, llvm-ir, llvm-mca, objdump, wasm, "
                        "python-dis, python-ast, java, rustc, msvc, zig, go)"
                    ),
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Additional compiler flags (e.g. ['-O2', '-std=c++20'])",
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                },
                "demangle": {"type": "boolean", "default": True},
            },
            "required": ["source_text"],
        },
    },
    {
        "name": "compare_compilers",
        "description": (
            "Compile the same source snippet with two compiler/flag configurations and return "
            "both Schema v1 outputs along with a label-normalized semantic assembly diff."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {"type": "string", "description": "Source code to compare"},
                "source_path": {"type": "string"},
                "filetype": {"type": "string"},
                "left_compiler": {"type": "string", "default": "auto"},
                "left_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["-O0"],
                },
                "right_compiler": {"type": "string", "default": "auto"},
                "right_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["-O3"],
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                },
                "demangle": {"type": "boolean", "default": True},
            },
            "required": ["source_text"],
        },
    },
    {
        "name": "list_compilers",
        "description": "List all detected built-in, user compilers.toml, and entry-point plugin compilers.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
)


def _as_str_tuple(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError("Expected a list of strings for compiler args")
    args = tuple(raw)
    _validate_mcp_extra_args(args)
    return args


def _validate_mcp_extra_args(args: tuple[str, ...]) -> None:
    """Block compiler flags that write arbitrary host files or load plugins via MCP."""
    for arg in args:
        if arg in _BLOCKED_MCP_EXACT_FLAGS:
            raise ValueError(f"Disallowed compiler flag in MCP request: {arg!r}")
        for prefix in _BLOCKED_MCP_FLAG_PREFIXES:
            if prefix == "-o" and arg.startswith("-obj"):
                continue
            if arg.startswith(prefix) and len(arg) > len(prefix):
                raise ValueError(f"Disallowed compiler flag in MCP request: {arg!r}")


def _as_bool(raw: Any, *, default: bool = True, field_name: str = "flag") -> bool:
    if raw is None:
        return default
    if not isinstance(raw, bool):
        raise ValueError(f"Expected boolean for {field_name!r}, got {type(raw).__name__}")
    return raw


def _as_syntax(raw: Any) -> SyntaxFlavor:
    val = "intel" if raw is None else str(raw)
    if val not in ("intel", "att", "auto"):
        raise ValueError(f"Invalid syntax: {val!r}")
    return cast(SyntaxFlavor, val)


class McpServer:
    """Minimal, spec-compliant MCP stdio server powered by Python 3.11+ stdlib."""

    def __init__(
        self,
        *,
        registry: CompilerRegistry | None = None,
        trust_store: WorkspaceTrustStore | None = None,
    ) -> None:
        self._registry = registry or CompilerRegistry()
        self._trust_store = trust_store or WorkspaceTrustStore()

    def _write(self, out: BinaryIO, payload: dict[str, Any]) -> None:
        data = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
        out.write(data)
        out.flush()

    def _send_result(self, out: BinaryIO, req_id: int | str | None, result: Any) -> None:
        if req_id is None:
            return
        self._write(out, {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": result})

    def _send_error(
        self,
        out: BinaryIO,
        req_id: int | str | None,
        code: int,
        message: str,
    ) -> None:
        self._write(
            out,
            {"jsonrpc": JSONRPC_VERSION, "id": req_id, "error": {"code": code, "message": message}},
        )

    def _call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if name == "list_compilers":
            payload: dict[str, Any] = {
                "compilers": [c.to_dict() for c in self._registry.list_compilers()],
                "plugin_errors": [e.to_dict() for e in self._registry.plugin_errors],
            }
            return {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": False,
            }

        if name == "compile_code":
            source_text = arguments.get("source_text")
            if not isinstance(source_text, str):
                raise ValueError("compile_code requires string 'source_text'")
            req = CompileRequest(
                source_text=source_text,
                source_path=(
                    str(arguments["source_path"])
                    if arguments.get("source_path") is not None
                    else None
                ),
                filetype=(
                    str(arguments["filetype"]) if arguments.get("filetype") is not None else None
                ),
                compiler_id=str(arguments.get("compiler_id", "auto")),
                extra_args=_as_str_tuple(arguments.get("extra_args")),
                syntax=_as_syntax(arguments.get("syntax")),
                demangle=_as_bool(arguments.get("demangle"), default=True, field_name="demangle"),
            )
            res = compile_source(req, registry=self._registry, trust_store=self._trust_store)
            res_dict = res.to_dict()
            return {
                "content": [{"type": "text", "text": json.dumps(res_dict, indent=2)}],
                "structuredContent": res_dict,
                "isError": not res.ok,
            }

        if name == "compare_compilers":
            source_text = arguments.get("source_text")
            if not isinstance(source_text, str):
                raise ValueError("compare_compilers requires string 'source_text'")
            src_path = (
                str(arguments["source_path"]) if arguments.get("source_path") is not None else None
            )
            ft = str(arguments["filetype"]) if arguments.get("filetype") is not None else None
            syntax = _as_syntax(arguments.get("syntax"))
            demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")

            left_req = CompileRequest(
                source_text=source_text,
                source_path=src_path,
                filetype=ft,
                compiler_id=str(arguments.get("left_compiler", "auto")),
                extra_args=_as_str_tuple(arguments.get("left_args", ["-O0"])),
                syntax=syntax,
                demangle=demangle,
            )
            right_req = CompileRequest(
                source_text=source_text,
                source_path=src_path,
                filetype=ft,
                compiler_id=str(arguments.get("right_compiler", "auto")),
                extra_args=_as_str_tuple(arguments.get("right_args", ["-O3"])),
                syntax=syntax,
                demangle=demangle,
            )
            left_res = compile_source(
                left_req, registry=self._registry, trust_store=self._trust_store
            )
            right_res = compile_source(
                right_req, registry=self._registry, trust_store=self._trust_store
            )
            diff_dict = semantic_diff(
                [line.text for line in left_res.lines],
                [line.text for line in right_res.lines],
            ).to_dict()
            compare_payload: dict[str, Any] = {
                "left": left_res.to_dict(),
                "right": right_res.to_dict(),
                "semantic_diff": diff_dict,
            }
            return {
                "content": [{"type": "text", "text": json.dumps(compare_payload, indent=2)}],
                "structuredContent": compare_payload,
                "isError": not (left_res.ok and right_res.ok),
            }

        raise KeyError(f"Unknown MCP tool: {name!r}")

    def handle_line(self, raw_line: bytes, out: BinaryIO) -> None:
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            return
        try:
            msg = json.loads(text)
        except json.JSONDecodeError as exc:
            self._send_error(out, None, ERR_PARSE, f"Invalid JSON: {exc}")
            return

        if not isinstance(msg, Mapping):
            self._send_error(out, None, ERR_INVALID_REQUEST, "Message must be a JSON object")
            return

        req_id = msg.get("id")
        if req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (int, str))):
            self._send_error(out, None, ERR_INVALID_REQUEST, "id must be int, string, or null")
            return

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            self._send_error(out, req_id, ERR_INVALID_REQUEST, "Missing method")
            return

        params = msg.get("params", {})
        if not isinstance(params, Mapping):
            self._send_error(out, req_id, ERR_INVALID_PARAMS, "params must be an object")
            return

        if method == "initialize":
            client_proto = params.get("protocolVersion")
            proto = (
                client_proto
                if isinstance(client_proto, str) and client_proto in SUPPORTED_MCP_VERSIONS
                else MCP_PROTOCOL_VERSION
            )
            self._send_result(
                out,
                req_id,
                {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "vice", "version": __version__},
                },
            )
            return

        if method.startswith("notifications/"):
            return

        if method == "ping":
            self._send_result(out, req_id, {})
            return

        if method == "tools/list":
            self._send_result(out, req_id, {"tools": list(TOOLS_SPEC)})
            return

        if method == "tools/call":
            tool_name = params.get("name")
            tool_args = params.get("arguments", {})
            if not isinstance(tool_name, str) or not isinstance(tool_args, Mapping):
                self._send_error(
                    out, req_id, ERR_INVALID_PARAMS, "tools/call requires name & arguments"
                )
                return
            try:
                tool_res = self._call_tool(tool_name, tool_args)
            except KeyError as exc:
                self._send_error(out, req_id, ERR_METHOD_NOT_FOUND, str(exc))
                return
            except ValueError as exc:
                self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
                return
            except Exception as exc:  # pragma: no cover - defensive boundary
                self._send_error(out, req_id, ERR_INTERNAL, str(exc))
                return
            self._send_result(out, req_id, tool_res)
            return

        self._send_error(out, req_id, ERR_METHOD_NOT_FOUND, f"Unknown MCP method: {method!r}")

    def serve(self, inp: BinaryIO, out: BinaryIO) -> int:
        while True:
            raw_line = inp.readline(MAX_MCP_LINE_BYTES + 1)
            if not raw_line:
                break
            if len(raw_line) > MAX_MCP_LINE_BYTES and not raw_line.endswith(b"\n"):
                while True:
                    chunk = inp.readline(65536)
                    if not chunk or chunk.endswith(b"\n"):
                        break
                self._send_error(
                    out,
                    None,
                    ERR_INVALID_REQUEST,
                    f"MCP request exceeds limit ({MAX_MCP_LINE_BYTES} bytes)",
                )
                continue
            self.handle_line(raw_line, out)
        return 0

    def serve_stdio(self) -> int:
        return self.serve(sys.stdin.buffer, sys.stdout.buffer)
