"""Compiler adapter registry and high-level ``compile_source`` orchestrator."""

from __future__ import annotations

import inspect
import json
import re
import subprocess
import threading
import tomllib
import weakref
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from vice_core.adapters.amdgpu import AmdgpuAdapter
from vice_core.adapters.base import (
    CompilerAdapter,
    CompilerDescriptor,
    DemanglerAware,
    ExecutableAdapter,
    ProjectArgsExecutableAdapter,
    ProjectNoticesAdapter,
    RemarksAdapter,
    RemarksUnsupportedInfo,
    SupportsRemarksFlag,
    TrustedRootBuildCommand,
)
from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter, infer_c_cpp_language
from vice_core.adapters.cuda import CudaPtxAdapter, CudaSassAdapter
from vice_core.adapters.custom import CustomAdapter
from vice_core.adapters.go import GoAdapter
from vice_core.adapters.haskell import HaskellAsmAdapter, HaskellCoreAdapter
from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.llvm_ir import LlvmIrAdapter
from vice_core.adapters.llvm_mca import LlvmMcaAdapter
from vice_core.adapters.luajit import LuaJitAdapter
from vice_core.adapters.mlir import MlirAdapter
from vice_core.adapters.msvc import MsvcAdapter
from vice_core.adapters.nim_odin import NimAdapter, OdinAdapter
from vice_core.adapters.node_v8 import NodeV8Adapter
from vice_core.adapters.objdump import ObjdumpAdapter
from vice_core.adapters.ocaml import OcamlAdapter
from vice_core.adapters.preprocess import PreprocessAdapter
from vice_core.adapters.python_ast import PythonAstAdapter
from vice_core.adapters.python_dis import PythonDisAdapter
from vice_core.adapters.rust import RustcAdapter
from vice_core.adapters.spirv import SpirvAdapter
from vice_core.adapters.sqlite_vdbe import SqliteVdbeAdapter
from vice_core.adapters.swift import SwiftAdapter
from vice_core.adapters.wasm import WasmAdapter
from vice_core.adapters.zig import ZigAdapter
from vice_core.compile_db import CompileDbTooLargeError, lookup_compile_flags
from vice_core.config import (
    SecurityBoundaryError,
    WorkspaceTrustStore,
    load_project_config,
    load_user_compilers,
)
from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.flag_policy import FlagPolicy, adapter_flag_policy
from vice_core.parsers.opt_remarks import (
    MAX_REMARKS,
    filter_remarks,
    resolve_remarks,
    strip_rustc_remarks,
)
from vice_core.plugins import PluginLoadError, discover_plugin_adapters
from vice_core.runner import run_command_spec
from vice_core.schema import (
    CompilationResult,
    CompileRequest,
    CompilerInfo,
    CompileStats,
    Diagnostic,
    OptRemark,
)

_AUXILIARY_ANALYSIS_IDS: frozenset[str] = frozenset(
    {
        "cuda-sass",
        "haskell-core",
        "llvm-ir",
        "llvm-mca",
        "objdump",
        "preprocess",
        "python-ast",
        "wasm",
    }
)

_FILETYPE_TO_LANG: dict[str, str] = {
    "c": "c",
    "cpp": "cpp",
    "c++": "cpp",
    "cxx": "cpp",
    "cc": "cpp",
    "cuda": "cuda",
    "cu": "cuda",
    "hip": "hip",
    "glsl": "glsl",
    "hlsl": "hlsl",
    "opencl": "opencl",
    "mlir": "mlir",
    "python": "python",
    "py": "python",
    "java": "java",
    "rust": "rust",
    "rs": "rust",
    "go": "go",
    "golang": "go",
    "zig": "zig",
    "swift": "swift",
    "ocaml": "ocaml",
    "haskell": "haskell",
    "hs": "haskell",
    "nim": "nim",
    "odin": "odin",
    "sql": "sql",
    "javascript": "javascript",
    "js": "javascript",
    "lua": "lua",
}

