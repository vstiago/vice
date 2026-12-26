"""Versioned Schema v1 data contracts and JSON codec for vice-core.

Every compiler adapter emits a normalized :class:`CompilationResult` matching
``docs/ARCHITECTURE.md`` (Schema v1), keeping editor views, CLI output, and AI
consumers completely independent of compiler/platform specifics.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, cast

SCHEMA_VERSION: int = 1

LineKind = Literal["label", "instruction", "directive", "data", "comment"]
Severity = Literal["error", "warning", "note"]
ErrorKind = Literal["compile_error", "compiler_not_found", "timeout", "internal_error", "cancelled"]
InputMode = Literal["stdin", "file"]
OutputMode = Literal["stdout", "file"]
SyntaxFlavor = Literal["intel", "att", "auto"]
AbiKind = Literal["itanium", "msvc", "rust", "auto"]
RemarkKind = Literal["passed", "missed", "analysis"]
RemarksMode = Literal["off", "missed", "passed", "analysis", "all"]

VALID_REMARK_KINDS: frozenset[str] = frozenset({"passed", "missed", "analysis"})
VALID_REMARKS_MODES: frozenset[str] = frozenset({"off", "missed", "passed", "analysis", "all"})

VALID_LINE_KINDS: frozenset[str] = frozenset(
    {"label", "instruction", "directive", "data", "comment"}
)
VALID_SEVERITIES: frozenset[str] = frozenset({"error", "warning", "note"})
VALID_ERROR_KINDS: frozenset[str] = frozenset(
    {"compile_error", "compiler_not_found", "timeout", "internal_error", "cancelled"}
)
VALID_INPUT_MODES: frozenset[str] = frozenset({"stdin", "file"})
VALID_OUTPUT_MODES: frozenset[str] = frozenset({"stdout", "file"})
VALID_SYNTAX_FLAVORS: frozenset[str] = frozenset({"intel", "att", "auto"})

#: Upper bounds applied (by clamping) in ``CompileRequest.__post_init__``.
MAX_TIMEOUT_MS = 120_000
MAX_OUTPUT_BYTES_LIMIT = 64 * 1024 * 1024
MAX_LINES_LIMIT = 1_000_000


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a JSON object")
    return value


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _require_opt_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _require_str(value, name)


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_opt_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, name)


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_str_tuple(value: Any, name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of strings")
    out: list[str] = []
    for idx, item in enumerate(value):
        out.append(_require_str(item, f"{name}[{idx}]"))
    return tuple(out)


@dataclass(frozen=True)
class CompileRequest:
    """Compiler-agnostic compilation request passed from CLI, RPC, or tests."""

    source_text: str
    source_path: str | None = None
    filetype: str | None = None
    compiler_id: str = "auto"
    extra_args: tuple[str, ...] = ()
    syntax: SyntaxFlavor = "intel"
    demangle: bool = True
    filter_directives: bool = True
    filter_comments: bool = True
    filter_unused_labels: bool = True
    request_id: int | str | None = None
    buffer_tick: int | None = None
    cwd: str | None = None
    timeout_ms: int = 10_000
    max_output_bytes: int = 4 * 1024 * 1024
    max_lines: int = 50_000
    #: Opt-in optimization remarks (Schema v1.x): ``off`` (default) never adds
    #: remark flags; other modes collect remarks and keep only that kind.
    remarks: RemarksMode = "off"

    def __post_init__(self) -> None:
        if self.syntax not in VALID_SYNTAX_FLAVORS:
            raise ValueError(f"Invalid syntax flavor: {self.syntax!r}")
        if self.remarks not in VALID_REMARKS_MODES:
            raise ValueError(f"Invalid remarks mode: {self.remarks!r}")
        if self.timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        if self.max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be positive")
        if self.max_lines <= 0:
            raise ValueError("max_lines must be positive")
        # Clamp (not reject) oversized limits so Schema v1 callers stay compatible
        # while untrusted clients (RPC/MCP) cannot request unbounded work.
        if self.timeout_ms > MAX_TIMEOUT_MS:
            object.__setattr__(self, "timeout_ms", MAX_TIMEOUT_MS)
        if self.max_output_bytes > MAX_OUTPUT_BYTES_LIMIT:
            object.__setattr__(self, "max_output_bytes", MAX_OUTPUT_BYTES_LIMIT)
        if self.max_lines > MAX_LINES_LIMIT:
            object.__setattr__(self, "max_lines", MAX_LINES_LIMIT)
        if self.buffer_tick is not None and self.buffer_tick < 0:
            raise ValueError("buffer_tick must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_text": self.source_text,
            "source_path": self.source_path,
            "filetype": self.filetype,
            "compiler_id": self.compiler_id,
            "extra_args": list(self.extra_args),
            "syntax": self.syntax,
            "demangle": self.demangle,
            "filter_directives": self.filter_directives,
            "filter_comments": self.filter_comments,
            "filter_unused_labels": self.filter_unused_labels,
            "request_id": self.request_id,
            "buffer_tick": self.buffer_tick,
            "cwd": self.cwd,
            "timeout_ms": self.timeout_ms,
            "max_output_bytes": self.max_output_bytes,
            "max_lines": self.max_lines,
            "remarks": self.remarks,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CompileRequest:
        raw = _require_mapping(data, "CompileRequest")
        syntax_raw = _require_str(raw.get("syntax", "intel"), "syntax")
        if syntax_raw not in VALID_SYNTAX_FLAVORS:
            raise ValueError(f"Invalid syntax flavor: {syntax_raw!r}")
        remarks_raw = _require_str(raw.get("remarks", "off"), "remarks")
        if remarks_raw not in VALID_REMARKS_MODES:
            raise ValueError(f"Invalid remarks mode: {remarks_raw!r}")
        req_id = raw.get("request_id")
        if req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (int, str))):
            raise ValueError("request_id must be an int, string, or null")
        return cls(
            source_text=_require_str(raw.get("source_text"), "source_text"),
            source_path=_require_opt_str(raw.get("source_path"), "source_path"),
            filetype=_require_opt_str(raw.get("filetype"), "filetype"),
            compiler_id=_require_str(raw.get("compiler_id", "auto"), "compiler_id"),
            extra_args=_require_str_tuple(raw.get("extra_args", []), "extra_args"),
            syntax=cast(SyntaxFlavor, syntax_raw),
            demangle=_require_bool(raw.get("demangle", True), "demangle"),
            filter_directives=_require_bool(
                raw.get("filter_directives", True), "filter_directives"
            ),
            filter_comments=_require_bool(raw.get("filter_comments", True), "filter_comments"),
            filter_unused_labels=_require_bool(
                raw.get("filter_unused_labels", True), "filter_unused_labels"
            ),
            request_id=req_id,
            buffer_tick=_require_opt_int(raw.get("buffer_tick"), "buffer_tick"),
            cwd=_require_opt_str(raw.get("cwd"), "cwd"),
            timeout_ms=_require_int(raw.get("timeout_ms", 10_000), "timeout_ms"),
            max_output_bytes=_require_int(
                raw.get("max_output_bytes", 4 * 1024 * 1024), "max_output_bytes"
            ),
            max_lines=_require_int(raw.get("max_lines", 50_000), "max_lines"),
            remarks=cast(RemarksMode, remarks_raw),
        )


@dataclass(frozen=True)
class CommandSpec:
    """Declarative process invocation produced by a CompilerAdapter (never shell=True)."""

    argv: tuple[str, ...]
    input_mode: InputMode = "stdin"
    output_mode: OutputMode = "stdout"
    cwd: str | None = None
    env: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    stdin_filename: str = "<stdin>"
    temp_suffix: str = ".cpp"
    input_placeholder: str = "{input}"
    output_placeholder: str = "{output}"
    #: Optional argv placeholder (e.g. ``"{remarks}"``; empty = disabled) replaced
    #: with a runner-owned temp file path for compiler optimization records
    #: (``-foptimization-record-file={remarks}``). The file only ever lives inside
    #: the runner's private temp directory and is read back capped.
    remarks_placeholder: str = ""
    #: Optional 0-based argv indices eligible for placeholder substitution.
    #: When ``None``, every argv token is eligible (backward compatibility).
    template_indices: tuple[int, ...] | None = None
    target: str = ""

    def __post_init__(self) -> None:
        if not self.argv:
            raise ValueError("CommandSpec.argv must not be empty")
        if self.input_mode not in VALID_INPUT_MODES:
            raise ValueError(f"Invalid input_mode: {self.input_mode!r}")
        if self.output_mode not in VALID_OUTPUT_MODES:
            raise ValueError(f"Invalid output_mode: {self.output_mode!r}")
        if self.template_indices is not None:
            for idx in self.template_indices:
                if isinstance(idx, bool) or idx < 0 or idx >= len(self.argv):
                    raise ValueError(f"template_indices entry out of range: {idx}")
        if not isinstance(self.env, MappingProxyType):
            object.__setattr__(self, "env", MappingProxyType(dict(self.env)))


@dataclass(frozen=True)
class CompilerInfo:
    """Metadata describing the compiler invocation that generated a result."""

    id: str
    executable: str
    version: str = ""
    target: str = ""
    args: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "executable": self.executable,
            "version": self.version,
            "target": self.target,
            "args": list(self.args),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CompilerInfo:
        raw = _require_mapping(data, "compiler")
        return cls(
            id=_require_str(raw.get("id"), "compiler.id"),
            executable=_require_str(raw.get("executable"), "compiler.executable"),
            version=_require_str(raw.get("version", ""), "compiler.version"),
            target=_require_str(raw.get("target", ""), "compiler.target"),
            args=_require_str_tuple(raw.get("args", []), "compiler.args"),
        )


@dataclass(frozen=True)
class AsmLine:
    """Single normalized output line in the abstract View buffer."""

    asm_line: int
    text: str
    kind: LineKind
    source_file_id: int | None = None
    source_line: int | None = None
    source_col: int | None = None

    def __post_init__(self) -> None:
        if self.asm_line < 1:
            raise ValueError("asm_line must be 1-based (>= 1)")
        if self.kind not in VALID_LINE_KINDS:
            raise ValueError(f"Invalid line kind: {self.kind!r}")
        if self.source_file_id is not None and self.source_file_id < 0:
            raise ValueError("source_file_id must be >= 0 or None")
        if self.source_line is not None and self.source_line < 1:
            raise ValueError("source_line must be >= 1 or None (never 0)")
        if self.source_col is not None and self.source_col < 0:
            raise ValueError("source_col must be >= 0 or None")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "asm_line": self.asm_line,
            "text": self.text,
            "kind": self.kind,
            "source_file_id": self.source_file_id,
            "source_line": self.source_line,
        }
        if self.source_col is not None:
            payload["source_col"] = self.source_col
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AsmLine:
        raw = _require_mapping(data, "line")
        kind_raw = _require_str(raw.get("kind"), "line.kind")
        if kind_raw not in VALID_LINE_KINDS:
            raise ValueError(f"Invalid line kind: {kind_raw!r}")
        return cls(
            asm_line=_require_int(raw.get("asm_line"), "line.asm_line"),
            text=_require_str(raw.get("text"), "line.text"),
            kind=cast(LineKind, kind_raw),
            source_file_id=_require_opt_int(raw.get("source_file_id"), "line.source_file_id"),
            source_line=_require_opt_int(raw.get("source_line"), "line.source_line"),
            source_col=_require_opt_int(raw.get("source_col"), "line.source_col"),
        )


@dataclass(frozen=True)
class SourceLocation:
    """Reference from an output line back to a deduplicated file ID and 1-based line."""

    file_id: int
    line: int

    def __post_init__(self) -> None:
        if self.file_id < 0:
            raise ValueError("file_id must be >= 0")
        if self.line < 1:
            raise ValueError("line must be >= 1")

    def to_dict(self) -> dict[str, int]:
        return {"file_id": self.file_id, "line": self.line}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SourceLocation:
        raw = _require_mapping(data, "SourceLocation")
        return cls(
            file_id=_require_int(raw.get("file_id"), "file_id"),
            line=_require_int(raw.get("line"), "line"),
        )


@dataclass(frozen=True)
class LineMappings:
    """Bidirectional line mappings between the primary source buffer and output lines."""

    source_to_asm: Mapping[int, tuple[int, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    asm_to_source: Mapping[int, SourceLocation] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        if not isinstance(self.source_to_asm, MappingProxyType):
            object.__setattr__(self, "source_to_asm", MappingProxyType(dict(self.source_to_asm)))
        if not isinstance(self.asm_to_source, MappingProxyType):
            object.__setattr__(self, "asm_to_source", MappingProxyType(dict(self.asm_to_source)))

    @classmethod
    def from_lines(
        cls,
        lines: Sequence[AsmLine],
        primary_file_id: int = 0,
    ) -> LineMappings:
        """Build consistent bidirectional mappings from normalized output lines."""
        src_to_asm_lists: dict[int, list[int]] = {}
        asm_to_src: dict[int, SourceLocation] = {}
        for line in lines:
            if line.source_file_id is None or line.source_line is None:
                continue
            asm_to_src[line.asm_line] = SourceLocation(
                file_id=line.source_file_id,
                line=line.source_line,
            )
            if line.source_file_id == primary_file_id:
                src_to_asm_lists.setdefault(line.source_line, []).append(line.asm_line)
        return cls(
            source_to_asm={src: tuple(asm_list) for src, asm_list in src_to_asm_lists.items()},
            asm_to_source=asm_to_src,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_to_asm": {str(k): list(v) for k, v in self.source_to_asm.items()},
            "asm_to_source": {str(k): v.to_dict() for k, v in self.asm_to_source.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LineMappings:
        raw = _require_mapping(data, "mappings")
        s2a_raw = _require_mapping(raw.get("source_to_asm", {}), "mappings.source_to_asm")
        a2s_raw = _require_mapping(raw.get("asm_to_source", {}), "mappings.asm_to_source")

        source_to_asm: dict[int, tuple[int, ...]] = {}
        for k, v in s2a_raw.items():
            line_num = int(k)
            if line_num < 1:
                raise ValueError("source_to_asm keys must be >= 1")
            if not isinstance(v, list):
                raise ValueError("source_to_asm values must be lists of ints")
            asm_lines = tuple(_require_int(item, f"source_to_asm[{k}]") for item in v)
            if any(a < 1 for a in asm_lines):
                raise ValueError("source_to_asm values must be 1-based line numbers")
            source_to_asm[line_num] = asm_lines

        asm_to_source: dict[int, SourceLocation] = {}
        for k, v in a2s_raw.items():
            asm_num = int(k)
            if asm_num < 1:
                raise ValueError("asm_to_source keys must be >= 1")
            asm_to_source[asm_num] = SourceLocation.from_dict(v)

        return cls(source_to_asm=source_to_asm, asm_to_source=asm_to_source)


@dataclass(frozen=True)
class Diagnostic:
    """Structured compiler error, warning, or note."""

    file: str
    line: int | None
    col: int | None
    severity: Severity
    message: str

    def __post_init__(self) -> None:
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(f"Invalid diagnostic severity: {self.severity!r}")
        if self.line is not None and self.line < 1:
            raise ValueError("diagnostic line must be >= 1 or None")
        if self.col is not None and self.col < 1:
            raise ValueError("diagnostic col must be >= 1 or None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "severity": self.severity,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Diagnostic:
        raw = _require_mapping(data, "diagnostic")
        sev_raw = _require_str(raw.get("severity"), "diagnostic.severity")
        if sev_raw not in VALID_SEVERITIES:
            raise ValueError(f"Invalid diagnostic severity: {sev_raw!r}")
        return cls(
            file=_require_str(raw.get("file", ""), "diagnostic.file"),
            line=_require_opt_int(raw.get("line"), "diagnostic.line"),
            col=_require_opt_int(raw.get("col"), "diagnostic.col"),
            severity=cast(Severity, sev_raw),
            message=_require_str(raw.get("message"), "diagnostic.message"),
        )


@dataclass(frozen=True)
class OptRemark:
    """Normalized compiler optimization remark (Schema v1.x additive field).

    ``kind`` is ``"passed"`` (optimization applied), ``"missed"`` (optimization
    attempted but not applied) or ``"analysis"`` (supporting information).
    ``file_id`` indexes :attr:`CompilationResult.files` (``0`` is the primary
    buffer); ``file_id``, ``line`` and ``column`` are ``None`` when the compiler
    reported no usable location (never magic ``0``).
    """

    kind: RemarkKind
    pass_name: str
    message: str
    file_id: int | None = None
    line: int | None = None
    column: int | None = None
    function: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in VALID_REMARK_KINDS:
            raise ValueError(f"Invalid remark kind: {self.kind!r}")
        if self.file_id is not None and self.file_id < 0:
            raise ValueError("remark file_id must be >= 0 or None")
        if self.line is not None and self.line < 1:
            raise ValueError("remark line must be >= 1 or None (never 0)")
        if self.column is not None and self.column < 1:
            raise ValueError("remark column must be >= 1 or None (never 0)")
        if self.line is not None and self.file_id is None:
            raise ValueError("remark with a line must reference a file_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "pass_name": self.pass_name,
            "message": self.message,
            "file_id": self.file_id,
            "line": self.line,
            "column": self.column,
            "function": self.function,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OptRemark:
        raw = _require_mapping(data, "remark")
        kind_raw = _require_str(raw.get("kind"), "remark.kind")
        if kind_raw not in VALID_REMARK_KINDS:
            raise ValueError(f"Invalid remark kind: {kind_raw!r}")
        return cls(
            kind=cast(RemarkKind, kind_raw),
            pass_name=_require_str(raw.get("pass_name", ""), "remark.pass_name"),
            message=_require_str(raw.get("message"), "remark.message"),
            file_id=_require_opt_int(raw.get("file_id"), "remark.file_id"),
            line=_require_opt_int(raw.get("line"), "remark.line"),
            column=_require_opt_int(raw.get("column"), "remark.column"),
            function=_require_opt_str(raw.get("function"), "remark.function"),
        )


@dataclass(frozen=True)
class CompileStats:
    """Lightweight compilation performance and size telemetry."""

    compile_ms: int = 0
    instruction_count: int = 0
    raw_bytes: int = 0

    def __post_init__(self) -> None:
        if self.compile_ms < 0:
            raise ValueError("compile_ms must be >= 0")
        if self.instruction_count < 0:
            raise ValueError("instruction_count must be >= 0")
        if self.raw_bytes < 0:
            raise ValueError("raw_bytes must be >= 0")

    def to_dict(self) -> dict[str, int]:
        return {
            "compile_ms": self.compile_ms,
            "instruction_count": self.instruction_count,
            "raw_bytes": self.raw_bytes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CompileStats:
        raw = _require_mapping(data, "stats")
        return cls(
            compile_ms=_require_int(raw.get("compile_ms", 0), "stats.compile_ms"),
            instruction_count=_require_int(
                raw.get("instruction_count", 0), "stats.instruction_count"
            ),
            raw_bytes=_require_int(raw.get("raw_bytes", 0), "stats.raw_bytes"),
        )


@dataclass(frozen=True)
class CompilationResult:
    """Normalized Schema v1 output contract consumed by all editor views & tools."""

    compiler: CompilerInfo
    ok: bool = True
    error_kind: ErrorKind | None = None
    exit_code: int = 0
    truncated: bool = False
    schema_version: int = SCHEMA_VERSION
    request_id: int | str | None = None
    buffer_tick: int | None = None
    files: tuple[str, ...] = ()
    lines: tuple[AsmLine, ...] = ()
    mappings: LineMappings = field(default_factory=LineMappings)
    diagnostics: tuple[Diagnostic, ...] = ()
    raw_stderr: str = ""
    stats: CompileStats = field(default_factory=CompileStats)
    remarks: tuple[OptRemark, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported schema_version: {self.schema_version} (expected {SCHEMA_VERSION})"
            )
        if self.ok and self.error_kind is not None:
            raise ValueError("error_kind must be None when ok is True")
        if not self.ok:
            if self.error_kind is None:
                raise ValueError("error_kind is required when ok is False")
            if self.error_kind not in VALID_ERROR_KINDS:
                raise ValueError(f"Invalid error_kind: {self.error_kind!r}")
        if self.buffer_tick is not None and self.buffer_tick < 0:
            raise ValueError("buffer_tick must be >= 0 or None")

        file_count = len(self.files)
        for idx, line in enumerate(self.lines, start=1):
            if line.asm_line != idx:
                raise ValueError(f"lines[{idx - 1}].asm_line must equal {idx}, got {line.asm_line}")
            if line.source_file_id is not None and line.source_file_id >= file_count:
                raise ValueError(
                    f"line {idx} references out-of-range source_file_id {line.source_file_id} "
                    f"(files length is {file_count})"
                )
        for ridx, remark in enumerate(self.remarks):
            if remark.file_id is not None and remark.file_id >= file_count:
                raise ValueError(
                    f"remarks[{ridx}] references out-of-range file_id {remark.file_id} "
                    f"(files length is {file_count})"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "buffer_tick": self.buffer_tick,
            "ok": self.ok,
            "error_kind": self.error_kind,
            "exit_code": self.exit_code,
            "truncated": self.truncated,
            "compiler": self.compiler.to_dict(),
            "files": list(self.files),
            "lines": [line.to_dict() for line in self.lines],
            "mappings": self.mappings.to_dict(),
            "diagnostics": [diag.to_dict() for diag in self.diagnostics],
            "remarks": [remark.to_dict() for remark in self.remarks],
            "raw_stderr": self.raw_stderr,
            "stats": self.stats.to_dict(),
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CompilationResult:
        raw = _require_mapping(data, "CompilationResult")
        req_id = raw.get("request_id")
        if req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (int, str))):
            raise ValueError("request_id must be an int, string, or null")

        error_kind_raw = _require_opt_str(raw.get("error_kind"), "error_kind")
        if error_kind_raw is not None and error_kind_raw not in VALID_ERROR_KINDS:
            raise ValueError(f"Invalid error_kind: {error_kind_raw!r}")

        raw_lines = raw.get("lines", [])
        if not isinstance(raw_lines, list):
            raise ValueError("lines must be a list")
        lines = tuple(AsmLine.from_dict(item) for item in raw_lines)

        raw_diags = raw.get("diagnostics", [])
        if not isinstance(raw_diags, list):
            raise ValueError("diagnostics must be a list")
        diagnostics = tuple(Diagnostic.from_dict(item) for item in raw_diags)

        # ``remarks`` is an additive Schema v1.x field: absent in older payloads.
        raw_remarks = raw.get("remarks", [])
        if not isinstance(raw_remarks, list):
            raise ValueError("remarks must be a list")
        remarks = tuple(OptRemark.from_dict(item) for item in raw_remarks)

        return cls(
            schema_version=_require_int(
                raw.get("schema_version", SCHEMA_VERSION), "schema_version"
            ),
            request_id=req_id,
            buffer_tick=_require_opt_int(raw.get("buffer_tick"), "buffer_tick"),
            ok=_require_bool(raw.get("ok"), "ok"),
            error_kind=cast(ErrorKind | None, error_kind_raw),
            exit_code=_require_int(raw.get("exit_code", 0), "exit_code"),
            truncated=_require_bool(raw.get("truncated", False), "truncated"),
            compiler=CompilerInfo.from_dict(raw.get("compiler", {})),
            files=_require_str_tuple(raw.get("files", []), "files"),
            lines=lines,
            mappings=LineMappings.from_dict(raw.get("mappings", {})),
            diagnostics=diagnostics,
            raw_stderr=_require_str(raw.get("raw_stderr", ""), "raw_stderr"),
            stats=CompileStats.from_dict(raw.get("stats", {})),
            remarks=remarks,
        )

    @classmethod
    def from_json(cls, payload: str) -> CompilationResult:
        parsed = json.loads(payload)
        if not isinstance(parsed, Mapping):
            raise ValueError("CompilationResult JSON root must be an object")
        return cls.from_dict(parsed)

    @classmethod
    def failure(
        cls,
        *,
        compiler: CompilerInfo,
        error_kind: ErrorKind,
        exit_code: int = 1,
        raw_stderr: str = "",
        diagnostics: Sequence[Diagnostic] = (),
        request_id: int | str | None = None,
        buffer_tick: int | None = None,
        compile_ms: int = 0,
    ) -> CompilationResult:
        """Convenience constructor for structured non-ok compilation responses."""
        return cls(
            compiler=compiler,
            ok=False,
            error_kind=error_kind,
            exit_code=exit_code,
            request_id=request_id,
            buffer_tick=buffer_tick,
            diagnostics=tuple(diagnostics),
            raw_stderr=raw_stderr,
            stats=CompileStats(compile_ms=compile_ms),
        )
