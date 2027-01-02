"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server.

Exposes eleven structured compiler-exploration & performance-tuning tools to
MCP-compatible AI agents:
- ``compile_code``: compile source code and return Schema v1 assembly/IR + mappings
- ``compare_compilers``: compile with two compiler/flag specs + label-normalized diff
- ``compare_implementations``: diff two code implementations with instruction/branch/SIMD/MCA deltas
- ``analyze_performance``: combine ``llvm-mca`` throughput metrics with structured optimization
  remarks (Clang/GCC/rustc via ``parsers/opt_remarks.py``)
- ``opt_pipeline``: capture Clang/LLVM or MLIR optimization pass snapshots and deltas
- ``source_cost``: aggregate per-source-line instruction, byte, and optional ``llvm-mca`` costs
- ``explain_opcode``: offline x86-64, ARM64, RISC-V, PTX, AMDGPU, SPIR-V, Python, JVM & WASM
  opcode reference
- ``inspect_binary``: workspace-confined binary symbol listing and disassembly
- ``profile_hotspots``: workspace-confined perf/CSV hotspot mapping
- ``binary_size``: workspace-confined binary section/namespace/symbol/template size attribution
- ``list_compilers``: list available built-in, user ``compilers.toml``, and plugin compilers

Runs strictly on Python 3.11+ stdlib over binary UTF-8 NDJSON stdio.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, BinaryIO, cast