_EXT_TO_LANG: dict[str, str] = {
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".h": "cpp",
    ".cu": "cuda",
    ".cuh": "cuda",
    ".hip": "hip",
    ".comp": "glsl",
    ".glsl": "glsl",
    ".vert": "glsl",
    ".frag": "glsl",
    ".hlsl": "hlsl",
    ".cl": "opencl",
    ".mlir": "mlir",
    ".py": "python",
    ".pyi": "python",
    ".java": "java",
    ".rs": "rust",
    ".go": "go",
    ".zig": "zig",
    ".swift": "swift",
    ".ml": "ocaml",
    ".mli": "ocaml",
    ".hs": "haskell",
    ".lhs": "haskell",
    ".nim": "nim",
    ".odin": "odin",
    ".sql": "sql",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".lua": "lua",
}


def infer_source_language(
    *,
    filetype: str | None = None,
    source_path: str | None = None,
) -> str:
    """Infer canonical vice language tag from editor filetype or source extension."""
    if filetype:
        mapped = _FILETYPE_TO_LANG.get(filetype.strip().lower())
        if mapped:
            return mapped
    if source_path:
        ext = Path(source_path).suffix.lower()
        mapped = _EXT_TO_LANG.get(ext)
        if mapped:
            return mapped
    lang = infer_c_cpp_language(filetype=filetype, source_path=source_path, default_lang="cpp")
    return "cpp" if lang == "c++" else lang


