"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server.

Exposes six structured compiler-exploration & performance-tuning tools to
MCP-compatible AI agents:
- ``compile_code``: compile source code and return Schema v1 assembly/IR + mappings
- ``compare_compilers``: compile with two compiler/flag specs + label-normalized diff
- ``compare_implementations``: diff two code implementations with instruction/branch/SIMD/MCA deltas
- ``analyze_performance``: combine ``llvm-mca`` throughput metrics with structured optimization
  remarks (Clang/GCC/rustc via ``parsers/opt_remarks.py``)
- ``explain_opcode``: offline x86-64, ARM64, Python, JVM & WebAssembly opcode reference
- ``list_compilers``: list available built-in, user ``compilers.toml``, and plugin compilers

Runs strictly on Python 3.11+ stdlib over binary UTF-8 NDJSON stdio.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, BinaryIO, cast

from vice_core import __version__
from vice_core.adapters.base import CompilerAdapter, is_safe_for_untrusted
from vice_core.codegen_diff import (
    compare_code_versions,
    extract_codegen_metrics,
    extract_mca_metrics,
    format_markdown_report,
)
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore
from vice_core.diff import semantic_diff
from vice_core.flag_policy import FlagPolicy, FlagPolicyError, check_args, normalize_flag
from vice_core.opcodes import explain_opcode
from vice_core.parsers.opt_remarks import summarize_remarks
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import VALID_REMARKS_MODES, CompileRequest, RemarksMode, SyntaxFlavor

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_MCP_VERSIONS: frozenset[str] = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})
JSONRPC_VERSION = "2.0"
MAX_MCP_LINE_BYTES = 16 * 1024 * 1024
MAX_MCP_EXTRA_ARGS = 256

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
                "remarks": {
                    "type": "string",
                    "enum": ["off", "missed", "passed", "analysis", "all"],
                    "default": "off",
                    "description": "Opt-in structured optimization remarks (Schema v1.x 'remarks')",
                },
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
        "name": "compare_implementations",
        "description": (
            "Compile two code implementations (before vs after) with the same compiler/flags and "
            "return semantic diff, instruction/branch/call/SIMD deltas, optional llvm-mca "
            "Block RThroughput/IPC delta, and a Markdown summary."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code_a": {"type": "string", "description": "Baseline implementation source code"},
                "code_b": {"type": "string", "description": "Candidate implementation source code"},
                "label_a": {"type": "string", "default": "before"},
                "label_b": {"type": "string", "default": "after"},
                "filetype": {"type": "string"},
                "compiler_id": {"type": "string", "default": "auto"},
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                },
                "demangle": {"type": "boolean", "default": True},
                "include_mca": {"type": "boolean", "default": False},
                "mcpu": {"type": "string", "description": "Optional target CPU for llvm-mca"},
                "max_regression_pct": {
                    "type": "number",
                    "description": "Optional max allowed instruction/RThroughput growth percent",
                },
            },
            "required": ["code_a", "code_b"],
        },
    },
    {
        "name": "analyze_performance",
        "description": (
            "Analyze compiled codegen performance by combining instruction/branch/SIMD metrics, "
            "llvm-mca throughput/IPC reports, and structured optimization remarks (Clang optimization "
            "records, GCC -fopt-info, rustc -C remark) with per-kind counts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {"type": "string", "description": "Source code to analyze"},
                "source_path": {"type": "string"},
                "filetype": {"type": "string", "default": "cpp"},
                "compiler_id": {"type": "string", "default": "clang"},
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["-O2"],
                },
                "mcpu": {"type": "string", "description": "Optional target CPU for llvm-mca"},
                "remarks": {
                    "type": "string",
                    "enum": ["missed", "passed", "analysis", "all"],
                    "default": "all",
                    "description": "Which optimization-remark kinds to collect",
                },
                "remarks_pattern": {
                    "type": "string",
                    "description": (
                        "Optional case-insensitive '|'-separated literal substring or "
                        "fnmatch glob filter on remark pass names "
                        "(e.g. 'loop-*|inline', max 256 chars, max 16 alternatives)"
                    ),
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
        "name": "explain_opcode",
        "description": (
            "Look up offline ISA documentation for an x86-64, ARM64, RISC-V, PTX, AMDGPU, "
            "SPIR-V, Python bytecode, JVM bytecode, or WebAssembly instruction mnemonic or full line."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mnemonic": {
                    "type": "string",
                    "description": "Opcode mnemonic (e.g. 'cmovg', 'csel', 'v_add_f32_e32', 'OpFAdd') or full line",
                },
                "arch": {
                    "type": "string",
                    "enum": [
                        "auto",
                        "x86-64",
                        "arm64",
                        "ptx",
                        "amdgpu",
                        "spirv",
                        "riscv",
                        "python",
                        "jvm",
                        "wasm",
                    ],
                    "default": "auto",
                },
                "compiler_id": {"type": "string"},
                "target": {"type": "string"},
            },
            "required": ["mnemonic"],
        },
    },
    {
        "name": "inspect_binary",
        "description": (
            "Inspect a compiled binary/object file (.o/.so/.a/ELF/Mach-O/PE) inside the workspace root: "
            "list defined function symbols when 'symbol' is omitted, or disassemble a specific symbol."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to compiled binary inside workspace root",
                },
                "symbol": {
                    "type": "string",
                    "description": "Optional symbol name to disassemble (omit to list symbols)",
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                },
                "demangle": {"type": "boolean", "default": True},
                "max_lines": {
                    "type": "integer",
                    "default": 500,
                    "description": "Maximum disassembly lines to return (capped at 2000)",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "profile_hotspots",
        "description": (
            "Read-only ingestion of perf script, perf annotate, perf.data (via `perf script -i`), "
            "or generic CSV profile samples strictly confined to the workspace root."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to profile file inside workspace root",
                },
                "binary_path": {
                    "type": "string",
                    "description": "Optional binary inside workspace root for asm/source mapping",
                },
                "symbol": {
                    "type": "string",
                    "description": "Optional symbol name filter",
                },
                "format": {
                    "type": "string",
                    "enum": ["auto", "perf_script", "perf_annotate", "csv"],
                    "default": "auto",
                },
                "top_n": {
                    "type": "integer",
                    "default": 20,
                    "description": "Maximum hotspots to return (capped at 100)",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "binary_size",
        "description": (
            "Attribute compiled binary size to sections, namespaces, symbols, and template "
            "instantiations strictly confined to the workspace root."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to compiled binary inside workspace root",
                },
                "diff_path": {
                    "type": "string",
                    "description": "Optional candidate binary to diff against 'path'",
                },
                "alloc_only": {"type": "boolean", "default": False},
                "demangle": {"type": "boolean", "default": True},
            },
            "required": ["path"],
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
    if len(raw) > MAX_MCP_EXTRA_ARGS:
        raise ValueError(f"Too many compiler args (max {MAX_MCP_EXTRA_ARGS})")
    return tuple(raw)


_TRUST_EXEC_ENV_PREFIX = "VICE_"
_TRUST_EXEC_ENV_SUFFIX = "_TRUST_EXEC"


def clear_trust_exec_env() -> tuple[str, ...]:
    """Remove ``VICE_*_TRUST_EXEC`` opt-in env vars from the current process."""
    removed = tuple(
        key
        for key in list(os.environ)
        if key.upper().startswith(_TRUST_EXEC_ENV_PREFIX)
        and key.upper().endswith(_TRUST_EXEC_ENV_SUFFIX)
    )
    for key in removed:
        os.environ.pop(key, None)
    return removed


_MCP_DISABLED_ADAPTER_IDS: frozenset[str] = frozenset({"preprocess"})
_MCP_DISALLOWED_LANGS: frozenset[str] = frozenset({"assembler", "assembler-with-cpp"})


def _is_mcp_adapter_allowed(adapter: CompilerAdapter) -> bool:
    return is_safe_for_untrusted(adapter) and adapter.id not in _MCP_DISABLED_ADAPTER_IDS


def _validate_mcp_adapter(adapter: CompilerAdapter) -> None:
    """Reject adapters disabled or marked unsafe for untrusted MCP callers."""
    if not _is_mcp_adapter_allowed(adapter):
        raise SecurityBoundaryError(
            f"Adapter {adapter.id!r} is disabled in untrusted MCP contexts "
            "(run via CLI or editor directly)"
        )


def _reject_mcp_assembler_lang(args: tuple[str, ...]) -> None:
    """Reject assembler input language selectors in untrusted MCP calls."""
    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        norm = normalize_flag(tok, "gnu")
        if norm == "-x" and i + 1 < n:
            if args[i + 1].strip().lower() in _MCP_DISALLOWED_LANGS:
                raise FlagPolicyError(
                    f"Disallowed compiler flag in MCP request: {tok!r} {args[i + 1]!r}"
                )
            i += 2
            continue
        if (
            norm.startswith("-x")
            and len(norm) > 2
            and norm[2:].lstrip("=").strip().lower() in _MCP_DISALLOWED_LANGS
        ):
            raise FlagPolicyError(f"Disallowed compiler flag in MCP request: {tok!r}")
        i += 1


def _validate_mcp_extra_args(args: tuple[str, ...], policy: FlagPolicy | None) -> None:
    """Allowlist gate for MCP compiler flags (default = reject).

    ``policy`` is the :class:`~vice_core.flag_policy.FlagPolicy` of the adapter that
    will actually run (resolved inside :func:`compile_source`). Flags not explicitly
    allowed by that adapter are rejected, so unknown driver flags never reach a
    compiler. Custom compilers only accept flags listed in their user-owned
    ``mcp_allowed_args`` opt-in (``compilers.toml``).
    """
    _reject_mcp_assembler_lang(args)
    check_args(args, policy, source="MCP request")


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


_SAFE_MCPU_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _as_safe_mcpu(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not _SAFE_MCPU_RE.match(raw):
        raise ValueError(f"Invalid mcpu value: {raw!r}")
    return raw


_MAX_REMARKS_PATTERN_CHARS = 256
_MAX_REMARKS_PATTERN_ALTS = 16


def _as_safe_remarks_pattern(raw: Any) -> tuple[tuple[str, bool], ...] | None:
    """Validate optional ``|``-separated literal/glob pass-name filters (no user regex)."""
    if raw is None:
        return None
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > _MAX_REMARKS_PATTERN_CHARS
        or "\n" in raw
        or "\r" in raw
        or "\x00" in raw
    ):
        raise ValueError("Invalid remarks_pattern")
    parts = [p.strip().lower() for p in raw.split("|")]
    if len(parts) > _MAX_REMARKS_PATTERN_ALTS or any(not p for p in parts):
        raise ValueError("Invalid remarks_pattern")
    return tuple((p, any(ch in p for ch in "*?[")) for p in parts)


def _match_remarks_pattern(pass_name: str, compiled: tuple[tuple[str, bool], ...] | None) -> bool:
    if compiled is None:
        return True
    low = pass_name[:128].lower()
    return any(
        fnmatch.fnmatchcase(low, pat) if is_glob else (pat in low) for pat, is_glob in compiled
    )


def _as_remarks_mode(raw: Any, *, default: str, allow_off: bool = True) -> RemarksMode:
    val = default if raw is None else raw
    if (
        not isinstance(val, str)
        or val not in VALID_REMARKS_MODES
        or (val == "off" and not allow_off)
    ):
        raise ValueError(f"Invalid remarks mode: {raw!r}")
    return cast(RemarksMode, val)


class McpServer:
    """Minimal, spec-compliant MCP stdio server powered by Python 3.11+ stdlib."""

    def __init__(
        self,
        *,
        registry: CompilerRegistry | None = None,
        trust_store: WorkspaceTrustStore | None = None,
        workspace_root: str | Path | None = None,
        allow_plugins: bool = False,
    ) -> None:
        self._allow_plugins = bool(allow_plugins)
        self._registry = (
            registry if registry is not None else CompilerRegistry(load_plugins=self._allow_plugins)
        )
        self._trust_store = (
            trust_store
            if trust_store is not None
            else WorkspaceTrustStore(store_path=Path(os.devnull))
        )
        # Always confine client-supplied paths to workspace_root (default: cwd).
        self._workspace_root = (
            Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
        )

    def _as_source_path(self, raw: Any) -> str | None:
        """Validate a client-controlled ``source_path`` against the workspace root."""
        if raw is None:
            return None
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            raise ValueError("source_path must be a non-empty string")
        if self._workspace_root is None:
            return raw
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self._workspace_root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self._workspace_root):
            raise ValueError("source_path is outside the MCP workspace root")
        return str(resolved)

    def _confine_regular_file(self, raw: Any, *, field_name: str) -> str:
        """Validate that ``raw`` is a regular non-symlink file inside the workspace root."""
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise ValueError(f"{field_name} must be a non-empty string")
        cand = Path(raw)
        if not cand.is_absolute():
            cand = self._workspace_root / cand
        if cand.name in ("", ".", ".."):
            raise ValueError(f"{field_name} is outside the MCP workspace root")
        parent_resolved = cand.parent.resolve()
        if not parent_resolved.is_relative_to(self._workspace_root):
            raise ValueError(f"{field_name} is outside the MCP workspace root")
        leaf = parent_resolved / cand.name
        if not leaf.is_relative_to(self._workspace_root):
            raise ValueError(f"{field_name} is outside the MCP workspace root")
        try:
            st = os.lstat(leaf)
        except OSError as exc:
            raise ValueError(f"{field_name} is not accessible: {raw}") from exc
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Symlinked {field_name} is disallowed in MCP")
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{field_name} must be a regular file")
        resolved = leaf.resolve()
        if not resolved.is_relative_to(self._workspace_root):
            raise ValueError(f"{field_name} is outside the MCP workspace root")
        return str(resolved)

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
            compilers_out: list[dict[str, object]] = []
            for desc in self._registry.list_compilers():
                adapter = self._registry.get(desc.id)
                entry = desc.to_dict()
                entry["safe_for_untrusted"] = (
                    _is_mcp_adapter_allowed(adapter) if adapter is not None else False
                )
                compilers_out.append(entry)
            payload: dict[str, Any] = {
                "compilers": compilers_out,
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
                source_path=self._as_source_path(arguments.get("source_path")),
                filetype=(
                    str(arguments["filetype"]) if arguments.get("filetype") is not None else None
                ),
                compiler_id=str(arguments.get("compiler_id", "auto")),
                extra_args=_as_str_tuple(arguments.get("extra_args")),
                syntax=_as_syntax(arguments.get("syntax")),
                demangle=_as_bool(arguments.get("demangle"), default=True, field_name="demangle"),
                remarks=_as_remarks_mode(arguments.get("remarks"), default="off"),
            )
            res = compile_source(
                req,
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )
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
            src_path = self._as_source_path(arguments.get("source_path"))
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
                left_req,
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )
            right_res = compile_source(
                right_req,
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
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

        if name == "compare_implementations":
            code_a = arguments.get("code_a")
            code_b = arguments.get("code_b")
            if not isinstance(code_a, str) or not isinstance(code_b, str):
                raise ValueError("compare_implementations requires string 'code_a' and 'code_b'")
            mcpu = _as_safe_mcpu(arguments.get("mcpu"))
            cmp_mca_args: tuple[str, ...] = (f"-mcpu={mcpu}",) if mcpu else ()
            max_reg_raw = arguments.get("max_regression_pct")
            max_reg: float | None = None
            if max_reg_raw is not None:
                if isinstance(max_reg_raw, bool) or not isinstance(max_reg_raw, (int, float)):
                    raise ValueError("max_regression_pct must be a number")
                max_reg = float(max_reg_raw)
            diff_res = compare_code_versions(
                left_code=code_a,
                right_code=code_b,
                left_label=str(arguments.get("label_a", "before")),
                right_label=str(arguments.get("label_b", "after")),
                compiler_id=str(arguments.get("compiler_id", "auto")),
                extra_args=_as_str_tuple(arguments.get("extra_args")),
                filetype=(
                    str(arguments["filetype"]) if arguments.get("filetype") is not None else None
                ),
                syntax=_as_syntax(arguments.get("syntax")),
                demangle=_as_bool(arguments.get("demangle"), default=True, field_name="demangle"),
                include_mca=_as_bool(
                    arguments.get("include_mca"), default=False, field_name="include_mca"
                ),
                mca_args=cmp_mca_args,
                fail_on_regression_pct=max_reg,
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )
            payload_cmp: dict[str, Any] = {
                **diff_res.to_dict(),
                "markdown": format_markdown_report(diff_res),
            }
            return {
                "content": [{"type": "text", "text": json.dumps(payload_cmp, indent=2)}],
                "structuredContent": payload_cmp,
                "isError": not diff_res.ok,
            }

        if name == "analyze_performance":
            source_text = arguments.get("source_text")
            if not isinstance(source_text, str):
                raise ValueError("analyze_performance requires string 'source_text'")
            src_path = self._as_source_path(arguments.get("source_path"))
            ft = str(arguments.get("filetype", "cpp"))
            compiler_id = str(arguments.get("compiler_id", "clang"))
            base_args = _as_str_tuple(arguments.get("extra_args", ["-O2"]))
            mcpu = _as_safe_mcpu(arguments.get("mcpu"))
            pattern = _as_safe_remarks_pattern(arguments.get("remarks_pattern"))
            remarks_mode = _as_remarks_mode(
                arguments.get("remarks"), default="all", allow_off=False
            )
            syntax = _as_syntax(arguments.get("syntax"))
            demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")

            # Remarks come from the same opt-in Schema v1.x pipeline as editors
            # (parsers/opt_remarks.py): no ad-hoc -Rpass flags or note scraping.
            comp_res = compile_source(
                CompileRequest(
                    source_text=source_text,
                    source_path=src_path,
                    filetype=ft,
                    compiler_id=compiler_id,
                    extra_args=base_args,
                    syntax=syntax,
                    demangle=demangle,
                    remarks=remarks_mode,
                ),
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )

            perf_mca_args: tuple[str, ...] = (*base_args, f"-mcpu={mcpu}") if mcpu else base_args
            mca_res = compile_source(
                CompileRequest(
                    source_text=source_text,
                    source_path=src_path,
                    filetype=ft,
                    compiler_id="llvm-mca",
                    extra_args=perf_mca_args,
                    syntax=syntax,
                    demangle=demangle,
                ),
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )
            mca_metrics = (
                extract_mca_metrics([ln.text for ln in mca_res.lines]) if mca_res.ok else None
            )
            metrics = extract_codegen_metrics(comp_res, mca=mca_metrics) if comp_res.ok else None
            selected = [r for r in comp_res.remarks if _match_remarks_pattern(r.pass_name, pattern)]
            perf_payload: dict[str, Any] = {
                "ok": comp_res.ok,
                "compiler": comp_res.compiler.to_dict(),
                "metrics": metrics.to_dict() if metrics else None,
                "remarks": [r.to_dict() for r in selected],
                "remarks_summary": summarize_remarks(selected),
                "files": list(comp_res.files),
                "diagnostics": [d.to_dict() for d in comp_res.diagnostics],
                "mca_available": mca_res.ok,
                "mca_report_preview": [ln.text for ln in mca_res.lines[:40]] if mca_res.ok else [],
                "error": None if comp_res.ok else (comp_res.error_kind or "compile_error"),
            }
            return {
                "content": [{"type": "text", "text": json.dumps(perf_payload, indent=2)}],
                "structuredContent": perf_payload,
                "isError": not comp_res.ok,
            }

        if name == "explain_opcode":
            mnemonic = arguments.get("mnemonic")
            if not isinstance(mnemonic, str) or not mnemonic.strip():
                raise ValueError("explain_opcode requires a non-empty string 'mnemonic'")
            arch = str(arguments.get("arch", "auto"))
            comp_raw = arguments.get("compiler_id")
            comp_id = comp_raw if isinstance(comp_raw, str) else None
            tgt_raw = arguments.get("target")
            target = tgt_raw if isinstance(tgt_raw, str) else None
            info = explain_opcode(mnemonic, arch=arch, compiler_id=comp_id, target=target)
            explain_payload: dict[str, Any] = (
                {"found": False, "query": mnemonic}
                if info is None
                else {"found": True, **info.to_dict(), "lines": info.format_lines()}
            )
            return {
                "content": [{"type": "text", "text": json.dumps(explain_payload, indent=2)}],
                "structuredContent": explain_payload,
                "isError": False,
            }

        if name == "inspect_binary":
            from vice_core.binary_inspect import (
                BinaryInspectError,
                disassemble_binary_symbol,
                list_binary_symbols,
            )

            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("inspect_binary requires a non-empty string 'path'")
            confined_path = self._confine_regular_file(raw_path, field_name="path")
            sym_raw = arguments.get("symbol")
            symbol = sym_raw.strip() if isinstance(sym_raw, str) and sym_raw.strip() else None
            syntax = _as_syntax(arguments.get("syntax"))
            demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")
            max_lines_raw = arguments.get("max_lines", 500)
            if not isinstance(max_lines_raw, int) or isinstance(max_lines_raw, bool):
                raise ValueError("max_lines must be an integer")
            capped_lines = max(1, min(max_lines_raw, 2000))
            try:
                if symbol is None:
                    bin_res = list_binary_symbols(confined_path, demangle=demangle, max_symbols=500)
                else:
                    bin_res = disassemble_binary_symbol(
                        confined_path,
                        symbol,
                        syntax=syntax,
                        demangle=demangle,
                        max_lines=capped_lines,
                        workspace_root=self._workspace_root,
                        confine_root=self._workspace_root,
                    )
            except BinaryInspectError as exc:
                raise ValueError(str(exc)) from exc
            bin_payload = bin_res.to_dict()
            return {
                "content": [{"type": "text", "text": json.dumps(bin_payload, indent=2)}],
                "structuredContent": bin_payload,
                "isError": not bin_res.ok,
            }

        if name == "profile_hotspots":
            from vice_core.binary_inspect import BinaryInspectError, disassemble_binary_symbol
            from vice_core.profile import (
                ProfileSecurityError,
                load_profile_file,
                map_profile_samples,
            )

            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
                raise ValueError("profile_hotspots requires a non-empty string 'path'")
            fmt = arguments.get("format", "auto")
            if fmt not in ("auto", "perf_script", "perf_annotate", "csv"):
                raise ValueError("Invalid profile format")
            sym_raw = arguments.get("symbol")
            if sym_raw is not None and not isinstance(sym_raw, str):
                raise ValueError("symbol must be a string")
            symbol = sym_raw.strip() if isinstance(sym_raw, str) and sym_raw.strip() else None
            top_raw = arguments.get("top_n", 20)
            if not isinstance(top_raw, int) or isinstance(top_raw, bool) or top_raw < 1:
                raise ValueError("top_n must be a positive integer")
            capped_top = max(1, min(top_raw, 100))

            ws_root = self._workspace_root or Path.cwd().resolve()
            try:
                parsed_prof = load_profile_file(
                    raw_path.strip(),
                    workspace_root=ws_root,
                    fmt=fmt,
                )
            except (ProfileSecurityError, ValueError) as exc:
                raise ValueError(str(exc)) from exc

            from vice_core.schema import AsmLine

            asm_lines: tuple[AsmLine, ...] = ()
            files: tuple[str, ...] = ()
            bin_raw = arguments.get("binary_path")
            if bin_raw is not None:
                if not isinstance(bin_raw, str) or not bin_raw.strip():
                    raise ValueError("binary_path must be a non-empty string")
                confined_bin = self._confine_regular_file(bin_raw, field_name="binary_path")
                try:
                    dis = disassemble_binary_symbol(
                        confined_bin,
                        symbol or "*",
                        max_lines=2000,
                        workspace_root=ws_root,
                        confine_root=ws_root,
                    )
                    if dis.ok:
                        asm_lines = dis.lines
                        files = dis.files
                except BinaryInspectError as exc:
                    raise ValueError(str(exc)) from exc

            prof_report = map_profile_samples(
                parsed_prof,
                asm_lines=asm_lines,
                files=files,
                symbol_filter=symbol,
                top_n=capped_top,
            )
            prof_payload = prof_report.to_dict()
            return {
                "content": [{"type": "text", "text": json.dumps(prof_payload, indent=2)}],
                "structuredContent": prof_payload,
                "isError": not prof_report.ok,
            }

        if name == "binary_size":
            from vice_core.binary_size import (
                BinarySizeError,
                analyze_binary_size,
                diff_binary_sizes,
            )

            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
                raise ValueError("binary_size requires a non-empty string 'path'")
            demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")
            alloc_only = _as_bool(
                arguments.get("alloc_only"), default=False, field_name="alloc_only"
            )
            ws_root = self._workspace_root or Path.cwd().resolve()
            try:
                base_rep = analyze_binary_size(
                    raw_path.strip(),
                    workspace_root=ws_root,
                    demangle=demangle,
                    alloc_only=alloc_only,
                    max_symbols=500,
                )
                diff_raw = arguments.get("diff_path")
                if diff_raw is not None:
                    if not isinstance(diff_raw, str) or not diff_raw.strip():
                        raise ValueError("diff_path must be a non-empty string")
                    cand_rep = analyze_binary_size(
                        diff_raw.strip(),
                        workspace_root=ws_root,
                        demangle=demangle,
                        alloc_only=alloc_only,
                        max_symbols=500,
                    )
                    payload = diff_binary_sizes(base_rep, cand_rep).to_dict()
                    ok_flag = bool(payload.get("ok"))
                else:
                    payload = base_rep.to_dict()
                    ok_flag = base_rep.ok
            except BinarySizeError as exc:
                raise ValueError(str(exc)) from exc
            return {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": not ok_flag,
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
        clear_trust_exec_env()
        return self.serve(sys.stdin.buffer, sys.stdout.buffer)