from vice_core import __version__
from vice_core._fs import PathConfinementError, confine_regular_file
from vice_core.adapters.base import CompilerAdapter, is_safe_for_untrusted
from vice_core.codegen_diff import (
    compare_code_versions,
    extract_codegen_metrics,
    extract_mca_metrics,
    format_markdown_report,
)
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore
from vice_core.diff import semantic_diff
from vice_core.flag_policy import (
    FlagPolicy,
    FlagPolicyError,
    adapter_flag_policy,
    check_args,
    normalize_flag,
)
from vice_core.opcodes import explain_opcode
from vice_core.parsers.opt_remarks import summarize_remarks
from vice_core.registry import CompilerRegistry, compile_source, infer_source_language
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
            "Compile source code locally across vice-core's 28 built-in adapters "
            "(allowed in untrusted MCP: clang, gcc, llvm-ir, llvm-mca, objdump, wasm, rustc, "
            "msvc, zig, go, python-dis, python-ast, java, sqlite, cuda-ptx, cuda-sass, mlir, "
            "node-v8, luajit, amdgpu, spirv, swift, ocaml, odin; disabled in untrusted MCP: "
            "preprocess, haskell, haskell-core, nim) and return normalized Schema v1 output, "
            "source-to-output line mappings, and structured diagnostics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {"type": "string", "description": "Source code to compile"},
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path (enables relative #include and "
                        "language inference)"
                    ),
                },
                "filetype": {
                    "type": "string",
                    "description": (
                        "Optional language/filetype hint (e.g. c, cpp, cuda, hip, glsl, hlsl, "
                        "opencl, mlir, python, java, rust, go, zig, swift, ocaml, odin, sql, "
                        "javascript, lua)"
                    ),
                },
                "compiler_id": {
                    "type": "string",
                    "default": "auto",
                    "description": (
                        "Compiler adapter ID (auto, clang, gcc, llvm-ir, llvm-mca, objdump, wasm, "
                        "rustc, msvc, zig, go, python-dis, python-ast, java, sqlite, cuda-ptx, "
                        "cuda-sass, mlir, node-v8, luajit, amdgpu, spirv, swift, ocaml, odin; "
                        "preprocess, haskell, haskell-core, and nim are rejected in MCP)"
                    ),
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": (
                        "Additional compiler flags validated against the adapter flag allowlist "
                        "(e.g. ['-O2', '-std=c++20'])"
                    ),
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                    "description": "Assembly syntax flavor for x86/x86-64 targets",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in output when a demangler is available",
                },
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
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path for relative includes and language "
                        "inference"
                    ),
                },
                "filetype": {
                    "type": "string",
                    "description": "Optional language/filetype hint (e.g. c, cpp, rust, python)",
                },
                "left_compiler": {
                    "type": "string",
                    "default": "auto",
                    "description": "Baseline compiler adapter ID (default: auto)",
                },
                "left_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Baseline compiler flags (defaults per adapter/language: ['-O0'] for "
                        "C/C++/CUDA/HIP/WASM, ['/Od'] for MSVC, ['-C','opt-level=0'] for Rust, "
                        "['-O','Debug'] for Zig, ['-Onone'] for Swift, ['-Oclassic'] for OCaml, "
                        "['-o:none'] for Odin, and [] for Python/SQL/Java/JS/Lua/Go/MLIR/SPIR-V)"
                    ),
                },
                "right_compiler": {
                    "type": "string",
                    "default": "auto",
                    "description": "Candidate compiler adapter ID (default: auto)",
                },
                "right_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Candidate compiler flags (defaults per adapter/language: ['-O3'] for "
                        "C/C++/CUDA/HIP/WASM, ['/O2'] for MSVC, ['-C','opt-level=3'] for Rust, "
                        "['-O','ReleaseFast'] for Zig, ['-O'] for Swift, ['-O3'] for OCaml, "
                        "['-o:speed'] for Odin, and [] for Python/SQL/Java/JS/Lua/Go/MLIR/SPIR-V)"
                    ),
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                    "description": "Assembly syntax flavor for x86/x86-64 targets",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in both compiled outputs",
                },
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
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path (enables relative #include and "
                        "language inference)"
                    ),
                },
                "label_a": {
                    "type": "string",
                    "default": "before",
                    "description": "Display label for baseline implementation",
                },
                "label_b": {
                    "type": "string",
                    "default": "after",
                    "description": "Display label for candidate implementation",
                },
                "filetype": {
                    "type": "string",
                    "description": "Optional language/filetype hint (e.g. c, cpp, rust, python)",
                },
                "compiler_id": {
                    "type": "string",
                    "default": "auto",
                    "description": "Compiler adapter ID used for both implementations",
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Additional compiler flags validated against the flag allowlist",
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                    "description": "Assembly syntax flavor for x86/x86-64 targets",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in compiled outputs",
                },
                "include_mca": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also run llvm-mca on both versions when available",
                },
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
            "llvm-mca throughput/IPC reports (for C/C++ targets), and structured optimization "
            "remarks (Clang optimization records, GCC -fopt-info, rustc -C remark) with per-kind "
            "counts. Defaults adapt to the inferred language."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {"type": "string", "description": "Source code to analyze"},
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path (enables relative #include and "
                        "language inference)"
                    ),
                },
                "filetype": {
                    "type": "string",
                    "description": (
                        "Optional language/filetype hint; inferred from source_path when omitted"
                    ),
                },
                "compiler_id": {
                    "type": "string",
                    "default": "auto",
                    "description": (
                        "Compiler adapter ID (defaults to 'auto' based on inferred language)"
                    ),
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional compiler flags (defaults per adapter/language: ['-O2'] for "
                        "C/C++/CUDA/HIP/WASM/OCaml, ['/O2'] for MSVC, ['-C','opt-level=2'] for "
                        "Rust, ['-O','ReleaseFast'] for Zig, ['-O'] for Swift, ['-o:speed'] for "
                        "Odin, and [] for Python/SQL/Java/JS/Lua/Go/MLIR/SPIR-V)"
                    ),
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
                    "description": "Assembly syntax flavor for x86/x86-64 targets",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in compiled output",
                },
            },
            "required": ["source_text"],
        },
    },
    {
        "name": "opt_pipeline",
        "description": (
            "Capture LLVM (Clang -emit-llvm -mllvm -print-after-all) or MLIR "
            "(mlir-opt --mlir-print-ir-after-all) optimization pass snapshots and per-pass "
            "diff counts. Enforces workspace confinement, isolated trust store, and adapter "
            "flag allowlists."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {
                    "type": "string",
                    "description": "C, C++, or MLIR source code to inspect across passes",
                },
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path (enables language inference and "
                        "relative #include)"
                    ),
                },
                "filetype": {
                    "type": "string",
                    "description": "Optional filetype/language hint (c, cpp, or mlir)",
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": (
                        "Additional Clang or mlir-opt flags validated against the adapter flag "
                        "allowlist"
                    ),
                },
                "changed_only": {
                    "type": "boolean",
                    "default": True,
                    "description": "Return only passes that modified the IR",
                },
                "strip_metadata": {
                    "type": "boolean",
                    "default": True,
                    "description": "Strip noisy LLVM metadata lines from pass snapshots",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in pass output",
                },
                "max_passes": {
                    "type": "integer",
                    "default": 50,
                    "description": "Maximum number of passes to return (clamped to 1..200)",
                },
                "timeout_ms": {
                    "type": "integer",
                    "default": 15000,
                    "description": "Optimization pass capture timeout in ms (clamped to 500..30000)",
                },
            },
            "required": ["source_text"],
        },
    },
    {
        "name": "source_cost",
        "description": (
            "Compile source code through a safe MCP adapter and aggregate instruction counts, "
            "estimated bytes, heat buckets, and optional llvm-mca cycles per source line."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_text": {
                    "type": "string",
                    "description": "Source code to compile and attribute cost per source line",
                },
                "source_path": {
                    "type": "string",
                    "description": (
                        "Optional workspace-confined file path (enables relative #include and "
                        "language inference)"
                    ),
                },
                "filetype": {
                    "type": "string",
                    "description": "Optional language/filetype hint (e.g. c, cpp, rust, python)",
                },
                "compiler_id": {
                    "type": "string",
                    "default": "auto",
                    "description": (
                        "Compiler adapter ID (must have safe_for_untrusted=true; call "
                        "list_compilers to inspect)"
                    ),
                },
                "extra_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Additional compiler flags validated against the flag allowlist",
                },
                "syntax": {
                    "type": "string",
                    "enum": ["intel", "att", "auto"],
                    "default": "intel",
                    "description": "Assembly syntax flavor for x86/x86-64 targets",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in compiled output",
                },
                "include_mca": {
                    "type": "boolean",
                    "default": False,
                    "description": "Join per-instruction llvm-mca cycles when supported/available",
                },
                "file_id": {
                    "type": "integer",
                    "description": "Optional file_id filter (0 = primary source file)",
                },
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
                    "description": (
                        "Opcode mnemonic (e.g. 'cmovg', 'csel', 'v_add_f32_e32', 'OpFAdd') "
                        "or full assembly line"
                    ),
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
                    "description": "Target ISA/runtime hint used to disambiguate mnemonics",
                },
                "compiler_id": {
                    "type": "string",
                    "description": "Optional vice compiler adapter ID hint for ISA inference",
                },
                "target": {
                    "type": "string",
                    "description": "Optional target triple hint (e.g. x86_64-linux-gnu, aarch64)",
                },
            },
            "required": ["mnemonic"],
        },
    },
    {
        "name": "inspect_binary",
        "description": (
            "Inspect a compiled binary/object file (.o/.so/.a/ELF/Mach-O/PE) inside the workspace "
            "root: list defined function symbols when 'symbol' is omitted, or disassemble a "
            "specific symbol."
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
                    "description": "Assembly syntax flavor for x86/x86-64 disassembly",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names in symbol listing and disassembly",
                },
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
                    "description": "Profile input format (defaults to auto-detection)",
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
                "alloc_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include only allocatable sections in size attribution",
                },
                "demangle": {
                    "type": "boolean",
                    "default": True,
                    "description": "Demangle symbol names for grouping and reporting",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "list_compilers",
        "description": (
            "List all 28 built-in adapters, user compilers.toml entries, and optional entry-point "
            "plugins along with their MCP `safe_for_untrusted` status (preprocess, haskell, "
            "haskell-core, and nim are excluded in untrusted MCP contexts)."
        ),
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


_DEFAULT_ARGS_BY_ADAPTER: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    # canonical_adapter_id -> (compare_left, compare_right, perf)
    "clang": (("-O0",), ("-O3",), ("-O2",)),
    "gcc": (("-O0",), ("-O3",), ("-O2",)),
    "llvm-ir": (("-O0",), ("-O3",), ("-O2",)),
    "llvm-mca": (("-O0",), ("-O3",), ("-O2",)),
    "objdump": (("-O0",), ("-O3",), ("-O2",)),
    "wasm": (("-O0",), ("-O3",), ("-O2",)),
    "cuda-ptx": (("-O0",), ("-O3",), ("-O2",)),
    "cuda-sass": (("-O0",), ("-O3",), ("-O2",)),
    "amdgpu": (("-O0",), ("-O3",), ("-O2",)),
    "msvc": (("/Od",), ("/O2",), ("/O2",)),
    "rustc": (("-C", "opt-level=0"), ("-C", "opt-level=3"), ("-C", "opt-level=2")),
    "zig": (("-O", "Debug"), ("-O", "ReleaseFast"), ("-O", "ReleaseFast")),
    "swift": (("-Onone",), ("-O",), ("-O",)),
    "ocaml": (("-Oclassic",), ("-O3",), ("-O2",)),
    "odin": (("-o:none",), ("-o:speed",), ("-o:speed",)),
    "nim": (("--opt:none",), ("--opt:speed",), ("--opt:speed",)),
}