class CompilerRegistry:
    """Registry combining built-in adapters with user-owned ``compilers.toml`` adapters."""

    def __init__(
        self,
        *,
        user_config_path: Path | None = None,
        load_defaults: bool = True,
        load_plugins: bool = True,
        demangler: Demangler | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._adapters: dict[str, CompilerAdapter] = {}
        self._aliases: dict[str, str] = {}
        self._plugin_errors: list[PluginLoadError] = []
        self._config_errors: list[str] = []
        if load_defaults:
            self.register(ClangAdapter(adapter_id="clang", demangler=demangler))
            self.register(GccAdapter(adapter_id="gcc", demangler=demangler))
            self.register(LlvmIrAdapter(adapter_id="llvm-ir", demangler=demangler))
            self.register(LlvmMcaAdapter(adapter_id="llvm-mca"))
            self.register(ObjdumpAdapter(adapter_id="objdump", demangler=demangler))
            self.register(WasmAdapter(adapter_id="wasm", demangler=demangler))
            self.register(RustcAdapter(adapter_id="rustc", demangler=demangler))
            self.register(MsvcAdapter(adapter_id="msvc", demangler=demangler))
            self.register(ZigAdapter(adapter_id="zig", demangler=demangler))
            self.register(GoAdapter(adapter_id="go"))
            self.register(PythonDisAdapter(adapter_id="python-dis"))
            self.register(PythonAstAdapter(adapter_id="python-ast"))
            self.register(JavaAdapter(adapter_id="java"))
            self.register(PreprocessAdapter(adapter_id="preprocess", demangler=demangler))
            self.register(SqliteVdbeAdapter(adapter_id="sqlite"))
            self.register(CudaPtxAdapter(adapter_id="cuda-ptx", demangler=demangler))
            self.register(CudaSassAdapter(adapter_id="cuda-sass", demangler=demangler))
            self.register(MlirAdapter(adapter_id="mlir"))
            self.register(NodeV8Adapter())
            self.register(LuaJitAdapter())
            self.register(AmdgpuAdapter(adapter_id="amdgpu", demangler=demangler))
            self.register(SpirvAdapter(adapter_id="spirv"))
            self.register(SwiftAdapter(adapter_id="swift", demangler=demangler))
            self.register(OcamlAdapter(adapter_id="ocaml"))
            self.register(HaskellAsmAdapter(adapter_id="haskell"))
            self.register(HaskellCoreAdapter(adapter_id="haskell-core"))
            self.register(NimAdapter(adapter_id="nim", demangler=demangler))
            self.register(OdinAdapter(adapter_id="odin", demangler=demangler))
            self._aliases["clang++"] = "clang"
            self._aliases["g++"] = "gcc"
            self._aliases["ir"] = "llvm-ir"
            self._aliases["clang-ir"] = "llvm-ir"
            self._aliases["mca"] = "llvm-mca"
            self._aliases["disasm"] = "objdump"
            self._aliases["wat"] = "wasm"
            self._aliases["rust"] = "rustc"
            self._aliases["cl"] = "msvc"
            self._aliases["python"] = "python-dis"
            self._aliases["py"] = "python-dis"
            self._aliases["dis"] = "python-dis"
            self._aliases["ast"] = "python-ast"
            self._aliases["javac"] = "java"
            self._aliases["javap"] = "java"
            self._aliases["jvm"] = "java"
            self._aliases["pp"] = "preprocess"
            self._aliases["cpp-e"] = "preprocess"
            self._aliases["sql"] = "sqlite"
            self._aliases["vdbe"] = "sqlite"
            self._aliases["cuda"] = "cuda-ptx"
            self._aliases["ptx"] = "cuda-ptx"
            self._aliases["nvcc"] = "cuda-ptx"
            self._aliases["sass"] = "cuda-sass"
            self._aliases["mlir-opt"] = "mlir"
            self._aliases["js"] = "node-v8"
            self._aliases["v8"] = "node-v8"
            self._aliases["ignition"] = "node-v8"
            self._aliases["lua"] = "luajit"
            self._aliases["hip"] = "amdgpu"
            self._aliases["rocm"] = "amdgpu"
            self._aliases["amdgcn"] = "amdgpu"
            self._aliases["hipcc"] = "amdgpu"
            self._aliases["spv"] = "spirv"
            self._aliases["spirv-dis"] = "spirv"
            self._aliases["glslang"] = "spirv"
            self._aliases["vulkan"] = "spirv"
            self._aliases["glsl"] = "spirv"
            self._aliases["hlsl"] = "spirv"
            self._aliases["opencl"] = "spirv"
            self._aliases["swiftc"] = "swift"
            self._aliases["ocamlopt"] = "ocaml"
            self._aliases["ghc"] = "haskell"
            self._aliases["hs"] = "haskell"
            self._aliases["ghc-core"] = "haskell-core"
            self._aliases["haskell-simpl"] = "haskell-core"
            self._aliases["nimc"] = "nim"
            self._aliases["odinc"] = "odin"
            if load_plugins:
                plugin_adapters, plugin_errors = discover_plugin_adapters()
                self._plugin_errors.extend(plugin_errors)
                for plugin_adapter in plugin_adapters:
                    self.register(plugin_adapter)
            try:
                user_cfgs = load_user_compilers(user_config_path)
            except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
                self._config_errors.append(f"compilers.toml error: {exc}")
                user_cfgs = []
            for cfg in user_cfgs:
                self.register(CustomAdapter(cfg, demangler=demangler))

    @property
    def plugin_errors(self) -> tuple[PluginLoadError, ...]:
        return tuple(self._plugin_errors)

    @property
    def config_errors(self) -> tuple[str, ...]:
        return tuple(self._config_errors)

    def register(self, adapter: CompilerAdapter) -> None:
        with self._lock:
            self._adapters[adapter.id] = adapter

    def get(self, compiler_id: str) -> CompilerAdapter | None:
        with self._lock:
            canonical = self._aliases.get(compiler_id, compiler_id)
            return self._adapters.get(canonical)

    def list_compilers(self) -> list[CompilerDescriptor]:
        with self._lock:
            adapters = list(self._adapters.values())
        return [adapter.detect() for adapter in adapters]

    def resolve(
        self,
        compiler_id: str,
        *,
        filetype: str | None = None,
        source_path: str | None = None,
    ) -> CompilerAdapter | None:
        if compiler_id and compiler_id != "auto":
            return self.get(compiler_id)

        # Auto-select the first available primary compiler matching inferred language.
        # Filter by adapter.languages BEFORE calling detect() to avoid probing unrelated
        # toolchains (e.g. spawning vswhere/clang/rustc when opening a .py file!).
        target_lang = infer_source_language(filetype=filetype, source_path=source_path)
        probed: dict[str, bool] = {}
        with self._lock:
            adapters = list(self._adapters.values())

        def _is_available(adapter: CompilerAdapter) -> bool:
            cached = probed.get(adapter.id)
            if cached is None:
                cached = adapter.detect().available
                probed[adapter.id] = cached
            return cached

        for adapter in adapters:
            if adapter.id in _AUXILIARY_ANALYSIS_IDS:
                continue
            langs = adapter.languages
            if langs and target_lang not in langs:
                continue
            if _is_available(adapter):
                return adapter

        # Secondary pass: allow auxiliary views matching the language if no primary matched.
        for adapter in adapters:
            langs = adapter.languages
            if langs and target_lang not in langs:
                continue
            if _is_available(adapter):
                return adapter

        # Fallback: first available compiler regardless of language tag.
        for adapter in adapters:
            if _is_available(adapter):
                return adapter
        return None


def _load_project_context(
    req: CompileRequest,
    store: WorkspaceTrustStore,
) -> tuple[str, list[str], str | None, Path | None, list[Diagnostic], CompilationResult | None]:
    """Load trusted `.vice.toml` and `compile_commands.json` context for ``req``."""
    project_args: list[str] = []
    cwd_override: str | None = None
    trusted_root: Path | None = None
    notices: list[Diagnostic] = []
    compiler_id = req.compiler_id

    if not req.source_path:
        return compiler_id, project_args, cwd_override, trusted_root, notices, None

    src_path = Path(req.source_path)
    try:
        proj_cfg, untrusted_vice_toml = load_project_config(src_path, trust_store=store)
    except SecurityBoundaryError as exc:
        failure = CompilationResult.failure(
            compiler=CompilerInfo(id=compiler_id, executable=""),
            error_kind="internal_error",
            exit_code=1,
            raw_stderr=str(exc),
            diagnostics=(
                Diagnostic(
                    file=str(src_path), line=None, col=None, severity="error", message=str(exc)
                ),
            ),
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
        )
        return compiler_id, project_args, cwd_override, trusted_root, notices, failure
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        proj_cfg = None
        untrusted_vice_toml = None
        notices.append(
            Diagnostic(
                file=str(src_path),
                line=None,
                col=None,
                severity="warning",
                message=f"Malformed .vice.toml ignored: {exc}",
            )
        )

    if untrusted_vice_toml is not None:
        notices.append(
            Diagnostic(
                file=str(untrusted_vice_toml),
                line=None,
                col=None,
                severity="note",
                message=(
                    f"Untrusted project config ignored: {untrusted_vice_toml}. "
                    "Run :ViceTrust to allow project flags."
                ),
            )
        )
    elif proj_cfg is not None:
        project_args.extend(proj_cfg.flags)
        if proj_cfg.source_file is not None:
            trusted_root = proj_cfg.source_file.parent
        if compiler_id == "auto" and proj_cfg.default_compiler:
            compiler_id = proj_cfg.default_compiler

    try:
        db_match, untrusted_db = lookup_compile_flags(src_path, trust_store=store)
    except CompileDbTooLargeError as exc:
        db_match = None
        untrusted_db = None
        notices.append(
            Diagnostic(
                file=str(exc.db_path),
                line=None,
                col=None,
                severity="warning",
                message=f"Oversized compile_commands.json ignored: {exc}",
            )
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        db_match = None
        untrusted_db = None
        notices.append(
            Diagnostic(
                file=str(src_path),
                line=None,
                col=None,
                severity="warning",
                message=f"Malformed compile_commands.json ignored: {exc}",
            )
        )

    if untrusted_db is not None:
        notices.append(
            Diagnostic(
                file=str(untrusted_db),
                line=None,
                col=None,
                severity="note",
                message=(
                    f"Untrusted compile_commands.json ignored: {untrusted_db}. "
                    "Run :ViceTrust to allow project compile flags."
                ),
            )
        )
    elif db_match is not None:
        project_args.extend(db_match.args)
        cwd_override = db_match.directory

    return compiler_id, project_args, cwd_override, trusted_root, notices, None


_MANGLED_TOKEN_RE = re.compile(r"(?<![\w$.])(?:_Z|__Z|_R)[A-Za-z0-9_$.]+")


def _demangle_remarks(
    remarks: tuple[OptRemark, ...], demangler: Demangler | None
) -> tuple[OptRemark, ...]:
    """Demangle remark ``function`` names and mangled tokens in messages (one batch)."""
    symbols: set[str] = set()
    for remark in remarks:
        if remark.function and is_mangled(remark.function):
            symbols.add(remark.function)
        symbols.update(t for t in _MANGLED_TOKEN_RE.findall(remark.message) if is_mangled(t))
    if not symbols:
        return remarks
    table = (demangler or get_default_demangler()).demangle_many(sorted(symbols))
    if all(table.get(sym, sym) == sym for sym in symbols):
        return remarks

    def _sub(match: re.Match[str]) -> str:
        return table.get(match.group(0), match.group(0))

    return tuple(
        replace(
            remark,
            function=table.get(remark.function, remark.function) if remark.function else None,
            message=_MANGLED_TOKEN_RE.sub(_sub, remark.message),
        )
        for remark in remarks
    )


_ACCEPT_KWARG_LOCK = threading.Lock()
_ACCEPT_KWARG_CACHE: weakref.WeakKeyDictionary[
    type, dict[tuple[str, str], tuple[weakref.ReferenceType[Any], bool]]
] = weakref.WeakKeyDictionary()


def _inspect_accepts_kwarg(method: Any, kwarg: str) -> bool:
    try:
        params = inspect.signature(method).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        (
            p.name == kwarg
            and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        )
        or p.kind is inspect.Parameter.VAR_KEYWORD
        for p in params
    )


def _accepts_kwarg(cls: type, method_name: str, kwarg: str) -> bool:
    """Return True if ``cls.<method_name>`` accepts ``kwarg`` explicitly or via ``**kwargs``."""
    method = getattr(cls, method_name, None)
    if not callable(method):
        return False
    subkey = (method_name, kwarg)
    with _ACCEPT_KWARG_LOCK:
        per_cls = _ACCEPT_KWARG_CACHE.get(cls)
        cached = per_cls.get(subkey) if per_cls is not None else None
        if cached is not None and cached[0]() is method:
            return cached[1]
    result = _inspect_accepts_kwarg(method, kwarg)
    try:
        method_ref = weakref.ref(method)
    except TypeError:
        return result
    with _ACCEPT_KWARG_LOCK:
        per_cls = _ACCEPT_KWARG_CACHE.get(cls)
        if per_cls is None:
            per_cls = {}
            _ACCEPT_KWARG_CACHE[cls] = per_cls
        per_cls[subkey] = (method_ref, result)
    return result


def _collect_remarks(
    adapter: CompilerAdapter,
    req: CompileRequest,
    run_res: Any,
    files: tuple[str, ...],
) -> tuple[tuple[OptRemark, ...], tuple[str, ...], tuple[Diagnostic, ...]]:
    """Parse, filter, resolve and demangle opt-in optimization remarks."""
    if req.remarks == "off":
        return (), files, ()
    supports_remarks = (
        adapter.supports_remarks if isinstance(adapter, SupportsRemarksFlag) else True
    )
    if not isinstance(adapter, RemarksAdapter) or not supports_remarks:
        reason = (
            adapter.remarks_unsupported_reason
            if isinstance(adapter, RemarksUnsupportedInfo) and adapter.remarks_unsupported_reason
            else "the adapter does not implement parse_remarks()"
        )
        return (
            (),
            files,
            (
                Diagnostic(
                    file=str(req.source_path or ""),
                    line=None,
                    col=None,
                    severity="note",
                    message=f"Optimization remarks are not supported by {adapter.id!r}: {reason}",
                ),
            ),
        )
    raw = adapter.parse_remarks(getattr(run_res, "remarks_text", ""), run_res.stderr, req)
    raw = filter_remarks(raw, req.remarks)
    remarks, files = resolve_remarks(raw, files, source_path=req.source_path, limit=MAX_REMARKS)
    cap_hit = len(raw) > MAX_REMARKS and len(remarks) >= MAX_REMARKS
    if req.demangle and remarks:
        demangler = adapter.demangler if isinstance(adapter, DemanglerAware) else None
        remarks = _demangle_remarks(remarks, demangler)
    note_list: list[Diagnostic] = []
    if getattr(run_res, "remarks_truncated", False):
        note_list.append(
            Diagnostic(
                file=str(req.source_path or ""),
                line=None,
                col=None,
                severity="note",
                message=(
                    "Optimization record truncated at max_output_bytes "
                    f"({req.max_output_bytes} bytes); remarks are incomplete"
                ),
            )
        )
    if cap_hit:
        note_list.append(
            Diagnostic(
                file=str(req.source_path or ""),
                line=None,
                col=None,
                severity="note",
                message=(
                    f"Optimization remarks capped at {MAX_REMARKS} matching {req.remarks!r} "
                    "entries; refine the mode to see others"
                ),
            )
        )
    used_stderr_remarks = not getattr(run_res, "remarks_text", "").strip() and (
        adapter.id == "rustc" or "clang" in adapter.id
    )
    if getattr(run_res, "truncated", False) and used_stderr_remarks:
        note_list.append(
            Diagnostic(
                file=str(req.source_path or ""),
                line=None,
                col=None,
                severity="note",
                message=(
                    "Compiler output truncated at max_output_bytes "
                    f"({req.max_output_bytes} bytes); stderr remarks may be incomplete"
                ),
            )
        )
    return remarks, files, tuple(note_list)


def _result_from_run(
    adapter: CompilerAdapter,
    req: CompileRequest,
    comp_info: CompilerInfo,
    run_res: Any,
    untrusted_notices: Sequence[Diagnostic],
) -> CompilationResult:
    """Convert a subprocess :class:`RunResult` into a validated :class:`CompilationResult`."""
    parsed_diags = adapter.parse_diagnostics(run_res.stderr, req)
    all_diags = (*untrusted_notices, *parsed_diags)

    if run_res.not_found:
        return CompilationResult.failure(
            compiler=comp_info,
            error_kind="compiler_not_found",
            exit_code=run_res.exit_code,
            raw_stderr=run_res.stderr,
            diagnostics=all_diags,
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
            compile_ms=run_res.compile_ms,
        )

    if run_res.cancelled:
        return CompilationResult.failure(
            compiler=comp_info,
            error_kind="cancelled",
            exit_code=run_res.exit_code,
            raw_stderr=run_res.stderr or "Compilation cancelled",
            diagnostics=all_diags,
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
            compile_ms=run_res.compile_ms,
        )

    if run_res.timed_out:
        return CompilationResult.failure(
            compiler=comp_info,
            error_kind="timeout",
            exit_code=run_res.exit_code,
            raw_stderr=run_res.stderr or f"Compilation timed out after {req.timeout_ms}ms",
            diagnostics=all_diags,
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
            compile_ms=run_res.compile_ms,
        )

    if run_res.exit_code != 0 and not run_res.truncated:
        return CompilationResult.failure(
            compiler=comp_info,
            error_kind="compile_error",
            exit_code=run_res.exit_code,
            raw_stderr=run_res.stderr,
            diagnostics=all_diags,
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
            compile_ms=run_res.compile_ms,
        )

    parsed_asm = adapter.parse_assembly(run_res.stdout, req)
    remarks, files, remark_notes = _collect_remarks(adapter, req, run_res, parsed_asm.files)
    raw_stderr = (
        strip_rustc_remarks(run_res.stderr)
        if adapter.id == "rustc" and req.remarks != "off"
        else run_res.stderr
    )
    return CompilationResult(
        request_id=req.request_id,
        buffer_tick=req.buffer_tick,
        ok=True,
        error_kind=None,
        exit_code=0 if run_res.truncated else run_res.exit_code,
        truncated=run_res.truncated or parsed_asm.truncated,
        compiler=comp_info,
        files=files,
        lines=parsed_asm.lines,
        mappings=parsed_asm.mappings,
        diagnostics=(*all_diags, *remark_notes),
        remarks=remarks,
        raw_stderr=raw_stderr,
        stats=CompileStats(
            compile_ms=run_res.compile_ms,
            instruction_count=parsed_asm.instruction_count,
            raw_bytes=run_res.raw_bytes,
        ),
    )


def compile_source(
    req: CompileRequest,
    *,
    registry: CompilerRegistry | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    validate_extra_args: Callable[[tuple[str, ...], FlagPolicy | None], None] | None = None,
    validate_adapter: Callable[[CompilerAdapter], None] | None = None,
) -> CompilationResult:
    """Execute an end-to-end compilation and return a validated Schema v1 result.

    ``validate_adapter`` and ``validate_extra_args`` let untrusted front-ends (MCP, CI)
    enforce adapter-safety policy and check ``req.extra_args`` against the flag allowlist
    of the adapter that will actually run (after ``auto`` / project ``default_compiler``
    resolution). They must raise to reject.
    """
    reg = registry or CompilerRegistry()
    store = trust_store or WorkspaceTrustStore()

    compiler_id, project_args, cwd_override, trusted_root, untrusted_notices, early_failure = (
        _load_project_context(req, store)
    )
    if early_failure is not None:
        return early_failure

    adapter = reg.resolve(compiler_id, filetype=req.filetype, source_path=req.source_path)
    if adapter is None:
        return CompilationResult.failure(
            compiler=CompilerInfo(id=compiler_id, executable=""),
            error_kind="compiler_not_found",
            exit_code=127,
            raw_stderr=f"Compiler not found or unavailable: {compiler_id!r}",
            diagnostics=tuple(untrusted_notices),
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
        )

    if validate_adapter is not None:
        validate_adapter(adapter)

    if validate_extra_args is not None:
        validate_extra_args(req.extra_args, adapter_flag_policy(adapter))

    adapter_cls: Any = type(adapter)
    try:
        if _accepts_kwarg(adapter_cls, "build_command", "trusted_root"):
            spec = cast(TrustedRootBuildCommand, adapter).build_command(
                req,
                project_args=project_args,
                cwd_override=cwd_override,
                trusted_root=trusted_root,
            )
        else:
            spec = adapter.build_command(
                req,
                project_args=project_args,
                cwd_override=cwd_override,
            )
    except SecurityBoundaryError as exc:
        return CompilationResult.failure(
            compiler=CompilerInfo(id=adapter.id, executable=""),
            error_kind="internal_error",
            exit_code=1,
            raw_stderr=str(exc),
            diagnostics=(
                *untrusted_notices,
                Diagnostic(
                    file=str(req.source_path or ""),
                    line=None,
                    col=None,
                    severity="error",
                    message=str(exc),
                ),
            ),
            request_id=req.request_id,
            buffer_tick=req.buffer_tick,
        )
    if isinstance(adapter, ProjectNoticesAdapter):
        untrusted_notices.extend(adapter.project_notices(req, trusted_root=trusted_root))
    comp_info = adapter.compiler_info(spec)

    if isinstance(adapter, ExecutableAdapter):
        if _accepts_kwarg(adapter_cls, "execute", "project_args"):
            run_res = cast(ProjectArgsExecutableAdapter, adapter).execute(
                req,
                spec,
                project_args=project_args,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
        else:
            run_res = adapter.execute(
                req,
                spec,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
    else:
        run_res = run_command_spec(
            spec,
            req.source_text,
            timeout_ms=req.timeout_ms,
            max_output_bytes=req.max_output_bytes,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )

    return _result_from_run(adapter, req, comp_info, run_res, untrusted_notices)