_DEFAULT_ARGS_BY_LANG: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    "c": (("-O0",), ("-O3",), ("-O2",)),
    "cpp": (("-O0",), ("-O3",), ("-O2",)),
    "cuda": (("-O0",), ("-O3",), ("-O2",)),
    "hip": (("-O0",), ("-O3",), ("-O2",)),
    "rust": (("-C", "opt-level=0"), ("-C", "opt-level=3"), ("-C", "opt-level=2")),
    "zig": (("-O", "Debug"), ("-O", "ReleaseFast"), ("-O", "ReleaseFast")),
    "swift": (("-Onone",), ("-O",), ("-O",)),
    "ocaml": (("-Oclassic",), ("-O3",), ("-O2",)),
    "odin": (("-o:none",), ("-o:speed",), ("-o:speed",)),
    "nim": (("--opt:none",), ("--opt:speed",), ("--opt:speed",)),
}

_MCA_COMPATIBLE_COMPILERS: frozenset[str] = frozenset({"clang", "gcc", "llvm-ir", "llvm-mca"})


def _canonical_adapter_id(registry: CompilerRegistry | None, compiler_id: str) -> str:
    cid = compiler_id.strip()
    if not cid or cid.lower() == "auto":
        return "auto"
    if registry is not None:
        adapter = registry.get(cid)
        if adapter is not None:
            return adapter.id
    return cid.lower()


def _default_args_triplet(
    compiler_id: str,
    lang: str,
    *,
    registry: CompilerRegistry | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    cid = _canonical_adapter_id(registry, compiler_id)
    if cid and cid != "auto":
        return _DEFAULT_ARGS_BY_ADAPTER.get(cid, ((), (), ()))
    return _DEFAULT_ARGS_BY_LANG.get(lang.strip().lower(), ((), (), ()))


def _default_compare_args(
    compiler_id: str,
    lang: str,
    *,
    side: str,
    registry: CompilerRegistry | None = None,
) -> tuple[str, ...]:
    left, right, _perf = _default_args_triplet(compiler_id, lang, registry=registry)
    return left if side == "left" else right


def _default_perf_args(
    compiler_id: str,
    lang: str,
    *,
    registry: CompilerRegistry | None = None,
) -> tuple[str, ...]:
    _left, _right, perf = _default_args_triplet(compiler_id, lang, registry=registry)
    return perf


def _supports_llvm_mca(
    compiler_id: str, lang: str, *, registry: CompilerRegistry | None = None
) -> bool:
    cid = _canonical_adapter_id(registry, compiler_id)
    if cid and cid != "auto":
        return cid in _MCA_COMPATIBLE_COMPILERS
    return lang in ("c", "cpp")


def _is_path_policy_error(exc: Exception) -> bool:
    if isinstance(exc.__cause__, PathConfinementError):
        return True
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in (
            "nul byte",
            "symlink",
            "not a regular file",
            "escapes workspace",
            "outside the mcp workspace",
            "not accessible",
        )
    )


def _classify_binary_inspect_error(exc: Exception) -> _ToolPolicyError:
    if _is_path_policy_error(exc):
        return _ToolPolicyError(str(exc), error_kind="path_policy", hint=_REGULAR_FILE_HINT)
    if "symbol" in str(exc).lower():
        return _ToolPolicyError(
            str(exc),
            error_kind="invalid_symbol",
            hint="Pass a valid defined symbol name (omit 'symbol' to list available symbols).",
        )
    return _ToolPolicyError(
        str(exc),
        error_kind="inspect_error",
        hint="Verify the binary file and arguments, or omit 'symbol' to list symbols first.",
    )


def _classify_binary_size_error(exc: Exception) -> _ToolPolicyError:
    if _is_path_policy_error(exc):
        return _ToolPolicyError(str(exc), error_kind="path_policy", hint=_REGULAR_FILE_HINT)
    return _ToolPolicyError(
        str(exc),
        error_kind="binary_size_error",
        hint="Verify the binary file and size analysis arguments are valid.",
    )


class _ToolPolicyError(ValueError):
    """Tool-level policy/flag/adapter/path rejection returned with ``isError: true``."""

    def __init__(self, message: str, *, error_kind: str, hint: str) -> None:
        super().__init__(message)
        self.error_kind = error_kind
        self.hint = hint


_FLAG_POLICY_HINT = (
    "Use allowed optimization/standard flags (e.g. -O2, -O3, -std=c++20) or call "
    "list_compilers to inspect supported adapters."
)
_ADAPTER_POLICY_HINT = (
    "Call list_compilers to choose an adapter with safe_for_untrusted=true, "
    "or run via CLI/editor directly."
)
_WORKSPACE_PATH_HINT = "Choose a workspace-relative path inside the working directory."
_REGULAR_FILE_HINT = "Use an existing regular non-symlink file inside the workspace root."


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
        self._tool_handlers: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
            "list_compilers": self._tool_list_compilers,
            "compile_code": self._tool_compile_code,
            "compare_compilers": self._tool_compare_compilers,
            "compare_implementations": self._tool_compare_implementations,
            "analyze_performance": self._tool_analyze_performance,
            "opt_pipeline": self._tool_opt_pipeline,
            "source_cost": self._tool_source_cost,
            "explain_opcode": self._tool_explain_opcode,
            "inspect_binary": self._tool_inspect_binary,
            "profile_hotspots": self._tool_profile_hotspots,
            "binary_size": self._tool_binary_size,
        }

    def _as_source_path(self, raw: Any) -> str | None:
        """Validate a client-controlled ``source_path`` against the workspace root."""
        if raw is None:
            return None
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            raise _ToolPolicyError(
                "source_path must be a non-empty string",
                error_kind="invalid_path",
                hint=_WORKSPACE_PATH_HINT,
            )
        if self._workspace_root is None:
            return raw
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self._workspace_root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self._workspace_root):
            raise _ToolPolicyError(
                "source_path is outside the MCP workspace root",
                error_kind="path_outside_workspace",
                hint=_WORKSPACE_PATH_HINT,
            )
        if resolved == self._workspace_root:
            raise _ToolPolicyError(
                "source_path must point to a file inside the MCP workspace root",
                error_kind="invalid_path",
                hint=_WORKSPACE_PATH_HINT,
            )
        return str(resolved)

    def _confine_regular_file(self, raw: Any, *, field_name: str) -> str:
        """Validate that ``raw`` is a regular non-symlink file inside the workspace root."""
        if not isinstance(raw, str):
            raise ValueError(f"{field_name} must be a non-empty string")
        try:
            resolved, _st = confine_regular_file(raw, self._workspace_root)
        except PathConfinementError as exc:
            if exc.reason == "invalid":
                raise _ToolPolicyError(
                    f"{field_name} must be a non-empty string",
                    error_kind="invalid_path",
                    hint=_WORKSPACE_PATH_HINT,
                ) from exc
            if exc.reason == "escape":
                raise _ToolPolicyError(
                    f"{field_name} is outside the MCP workspace root",
                    error_kind="path_outside_workspace",
                    hint=_WORKSPACE_PATH_HINT,
                ) from exc
            if exc.reason == "symlink":
                raise _ToolPolicyError(
                    f"Symlinked {field_name} is disallowed in MCP",
                    error_kind="symlink_disallowed",
                    hint=_REGULAR_FILE_HINT,
                ) from exc
            if exc.reason == "not_regular":
                raise _ToolPolicyError(
                    f"{field_name} must be a regular file",
                    error_kind="not_regular_file",
                    hint=_REGULAR_FILE_HINT,
                ) from exc
            raise _ToolPolicyError(
                f"{field_name} is not accessible",
                error_kind="path_not_accessible",
                hint=_REGULAR_FILE_HINT,
            ) from exc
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

    @staticmethod
    def _tool_response(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                }
            ],
            "structuredContent": payload,
            "isError": is_error,
        }

    def _call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        handler = self._tool_handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown MCP tool: {name!r}")
        if arguments.get("compile_db_path") is not None:
            raise _ToolPolicyError(
                "compile_db_path is disabled in untrusted MCP contexts",
                error_kind="security_boundary",
                hint="Remove 'compile_db_path' from the MCP tool request.",
            )
        return handler(arguments)

    def _tool_list_compilers(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        _ = arguments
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
        return self._tool_response(payload)

    def _tool_compile_code(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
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
        return self._tool_response(res.to_dict(), is_error=not res.ok)

    def _resolve_default_compiler_id(
        self,
        compiler_id: str,
        *,
        filetype: str | None,
        source_path: str | None,
    ) -> str:
        if compiler_id.strip().lower() == "auto":
            resolved = self._registry.resolve("auto", filetype=filetype, source_path=source_path)
            if resolved is not None:
                return resolved.id
        return compiler_id

    def _tool_compare_compilers(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        source_text = arguments.get("source_text")
        if not isinstance(source_text, str):
            raise ValueError("compare_compilers requires string 'source_text'")
        src_path = self._as_source_path(arguments.get("source_path"))
        ft = str(arguments["filetype"]) if arguments.get("filetype") is not None else None
        inferred_lang = infer_source_language(filetype=ft, source_path=src_path)
        left_raw = arguments.get("left_compiler")
        left_compiler = str(left_raw) if left_raw is not None else "auto"
        right_raw = arguments.get("right_compiler")
        right_compiler = str(right_raw) if right_raw is not None else "auto"
        left_is_auto = left_compiler.strip().lower() == "auto"
        right_is_auto = right_compiler.strip().lower() == "auto"
        resolved_auto: str | None = None
        if (left_is_auto and arguments.get("left_args") is None) or (
            right_is_auto and arguments.get("right_args") is None
        ):
            resolved_auto = self._resolve_default_compiler_id(
                "auto", filetype=ft, source_path=src_path
            )
        left_args = (
            _as_str_tuple(arguments["left_args"])
            if arguments.get("left_args") is not None
            else _default_compare_args(
                resolved_auto if left_is_auto and resolved_auto else left_compiler,
                inferred_lang,
                side="left",
                registry=self._registry,
            )
        )
        right_args = (
            _as_str_tuple(arguments["right_args"])
            if arguments.get("right_args") is not None
            else _default_compare_args(
                resolved_auto if right_is_auto and resolved_auto else right_compiler,
                inferred_lang,
                side="right",
                registry=self._registry,
            )
        )
        syntax = _as_syntax(arguments.get("syntax"))
        demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")

        left_req = CompileRequest(
            source_text=source_text,
            source_path=src_path,
            filetype=ft,
            compiler_id=left_compiler,
            extra_args=left_args,
            syntax=syntax,
            demangle=demangle,
        )
        right_req = CompileRequest(
            source_text=source_text,
            source_path=src_path,
            filetype=ft,
            compiler_id=right_compiler,
            extra_args=right_args,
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
        return self._tool_response(compare_payload, is_error=not (left_res.ok and right_res.ok))

    def _tool_compare_implementations(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        code_a = arguments.get("code_a")
        code_b = arguments.get("code_b")
        if not isinstance(code_a, str) or not isinstance(code_b, str):
            raise ValueError("compare_implementations requires string 'code_a' and 'code_b'")
        src_path = self._as_source_path(arguments.get("source_path"))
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
            left_source_path=src_path,
            right_source_path=src_path,
            compiler_id=(
                str(arguments["compiler_id"])
                if arguments.get("compiler_id") is not None
                else "auto"
            ),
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
        return self._tool_response(payload_cmp, is_error=not diff_res.ok)

    def _tool_analyze_performance(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        source_text = arguments.get("source_text")
        if not isinstance(source_text, str):
            raise ValueError("analyze_performance requires string 'source_text'")
        src_path = self._as_source_path(arguments.get("source_path"))
        raw_ft = arguments.get("filetype")
        ft = str(raw_ft) if raw_ft is not None else None
        inferred_lang = infer_source_language(filetype=ft, source_path=src_path)
        compiler_id = (
            str(arguments["compiler_id"]) if arguments.get("compiler_id") is not None else "auto"
        )
        default_cid = (
            self._resolve_default_compiler_id(compiler_id, filetype=ft, source_path=src_path)
            if arguments.get("extra_args") is None
            else compiler_id
        )
        base_args = (
            _as_str_tuple(arguments["extra_args"])
            if arguments.get("extra_args") is not None
            else _default_perf_args(default_cid, inferred_lang, registry=self._registry)
        )
        mcpu = _as_safe_mcpu(arguments.get("mcpu"))
        pattern = _as_safe_remarks_pattern(arguments.get("remarks_pattern"))
        remarks_mode = _as_remarks_mode(arguments.get("remarks"), default="all", allow_off=False)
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

        mca_available = False
        mca_report_preview: list[str] = []
        mca_metrics = None
        if comp_res.ok and _supports_llvm_mca(
            comp_res.compiler.id or default_cid, inferred_lang, registry=self._registry
        ):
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
            if mca_res.ok:
                mca_available = True
                mca_metrics = extract_mca_metrics([ln.text for ln in mca_res.lines])
                mca_report_preview = [ln.text for ln in mca_res.lines[:40]]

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
            "mca_available": mca_available,
            "mca_report_preview": mca_report_preview,
            "error": None if comp_res.ok else (comp_res.error_kind or "compile_error"),
        }
        return self._tool_response(perf_payload, is_error=not comp_res.ok)

    def _tool_opt_pipeline(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        from vice_core import opt_pipeline as opt_pipeline_mod

        source_text = arguments.get("source_text")
        if not isinstance(source_text, str):
            raise ValueError("opt_pipeline requires string 'source_text'")
        src_path = self._as_source_path(arguments.get("source_path"))
        raw_ft = arguments.get("filetype")
        ft = str(raw_ft) if raw_ft is not None else None
        extra_args = _as_str_tuple(arguments.get("extra_args"))
        changed_only = _as_bool(
            arguments.get("changed_only"), default=True, field_name="changed_only"
        )
        strip_metadata = _as_bool(
            arguments.get("strip_metadata"), default=True, field_name="strip_metadata"
        )
        demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")
        max_passes_raw = arguments.get("max_passes", 50)
        if not isinstance(max_passes_raw, int) or isinstance(max_passes_raw, bool):
            raise ValueError("max_passes must be an integer")
        max_passes = max(1, min(max_passes_raw, 200))
        timeout_raw = arguments.get("timeout_ms", 15_000)
        if not isinstance(timeout_raw, int) or isinstance(timeout_raw, bool):
            raise ValueError("timeout_ms must be an integer")
        timeout_ms = max(500, min(timeout_raw, 30_000))

        is_mlir = opt_pipeline_mod.is_mlir_request(ft, src_path)
        inferred_lang = (
            "mlir" if is_mlir else infer_source_language(filetype=ft, source_path=src_path)
        )
        if not is_mlir and inferred_lang not in ("c", "cpp"):
            raise _ToolPolicyError(
                f"opt_pipeline does not support language {inferred_lang!r}",
                error_kind="unsupported_language",
                hint="Use opt_pipeline with C, C++, or MLIR sources (filetype: c, cpp, or mlir).",
            )

        target_id = "mlir" if is_mlir else "clang"
        adapter = self._registry.get(target_id)
        if adapter is None:
            raise _ToolPolicyError(
                f"Adapter {target_id!r} is unavailable",
                error_kind="adapter_unavailable",
                hint=_ADAPTER_POLICY_HINT,
            )
        _validate_mcp_adapter(adapter)
        _validate_mcp_extra_args(extra_args, adapter_flag_policy(adapter))

        result = opt_pipeline_mod.run_opt_pipeline(
            source_text=source_text,
            source_path=src_path,
            filetype=ft,
            extra_args=extra_args,
            changed_only=changed_only,
            strip_metadata=strip_metadata,
            demangle=demangle,
            max_passes=max_passes,
            timeout_ms=timeout_ms,
            trust_store=self._trust_store,
        )
        return self._tool_response(result.to_dict(), is_error=not result.ok)

    def _tool_source_cost(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        from vice_core.parsers.llvm_mca import McaInstructionMetric, parse_llvm_mca_metrics
        from vice_core.source_cost import compute_source_cost

        source_text = arguments.get("source_text")
        if not isinstance(source_text, str):
            raise ValueError("source_cost requires string 'source_text'")
        src_path = self._as_source_path(arguments.get("source_path"))
        raw_ft = arguments.get("filetype")
        ft = str(raw_ft) if raw_ft is not None else None
        inferred_lang = infer_source_language(filetype=ft, source_path=src_path)
        compiler_id = (
            str(arguments["compiler_id"]) if arguments.get("compiler_id") is not None else "auto"
        )
        extra_args = _as_str_tuple(arguments.get("extra_args"))
        syntax = _as_syntax(arguments.get("syntax"))
        demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")
        include_mca = _as_bool(
            arguments.get("include_mca"), default=False, field_name="include_mca"
        )
        file_id_raw = arguments.get("file_id")
        if file_id_raw is not None and (
            not isinstance(file_id_raw, int) or isinstance(file_id_raw, bool) or file_id_raw < 0
        ):
            raise ValueError("file_id must be a non-negative integer")

        comp_res = compile_source(
            CompileRequest(
                source_text=source_text,
                source_path=src_path,
                filetype=ft,
                compiler_id=compiler_id,
                extra_args=extra_args,
                syntax=syntax,
                demangle=demangle,
            ),
            registry=self._registry,
            trust_store=self._trust_store,
            validate_extra_args=_validate_mcp_extra_args,
            validate_adapter=_validate_mcp_adapter,
        )
        mca_metrics: tuple[McaInstructionMetric, ...] = ()
        if (
            include_mca
            and comp_res.ok
            and _supports_llvm_mca(compiler_id, inferred_lang, registry=self._registry)
        ):
            mca_res = compile_source(
                CompileRequest(
                    source_text=source_text,
                    source_path=src_path,
                    filetype=ft,
                    compiler_id="llvm-mca",
                    extra_args=extra_args,
                    syntax=syntax,
                    demangle=demangle,
                ),
                registry=self._registry,
                trust_store=self._trust_store,
                validate_extra_args=_validate_mcp_extra_args,
                validate_adapter=_validate_mcp_adapter,
            )
            if mca_res.ok:
                mca_metrics = parse_llvm_mca_metrics("\n".join(ln.text for ln in mca_res.lines))

        report = compute_source_cost(comp_res, mca_metrics=mca_metrics, file_id=file_id_raw)
        return self._tool_response(report.to_dict(), is_error=not report.ok)

    def _tool_explain_opcode(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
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
        return self._tool_response(explain_payload)

    def _tool_inspect_binary(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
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
            raise _classify_binary_inspect_error(exc) from exc
        return self._tool_response(bin_res.to_dict(), is_error=not bin_res.ok)

    def _tool_profile_hotspots(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        from vice_core.binary_inspect import BinaryInspectError, disassemble_binary_symbol
        from vice_core.profile import (
            ProfileSecurityError,
            load_profile_file,
            map_profile_samples,
        )
        from vice_core.schema import AsmLine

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
            if isinstance(exc, ProfileSecurityError):
                raise _ToolPolicyError(
                    str(exc),
                    error_kind="path_policy",
                    hint=_REGULAR_FILE_HINT,
                ) from exc
            raise ValueError(str(exc)) from exc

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
                raise _classify_binary_inspect_error(exc) from exc

        prof_report = map_profile_samples(
            parsed_prof,
            asm_lines=asm_lines,
            files=files,
            symbol_filter=symbol,
            top_n=capped_top,
        )
        return self._tool_response(prof_report.to_dict(), is_error=not prof_report.ok)

    def _tool_binary_size(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        from vice_core.binary_size import (
            BinarySizeError,
            analyze_binary_size,
            diff_binary_sizes,
        )

        raw_path = arguments.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise ValueError("binary_size requires a non-empty string 'path'")
        demangle = _as_bool(arguments.get("demangle"), default=True, field_name="demangle")
        alloc_only = _as_bool(arguments.get("alloc_only"), default=False, field_name="alloc_only")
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
            raise _classify_binary_size_error(exc) from exc
        return self._tool_response(payload, is_error=not ok_flag)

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
            except FlagPolicyError as exc:
                self._send_result(
                    out,
                    req_id,
                    self._tool_response(
                        {
                            "ok": False,
                            "error": str(exc),
                            "error_kind": "flag_policy",
                            "hint": _FLAG_POLICY_HINT,
                        },
                        is_error=True,
                    ),
                )
                return
            except SecurityBoundaryError as exc:
                self._send_result(
                    out,
                    req_id,
                    self._tool_response(
                        {
                            "ok": False,
                            "error": str(exc),
                            "error_kind": "security_boundary",
                            "hint": _ADAPTER_POLICY_HINT,
                        },
                        is_error=True,
                    ),
                )
                return
            except _ToolPolicyError as exc:
                self._send_result(
                    out,
                    req_id,
                    self._tool_response(
                        {
                            "ok": False,
                            "error": str(exc),
                            "error_kind": exc.error_kind,
                            "hint": exc.hint,
                        },
                        is_error=True,
                    ),
                )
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
