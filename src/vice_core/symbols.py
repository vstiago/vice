"""Pure function-span and local-label extractor for assembly/IR/bytecode panes.

Extracts normalized function boundaries (1-based ``asm_start`` / ``asm_end``,
primary-file ``source_line`` with ``source_line_kind``, instruction count,
encoded byte count, and per-function scoped ``labels``) plus non-colliding
top-level ``labels`` (annotated with ``func_index``) across all built-in
adapters without spawning subprocesses.

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from vice_core.cfg import FUNC_LABEL_RE, LABEL_REF_RE, LOCAL_LABEL_RE, PRED_GUARD_RE
from vice_core.registry import _BUILTIN_ALIASES
from vice_core.schema import AsmLine, CompilationResult, LineKind
from vice_core.source_cost import infer_encoded_bytes

SourceLineKind = Literal["header", "first_insn"]

MAX_SYMBOL_LINES = 200_000
MAX_FUNCTIONS = 4_096
MAX_LABELS = 8_192
MAX_LABEL_REFS = 1_024
MAX_LINE_SCAN_CHARS = 4_096

# Quoted COFF/MSVC function label (e.g. `"?square@vice_demo@@YAHH@Z":`).
_QUOTED_LABEL_RE = re.compile(r'^"(?P<name>[^"]+)"\s*:\s*(?:[#/;].*)?$')
# Swift mangled symbol label at column 0 (e.g. `$s4math3addyS2i_SitF:`).
_SWIFT_FUNC_LABEL_RE = re.compile(r"^(?P<name>\$s[A-Za-z0-9_$.]+):\s*(?:[#/;].*)?$")
# Mach-O internal non-function labels starting with `L`.
_MACHO_INTERNAL_LABEL_RE = re.compile(
    r"^\s*(?P<label>L(?:func_(?:begin|end)|_\.|JTI|CPI)[A-Za-z0-9_$.-]*):\s*(?:[#/;].*)?$"
)

# MASM `.cod` function boundaries, `@`-qualified local labels, & raw encoded bytes.
_MASM_PROC_RE = re.compile(r'^\s*"?(?P<name>[^ \t";#]+)"?\s+PROC\b')
_MASM_ENDP_RE = re.compile(r'^\s*"?(?P<name>[^ \t";#]+)"?\s+ENDP\b')
_MSVC_LOCAL_LABEL_RE = re.compile(
    r"^\s*(?P<label>\$LN[A-Za-z0-9_$.-]+@[A-Za-z0-9_.$@]+):\s*(?:;.*)?$"
)
# Linear-time lookbehind + single character class (filter `"@"` in Python).
_MSVC_LABEL_REF_RE = re.compile(r"(?<![A-Za-z0-9_$.-])\$LN[A-Za-z0-9_$.@]+")
_MASM_RAW_BYTES_RE = re.compile(
    r"^\s*[0-9a-fA-F]{5}\t(?P<hex>[0-9a-fA-F]{2}(?: [0-9a-fA-F]{2})*)\t"
)

# objdump / wasm-objdump raw function header (`0000000000000000 <name>:`).
_OBJDUMP_FUNC_RE = re.compile(r"^[0-9a-fA-F]+\s+<(?P<name>[^>]+)>:\s*$")
_SECTION_PSEUDO_LABELS: frozenset[str] = frozenset(
    {"CODE", "DATA", "TEXT", ".text", ".plt", ".bss"}
)

# CUDA PTX / SASS headers.
_PTX_FUNC_RE = re.compile(
    r"^\s*(?:\.(?:visible|extern|weak)\s+)*\.(?:entry|func)\b"
    r"(?:\s*\([^)]*\))?\s+(?P<name>[A-Za-z0-9_.$]+)"
)
_SASS_FUNC_RE = re.compile(r"^\s*Function\s*:\s*(?P<name>\S+)")

# SPIR-V function & basic-block labels + branch refs.
_SPIRV_FUNC_RE = re.compile(r"^\s*(?P<name>%[A-Za-z0-9_.]+)\s*=\s*OpFunction\b")
_SPIRV_LABEL_DEF_RE = re.compile(r"^\s*(?P<label>%[A-Za-z0-9_.]+)\s*=\s*OpLabel\b")
_SPIRV_NORM_LABEL_RE = re.compile(r"^\s*(?P<label>%[A-Za-z0-9_.]+):\s*$")
_SPIRV_END_RE = re.compile(r"^\s*OpFunctionEnd\b")
_SPIRV_BRANCH_RE = re.compile(r"\bOp(?:Branch|BranchConditional|Switch)\b(?P<ops>.*)$")
_SPIRV_ID_RE = re.compile(r"%[A-Za-z0-9_.]+")

# LLVM IR function headers, basic-block labels, and label operands.
_LLVM_FUNC_RE = re.compile(r'^\s*define\b[^@]*@(?P<name>"[^"]+"|[A-Za-z0-9_.$\\-]+)\s*\(')
_LLVM_BB_LABEL_RE = re.compile(r"^\s*(?P<label>[A-Za-z0-9_.$-]+):\s*(?:;.*)?$")
_LLVM_LABEL_REF_RE = re.compile(r'\blabel\s+%(?P<label>"[^"]+"|[A-Za-z0-9_.$-]+)')

# MLIR function headers & block labels (`^bb1:`).
_MLIR_FUNC_RE = re.compile(
    r"^\s*(?:func\.func|gpu\.func|llvm\.func|spirv\.func|tt\.func|func)\s+"
    r"(?:(?:private|public|nested)\s+)?@(?P<name>\"[^\"]+\"|[A-Za-z0-9_.$\\-]+)\s*\("
)
_MLIR_BB_DEF_RE = re.compile(r"^\s*\^(?P<label>[A-Za-z0-9_.$]+)(?:\([^)]*\))?:\s*(?://.*)?$")
_MLIR_BB_REF_RE = re.compile(r"\^(?P<label>[A-Za-z0-9_.$]+)")

# Python bytecode headers (supports `<module>`, `<lambda>`, comprehensions, `<locals>`), offsets, refs.
_PY_IDENT_SEG = r"(?:[A-Za-z_][A-Za-z0-9_]*|<[A-Za-z_][A-Za-z0-9_]*>)"
_PY_DIS_HDR_RE = re.compile(r"^Disassembly of <code object (?P<name>\S+)")
_PY_LABEL_HDR_RE = re.compile(
    rf"^(?P<name>{_PY_IDENT_SEG}(?:\.{_PY_IDENT_SEG})*):(?:\s*;\s*@line\s+(?P<line>\d+))?\s*$"
)
_PY_OFF_RE = re.compile(
    r"^\s*(?:(?:\d+(?::\d+)?|-)\s*\|\s*)?(?P<mark>>>)?\s*(?P<off>\d+)\s+[A-Z][A-Z0-9_]*"
)
_PY_TO_REF_RE = re.compile(r"\(to\s+(?P<off>\d+)\)")

# JVM javap method headers, bytecode offsets, and branch refs (non-overlapping for linear time).
_JAVAP_RAW_METHOD_RE = re.compile(
    r"^\s*(?P<name>static\s*\{\}|(?:[\w.$<>\[\]]+\s+)+[A-Za-z_$<][A-Za-z0-9_$<>]*\([^()]*\)"
    r"(?:\s+throws\s+[\w.$]+(?:,\s*[\w.$]+)*)?);\s*$"
)
_JAVAP_NORM_METHOD_RE = re.compile(
    r"^(?P<name>static\s*\{\}|[^()]+\([^()]*\)(?:\s+throws\s+[\w.$]+(?:,\s*[\w.$]+)*)?):\s*$"
)
_JAVAP_OFF_RE = re.compile(r"^\s*(?P<off>\d+):\s+(?P<rest>[a-z][a-z0-9_]*.*)$")
_JAVAP_BRANCH_REF_RE = re.compile(
    r"^\s*\d+:\s+(?:goto(?:_w)?|if[a-z_]*|jsr(?:_w)?)\s+(?P<off>\d+)\b"
)

# WASM WAT `(func $name ...)`.
_WAT_FUNC_RE = re.compile(r'^\s*\(func\s+(?P<name>\$[A-Za-z0-9_.$!-]+|\(export\s+"[^"]+"\))')

# Plan 9 Go (`main.add STEXT ...`) and pseudo-op matcher.
_GO_STEXT_RE = re.compile(r"^(?P<name>\S+)\s+STEXT\b")
_GO_TEXT_PSEUDO_RE = re.compile(r"(?:^|\)\s+|\t)TEXT(?:\s|$)")

# Haskell Core (`add = ...`, skipping `add :: ...` signatures).
_GHC_CORE_SIG_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*\s+::\s+")
_GHC_CORE_BIND_RE = re.compile(r"^(?P<name>[A-Za-z_][A-Za-z0-9_']*)\s*=")

# LuaJIT & Node/V8 headers.
_LUAJIT_HDR_RE = re.compile(r"^(?:;\s*)?--\s*BYTECODE\s*--\s*(?P<name>\S+)")
_LUAJIT_START_LINE_RE = re.compile(r":(?P<start>\d+)-\d+$")
_V8_RAW_HDR_RE = re.compile(r"^\[generated bytecode for function:\s*(?P<name>[^(]+?)(?:\s*\(|\]$)")
_V8_END_RE = re.compile(r"^(?:Constant pool|Handler Table|Source Position Table|===VICE_V8_END===)")

# SASS raw instruction prefix (`/*0000*/   S2R R0, ...`).
_SASS_INSN_RE = re.compile(r"^\s*/\*[0-9a-fA-F]+\*/\s+\S")

# Raw file-table & source-line directive hints (used only when AsmLine metadata is absent).
_GAS_FILE_RE = re.compile(
    r'^\s*\.(?:file|cv_file)\s+(?P<fid>\d+)\s+"(?P<p1>[^"]*)"(?:\s+"(?P<p2>[^"]*)")?'
)
_SPIRV_STRING_RE = re.compile(r'^\s*(?P<fid>%[A-Za-z0-9_.]+)\s*=\s*OpString\s+"(?P<path>[^"]*)"')
_MASM_FILE_RE = re.compile(r"^\s*;\s*File\s+(?P<path>.+?)\s*$")
_GAS_LOC_RE = re.compile(r"^\s*\.(?:loc|cv_loc\s+\d+)\s+(?P<fid>\d+)\s+(?P<line>\d+)\b")
_MASM_LINE_RE = re.compile(r"^\s*;\s*Line\s+(?P<line>\d+)\b")
_SASS_LINE_RE = re.compile(r'^\s*//##\s*File\s+"(?P<path>[^"]*)",\s*line\s+(?P<line>\d+)\b')
_SPIRV_LINE_RE = re.compile(r"^\s*OpLine\s+(?P<fid>%\S+)\s+(?P<line>\d+)\b")
_SPIRV_NOLINE_RE = re.compile(r"^\s*OpNoLine\b")
_GO_LINE_RE = re.compile(r"^\s*0x[0-9a-fA-F]+\s+\d+\s+\((?P<path>[^:)]+):(?P<line>\d+)\)")
_RAW_SECTION_RE = re.compile(
    r'^\s*(?:\.section\s+"?(?P<sec>[^\s",]+)"?(?:,\s*"?(?P<subsec>[^\s",]+))?'
    r"|(?P<dir>\.(?:data|rodata|bss|rdata|tdata|tbss|cstring)(?:\.[^\s,;]+)?)\s*(?:[#/;@].*)?$)"
)
_NON_CODE_SECTION_PREFIXES: tuple[str, ...] = (
    ".debug",
    ".eh_frame",
    ".zdebug",
    ".data",
    ".rodata",
    ".bss",
    ".rdata",
    ".tdata",
    ".tbss",
    "__DWARF",
    "__DATA",
    "__cstring",
)
_RAW_DATA_LINE_RE = re.compile(
    r"^\s*(?:include\b|INCLUDELIB\b|PUBLIC\b|END\b|module\s*\{|Disassembly of section|"
    r"Compiled from\b|LineNumberTable:|LocalVariableTable:|Code:|"
    r"Fatbin\b|code for\b|={3,}|-{3,}|\.\.\.|source_filename\b|target\s+|"
    r"attributes\s+#|!\d+\s*=|!llvm\.|#loc\b|;)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LabelSymbol:
    """Label definition and intra-function reference line numbers (1-based)."""

    def_line: int
    ref_lines: tuple[int, ...] = ()
    func_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "def_line": self.def_line,
            "ref_lines": list(self.ref_lines),
        }
        if self.func_index is not None:
            payload["func_index"] = self.func_index
        return payload


@dataclass(frozen=True)
class FunctionSymbol:
    """Single function/method/kernel span inside a pane buffer.

    When no header source line is available, ``source_line_kind`` is set to
    ``"first_insn"`` (retained for Schema v1 compatibility) and ``source_line``
    carries the minimum primary-file body source line (``min_body_source_line``)
    observed across instructions in the function.
    """

    name: str
    asm_start: int
    asm_end: int
    source_line: int | None = None
    source_line_kind: SourceLineKind | None = None
    insn_count: int = 0
    byte_count: int = 0
    labels: Mapping[str, LabelSymbol] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not isinstance(self.labels, MappingProxyType):
            object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "asm_start": self.asm_start,
            "asm_end": self.asm_end,
            "source_line": self.source_line,
            "source_line_kind": self.source_line_kind,
            "insn_count": self.insn_count,
            "byte_count": self.byte_count,
            "labels": {name: info.to_dict() for name, info in self.labels.items()},
        }


@dataclass(frozen=True)
class PaneSymbols:
    """Extracted function spans (with scoped labels) and non-colliding top-level labels.

    Each entry in ``functions`` carries its complete intra-function ``labels``
    map. Top-level ``labels`` includes only labels whose names are unique across
    all functions in the pane, annotated with ``func_index``. ``truncated`` is
    ``True`` whenever ``MAX_SYMBOL_LINES``, ``MAX_FUNCTIONS``, ``MAX_LABELS``,
    ``MAX_LABEL_REFS``, or the ``colliding_labels`` cap (``MAX_LABELS * 2``) is
    exceeded.
    """

    ok: bool = True
    functions: tuple[FunctionSymbol, ...] = ()
    labels: Mapping[str, LabelSymbol] = field(default_factory=lambda: MappingProxyType({}))
    truncated: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.labels, MappingProxyType):
            object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "functions": [fn.to_dict() for fn in self.functions],
            "labels": {name: info.to_dict() for name, info in self.labels.items()},
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class _Row:
    line_no: int
    text: str
    kind: LineKind | None
    source_file_id: int | None
    source_line: int | None


@dataclass
class _RawFileTracker:
    """Tracks primary file IDs/paths in raw (unparsed) assembly/IR listings."""

    primary_file_path: str | None = None
    primary_file_ids: set[str] = field(default_factory=set)
    untracked_loc_fids: set[str] = field(default_factory=set)
    masm_primary_path: str | None = None
    masm_in_primary: bool = True
    sass_primary_path: str | None = None
    go_primary_path: str | None = None
    current_hint: int | None = None

    @staticmethod
    def _norm_path(p1: str, p2: str | None = None, *, casefold: bool = False) -> str:
        if not p2 or p1 in ("", "."):
            joined = p2 if p2 else p1
        else:
            head = p1.replace("\\", "/").rstrip("/")
            joined = f"{head}/{p2}"
        norm = re.sub(r"/+", "/", joined.replace("\\", "/")).removeprefix("./")
        return norm.lower() if casefold else norm

    def register_file_directive(self, fid: str, p1: str, p2: str | None = None) -> None:
        norm = self._norm_path(p1, p2)
        if self.primary_file_path is None:
            self.primary_file_path = norm
            self.primary_file_ids.add(fid)
        elif norm == self.primary_file_path:
            self.primary_file_ids.add(fid)

    def handle_line(self, text: str) -> bool:
        """Update file/line hint state. Returns True if ``text`` is a pure location directive."""
        m_gf = _GAS_FILE_RE.match(text)
        if m_gf is not None:
            self.register_file_directive(m_gf.group("fid"), m_gf.group("p1"), m_gf.group("p2"))
            return False

        m_spv_str = _SPIRV_STRING_RE.match(text)
        if m_spv_str is not None:
            self.register_file_directive(m_spv_str.group("fid"), m_spv_str.group("path"))
            return False

        m_mf = _MASM_FILE_RE.match(text)
        if m_mf is not None:
            norm = self._norm_path(m_mf.group("path"), casefold=True)
            if self.masm_primary_path is None:
                self.masm_primary_path = norm
                self.masm_in_primary = True
            else:
                self.masm_in_primary = norm == self.masm_primary_path
                if not self.masm_in_primary:
                    self.current_hint = None
            return True

        m_gl = _GAS_LOC_RE.match(text)
        if m_gl is not None:
            fid = m_gl.group("fid")
            line = int(m_gl.group("line"))
            if line < 1:
                self.current_hint = None
            elif self.primary_file_ids:
                self.current_hint = line if fid in self.primary_file_ids else None
            else:
                if len(self.untracked_loc_fids) < 2:
                    self.untracked_loc_fids.add(fid)
                self.current_hint = line if len(self.untracked_loc_fids) == 1 else None
            return True

        m_ml = _MASM_LINE_RE.match(text)
        if m_ml is not None:
            line = int(m_ml.group("line"))
            self.current_hint = line if (self.masm_in_primary and line >= 1) else None
            return True

        m_sl = _SASS_LINE_RE.match(text)
        if m_sl is not None:
            norm = self._norm_path(m_sl.group("path"))
            line = int(m_sl.group("line"))
            if self.sass_primary_path is None:
                self.sass_primary_path = norm
            self.current_hint = line if (norm == self.sass_primary_path and line >= 1) else None
            return True

        m_spvl = _SPIRV_LINE_RE.match(text)
        if m_spvl is not None:
            fid = m_spvl.group("fid")
            line = int(m_spvl.group("line"))
            if line < 1:
                self.current_hint = None
            elif self.primary_file_ids:
                self.current_hint = line if fid in self.primary_file_ids else None
            else:
                if len(self.untracked_loc_fids) < 2:
                    self.untracked_loc_fids.add(fid)
                self.current_hint = line if len(self.untracked_loc_fids) == 1 else None
            return True

        if _SPIRV_NOLINE_RE.match(text):
            self.current_hint = None
            return True

        # Plan 9 Go rows carry `(file:line)` on the same line as the instruction.
        m_go = _GO_LINE_RE.match(text)
        if m_go is not None:
            norm = self._norm_path(m_go.group("path"))
            line = int(m_go.group("line"))
            if self.go_primary_path is None:
                self.go_primary_path = norm
            self.current_hint = line if (norm == self.go_primary_path and line >= 1) else None
            return False

        return False


@dataclass
class _OpenFunc:
    name: str
    asm_start: int
    last_line: int
    header_source_line: int | None = None
    min_body_source_line: int | None = None
    insn_count: int = 0
    byte_count: int = 0
    flavor: str = "generic"
    saw_brace: bool = False
    brace_depth: int = 0
    has_parens: bool = False
    paren_depth: int = 0
    mlir_attr_depth: int = 0
    label_defs: dict[str, int] = field(default_factory=dict)
    label_refs: dict[str, list[int]] = field(default_factory=dict)
    label_ref_sets: dict[str, set[int]] = field(default_factory=dict)
    offset_lines: dict[str, int] = field(default_factory=dict)
    jump_target_offsets: set[str] = field(default_factory=set)
    truncated: bool = False

    def record_body_source_line(self, line: int | None) -> None:
        if line is None or line < 1:
            return
        if self.min_body_source_line is None or line < self.min_body_source_line:
            self.min_body_source_line = line

    def add_def(self, label: str, line_no: int) -> None:
        if label not in self.label_defs:
            if len(self.label_defs) < MAX_LABELS:
                self.label_defs[label] = line_no
            else:
                self.truncated = True

    def add_ref(self, label: str, line_no: int) -> None:
        if len(self.label_ref_sets) >= MAX_LABELS and label not in self.label_ref_sets:
            self.truncated = True
            return
        seen = self.label_ref_sets.setdefault(label, set())
        if line_no in seen:
            return
        if len(seen) >= MAX_LABEL_REFS:
            self.truncated = True
            return
        seen.add(line_no)
        self.label_refs.setdefault(label, []).append(line_no)

    def add_jump_target_offset(self, off: str) -> None:
        if off not in self.jump_target_offsets:
            if len(self.jump_target_offsets) < MAX_LABELS:
                self.jump_target_offsets.add(off)
            else:
                self.truncated = True


def _strip_quotes(name: str) -> str:
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        return name[1:-1]
    return name


def _normalize_label_name(raw: str) -> str:
    stripped = raw.strip()
    if stripped.endswith(":"):
        stripped = stripped[:-1].rstrip()
    return _strip_quotes(stripped)


def _normalize_compiler_hint(compiler_id: str | None) -> str:
    raw = (compiler_id or "").strip().lower()
    if raw == "golang":
        return "go"
    return _BUILTIN_ALIASES.get(raw, raw)


def _strip_inline_comment(line: str, *, strip_at_comment: bool = True) -> str:
    out = line.split("//", 1)[0].split(";", 1)[0]
    # Avoid truncating ARM/ARM64 immediate literals (`#0`, `#0x10`, `#-4`).
    hash_idx = out.find("#")
    if hash_idx != -1:
        nxt = out[hash_idx + 1 : hash_idx + 2]
        if not nxt or (not nxt.isdigit() and nxt not in "-+"):
            out = out[:hash_idx]
    if strip_at_comment:
        # Strip ARM32 `@` inline comments after code/labels while preserving
        # leading PTX predicate guards (`@%p1`) and symbol suffixes (`$LN4@foo`, `fn@PLT`).
        at_idx = out.find("@")
        while at_idx != -1:
            if at_idx > 0 and out[at_idx - 1] in (" ", "\t") and out[:at_idx].strip():
                out = out[:at_idx]
                break
            at_idx = out.find("@", at_idx + 1)
    return out


def _count_delims_outside_strings(
    text: str,
    open_ch: str,
    close_ch: str,
    *,
    line_comment: str = "//",
) -> tuple[int, int]:
    """Count ``open_ch`` and ``close_ch`` outside double-quoted strings and comments."""
    opens = 0
    closes = 0
    in_str = False
    escaped = False
    n = len(text)
    c_len = len(line_comment)
    c0 = line_comment[0] if c_len else ""
    i = 0
    while i < n:
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if c_len and ch == c0 and text[i : i + c_len] == line_comment:
                break
            if ch == '"':
                in_str = True
            elif ch == open_ch:
                opens += 1
            elif ch == close_ch:
                closes += 1
        i += 1
    return opens, closes


def _is_mlir_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in "_.$"


def _scan_mlir_sig_braces(text: str, attr_depth: int = 0) -> tuple[int, int, str, int]:
    """Scan MLIR signature braces while skipping strings, ``//`` comments, and ``attributes {...}``.

    Returns ``(opens, closes, inline_body, new_attr_depth)`` in a single O(n) pass.
    """
    opens = 0
    closes = 0
    in_str = False
    escaped = False
    n = len(text)
    body_start: int | None = None
    body_end: int | None = None
    body_depth = 0
    comment_start = n
    attr_kw = "attributes"
    attr_len = len(attr_kw)
    i = 0
    while i < n:
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            comment_start = i
            break
        elif ch == '"':
            in_str = True
        elif attr_depth > 0:
            if ch == "{":
                attr_depth += 1
            elif ch == "}":
                attr_depth -= 1
        elif (
            body_start is None
            and ch == "a"
            and text[i : i + attr_len] == attr_kw
            and (i == 0 or not (_is_mlir_ident_char(text[i - 1]) or text[i - 1] in "@%"))
            and (i + attr_len == n or not _is_mlir_ident_char(text[i + attr_len]))
        ):
            j = i + attr_len
            while j < n and text[j] in (" ", "\t"):
                j += 1
            if j < n and text[j] == "{":
                attr_depth = 1
                i = j + 1
                continue
            i += attr_len - 1
        elif ch == "{":
            opens += 1
            if body_start is None:
                body_start = i + 1
                body_depth = 1
            elif body_end is None:
                body_depth += 1
        elif ch == "}":
            closes += 1
            if body_start is not None and body_end is None:
                body_depth -= 1
                if body_depth == 0:
                    body_end = i
        i += 1
    inline_body = (
        text[body_start : body_end if body_end is not None else comment_start].strip()
        if body_start is not None
        else ""
    )
    return opens, closes, inline_body, attr_depth


_WAT_HEADER_FORMS: frozenset[str] = frozenset(
    {"param", "result", "local", "export", "type", "import"}
)


def _count_wat_inline_insns(text: str) -> int:
    """Count direct instruction S-expressions inside a single-line WAT ``(func ...)``."""
    in_str = False
    escaped = False
    n = len(text)
    depth = 0
    count = 0
    i = 0
    while i < n:
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == ";" and i + 1 < n and text[i + 1] == ";":
                break
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
                if depth == 2:
                    j = i + 1
                    while j < n and text[j] in (" ", "\t"):
                        j += 1
                    k = j
                    while k < n and text[k] not in (" ", "\t", ")", "(", '"'):
                        k += 1
                    head = text[j:k]
                    if head and head not in _WAT_HEADER_FORMS:
                        count += 1
            elif ch == ")" and depth > 0:
                depth -= 1
        i += 1
    return count


def _infer_raw_bytes(text: str) -> int:
    count = infer_encoded_bytes(text)
    if count > 0:
        return count
    m_masm = _MASM_RAW_BYTES_RE.match(text)
    if m_masm is not None:
        return len(m_masm.group("hex").split())
    return 0


def _primary_source_line(row: _Row, raw_hint: int | None) -> int | None:
    if row.kind is not None:
        if row.source_file_id == 0 and row.source_line is not None and row.source_line >= 1:
            return row.source_line
        return None
    if raw_hint is not None and raw_hint >= 1:
        return raw_hint
    return None


def _is_raw_instruction(text: str, flavor: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if flavor == "sass":
        return _SASS_INSN_RE.match(text) is not None
    if stripped in ("{", "}", "(", ")", "]", "};"):
        return False
    if stripped.startswith(("#", ";", "//", "/*", "*")):
        return False
    if _RAW_DATA_LINE_RE.match(stripped):
        return False
    if flavor in ("generic", "ptx") and stripped.startswith("."):
        return False
    if flavor == "masm" and (
        stripped.endswith(("SEGMENT", "ENDS", "ENDP", "PROC"))
        or stripped.startswith(("$pdata$", "ALIGN "))
    ):
        return False
    if flavor == "spirv" and stripped.startswith(("OpLine ", "OpNoLine")):
        return False
    if flavor == "go" and (
        "FUNCDATA" in stripped
        or "PCDATA" in stripped
        or _GO_TEXT_PSEUDO_RE.search(stripped) is not None
    ):
        return False
    if flavor == "go" and stripped.startswith("0x") and "\t" not in stripped:
        return False
    if flavor == "wat" and stripped.startswith(
        ("(param ", "(param)", "(result ", "(result)", "(local ")
    ):
        return False
    return not (
        flavor == "v8"
        and stripped.startswith(
            ("Bytecode length:", "Parameter count", "Register count", "Frame size")
        )
    )


def _detect_local_label(text: str, flavor: str, *, in_func: bool) -> str | None:
    m_local = LOCAL_LABEL_RE.match(text)
    if m_local is not None:
        return m_local.group("label")
    m_msvc = _MSVC_LOCAL_LABEL_RE.match(text)
    if m_msvc is not None:
        return m_msvc.group("label")
    m_macho = _MACHO_INTERNAL_LABEL_RE.match(text)
    if m_macho is not None:
        return m_macho.group("label")
    if flavor == "spirv" or (in_func and _SPIRV_LABEL_DEF_RE.match(text)):
        m_spv = _SPIRV_LABEL_DEF_RE.match(text) or _SPIRV_NORM_LABEL_RE.match(text)
        if m_spv is not None:
            return m_spv.group("label")
    if flavor == "llvm":
        m_ll = _LLVM_BB_LABEL_RE.match(text)
        if m_ll is not None:
            return _strip_quotes(m_ll.group("label"))
    if flavor == "mlir":
        m_ml = _MLIR_BB_DEF_RE.match(text)
        if m_ml is not None:
            return m_ml.group("label")
    return None


def _match_function_start(
    row: _Row,
    text: str,
    compiler_hint: str,
    *,
    in_debug_section: bool,
    cur_func: _OpenFunc | None,
) -> tuple[str, str, int | None] | None:
    """Return ``(name, flavor, header_source_line)`` if ``row`` begins a function."""
    if in_debug_section:
        return None
    stripped = text.strip()
    if not stripped:
        return None

    is_label_kind = row.kind == "label"
    if row.kind in ("comment", "directive", "data"):
        return None

    # 1. Explicit high-confidence multi-adapter headers.
    m_ll = _LLVM_FUNC_RE.match(text)
    if m_ll is not None:
        return _strip_quotes(m_ll.group("name")), "llvm", None

    m_ml = _MLIR_FUNC_RE.match(text)
    if m_ml is not None:
        return _strip_quotes(m_ml.group("name")), "mlir", None

    m_ptx = _PTX_FUNC_RE.match(text)
    if m_ptx is not None:
        return m_ptx.group("name"), "ptx", None

    m_sass = _SASS_FUNC_RE.match(text)
    if m_sass is not None:
        return m_sass.group("name"), "sass", None

    m_spv = _SPIRV_FUNC_RE.match(text)
    if m_spv is not None:
        name = m_spv.group("name")
        if cur_func is not None and cur_func.flavor == "spirv" and cur_func.name == name:
            return None
        return name, "spirv", None

    m_wat = _WAT_FUNC_RE.match(text)
    if m_wat is not None:
        return m_wat.group("name"), "wat", None

    m_py_dis = _PY_DIS_HDR_RE.match(stripped)
    if m_py_dis is not None:
        return m_py_dis.group("name"), "python", None

    m_v8 = _V8_RAW_HDR_RE.match(stripped)
    if m_v8 is not None:
        return m_v8.group("name").strip(), "v8", None

    m_lua = _LUAJIT_HDR_RE.match(stripped)
    if m_lua is not None:
        name = m_lua.group("name")
        hdr_line: int | None = None
        if row.kind is None:
            m_ln = _LUAJIT_START_LINE_RE.search(name)
            if m_ln is not None:
                parsed_ln = int(m_ln.group("start"))
                hdr_line = parsed_ln if parsed_ln >= 1 else None
        return name, "luajit", hdr_line

    m_go = _GO_STEXT_RE.match(stripped)
    if m_go is not None:
        return m_go.group("name"), "go", None

    m_obj = _OBJDUMP_FUNC_RE.match(stripped)
    if m_obj is not None:
        name = m_obj.group("name").strip()
        if name in _SECTION_PSEUDO_LABELS:
            return None
        return name, "objdump", None

    m_proc = _MASM_PROC_RE.match(text)
    if m_proc is not None:
        return _strip_quotes(m_proc.group("name")), "masm", None

    if ";" in stripped:
        m_jraw = _JAVAP_RAW_METHOD_RE.match(text)
        if m_jraw is not None:
            return m_jraw.group("name").strip(), "javap", None

    # 2. Adapter-specific normalized label headers.
    if compiler_hint in ("python-dis", "python", "py", "dis"):
        m_py_lbl = _PY_LABEL_HDR_RE.match(stripped)
        if m_py_lbl is not None:
            hdr_line = int(m_py_lbl.group("line")) if m_py_lbl.group("line") else None
            return m_py_lbl.group("name"), "python", hdr_line

    if compiler_hint in ("java", "javac", "javap", "jvm"):
        if stripped.startswith(("public class ", "class ", "final class ", "interface ", "enum ")):
            return None
        if stripped.endswith(("):", "}:")) or " throws " in stripped:
            m_jn = _JAVAP_NORM_METHOD_RE.match(stripped)
            if m_jn is not None:
                return m_jn.group("name").strip(), "javap", None

    if compiler_hint in ("haskell-core", "ghc-core", "haskell-simpl"):
        if _GHC_CORE_SIG_RE.match(stripped):
            return None
        m_bind = _GHC_CORE_BIND_RE.match(stripped)
        if m_bind is not None:
            return m_bind.group("name"), "ghc-core", None

    # 3. Quoted COFF/MSVC function label (`"?foo@@YAHH@Z":`).
    m_quoted = _QUOTED_LABEL_RE.match(text)
    if m_quoted is not None:
        return m_quoted.group("name"), "generic", None

    # 4. Swift mangled symbol label (`$s4math3addyS2i_SitF:`).
    m_swift = _SWIFT_FUNC_LABEL_RE.match(text)
    if m_swift is not None:
        return m_swift.group("name"), "generic", None

    # 5. Normalized label-kind fallback (handles compiler_id=None for SPIR-V, Python, Java, WAT, etc.).
    if is_label_kind:
        if compiler_hint == "spirv" or (
            cur_func is not None
            and cur_func.flavor == "spirv"
            and _SPIRV_NORM_LABEL_RE.match(stripped)
        ):
            return None
        if _SPIRV_NORM_LABEL_RE.match(stripped) and cur_func is None:
            return _normalize_label_name(stripped), "spirv", None
        if (
            LOCAL_LABEL_RE.match(text)
            or _MSVC_LOCAL_LABEL_RE.match(text)
            or _MACHO_INTERNAL_LABEL_RE.match(text)
        ):
            return None
        if _GHC_CORE_SIG_RE.match(stripped):
            return None
        m_bind = _GHC_CORE_BIND_RE.match(stripped)
        if m_bind is not None:
            return m_bind.group("name"), "ghc-core", None
        if stripped.startswith(("public class ", "class ", "final class ", "interface ", "enum ")):
            return None
        if stripped.endswith(":"):
            name = _normalize_label_name(stripped)
            if not name or name in _SECTION_PSEUDO_LABELS:
                return None
            if name.startswith(("$L", "$LN", "$BB")):
                return None
            if (
                cur_func is not None
                and cur_func.flavor == "javap"
                and _JAVAP_NORM_METHOD_RE.match(stripped) is not None
            ):
                return name, "javap", None
            return name, _infer_label_flavor(compiler_hint, name), None
        return None

    # 6. Raw top-level assembly function label (reuses cfg.FUNC_LABEL_RE).
    if (
        LOCAL_LABEL_RE.match(text)
        or _MSVC_LOCAL_LABEL_RE.match(text)
        or _MACHO_INTERNAL_LABEL_RE.match(text)
    ):
        return None
    if cur_func is not None and cur_func.flavor in ("llvm", "mlir", "ptx", "python", "javap"):
        return None
    head = _strip_inline_comment(text).rstrip()
    is_demangled_ns = (
        "::" in head
        and text[0] not in " \t.#;$@!/"
        and head.endswith(":")
        and not head.endswith("::")
    )
    if FUNC_LABEL_RE.match(text) or is_demangled_ns:
        if "; @line " in stripped:
            m_py_lbl = _PY_LABEL_HDR_RE.match(stripped)
            if m_py_lbl is not None:
                hdr_line = int(m_py_lbl.group("line")) if m_py_lbl.group("line") else None
                return m_py_lbl.group("name"), "python", hdr_line
        if stripped.startswith(
            (
                "//",
                "@",
                "!",
                "- |",
                "public class ",
                "class ",
                "Disassembly of section",
                "Fatbin ",
                "LineNumberTable",
                "LocalVariableTable",
                "Code:",
            )
        ):
            return None
        if head.endswith("::"):
            return None
        raw_head = head if is_demangled_ns else stripped.split(":", 1)[0]
        if raw_head.endswith("::"):
            return None
        name = _normalize_label_name(raw_head)
        if not name or name.endswith(":") or name in _SECTION_PSEUDO_LABELS:
            return None
        return name, _infer_label_flavor(compiler_hint, name), None

    return None


def _infer_label_flavor(compiler_hint: str, name: str) -> str:
    hint = _normalize_compiler_hint(compiler_hint)
    if (
        hint in ("python-dis", "python", "py", "dis")
        or name == "<module>"
        or (name.startswith("<") and name.endswith(">"))
        or ".<locals>." in name
    ):
        return "python"
    if (
        hint in ("java", "javac", "javap", "jvm")
        or name == "static {}"
        or (
            "(" in name
            and ")" in name
            and "::" not in name
            and (
                " throws " in name
                or name.startswith(
                    ("public ", "private ", "protected ", "synchronized ", "native ")
                )
            )
        )
    ):
        return "javap"
    if hint == "cuda-ptx":
        return "ptx"
    if hint == "cuda-sass":
        return "sass"
    if hint == "spirv":
        return "spirv"
    if hint == "msvc":
        return "masm"
    if hint == "go":
        return "go"
    if hint in ("wasm", "wat") and name.startswith("$"):
        return "wat"
    return "generic"


def _collect_refs_and_offsets(cur: _OpenFunc, row: _Row, text: str) -> None:
    """Record label refs and bytecode offset targets for the active function."""
    stripped = text.strip()
    if cur.flavor == "llvm":
        for m in _LLVM_LABEL_REF_RE.finditer(text):
            cur.add_ref(_strip_quotes(m.group("label")), row.line_no)
        return
    if cur.flavor == "mlir":
        for m in _MLIR_BB_REF_RE.finditer(_strip_inline_comment(text, strip_at_comment=False)):
            cur.add_ref(m.group("label"), row.line_no)
        return
    if cur.flavor == "spirv":
        m_br = _SPIRV_BRANCH_RE.search(text)
        if m_br is not None:
            for tok in _SPIRV_ID_RE.findall(m_br.group("ops")):
                cur.add_ref(tok, row.line_no)
        return
    if cur.flavor == "python":
        m_py_off = _PY_OFF_RE.match(text)
        if m_py_off is not None:
            off = m_py_off.group("off")
            if off not in cur.offset_lines:
                if len(cur.offset_lines) < MAX_LABELS:
                    cur.offset_lines[off] = row.line_no
                else:
                    cur.truncated = True
            if m_py_off.group("mark") == ">>":
                cur.add_jump_target_offset(off)
        m_to = _PY_TO_REF_RE.search(text)
        if m_to is not None:
            off = m_to.group("off")
            cur.add_jump_target_offset(off)
            cur.add_ref(off, row.line_no)
        return
    if cur.flavor == "javap":
        m_joff = _JAVAP_OFF_RE.match(text)
        if m_joff is not None:
            off = m_joff.group("off")
            if off not in cur.offset_lines:
                if len(cur.offset_lines) < MAX_LABELS:
                    cur.offset_lines[off] = row.line_no
                else:
                    cur.truncated = True
        m_jbr = _JAVAP_BRANCH_REF_RE.match(text)
        if m_jbr is not None:
            off = m_jbr.group("off")
            cur.add_jump_target_offset(off)
            cur.add_ref(off, row.line_no)
        return

    # General assembly local label references (ELF, COFF, MSVC, Mach-O, ARM64, RISC-V, PTX, AMDGPU).
    body = stripped
    pred_m = PRED_GUARD_RE.match(body)
    if pred_m is not None:
        body = pred_m.group("rest").strip()
    body = _strip_inline_comment(body)
    for tok in LABEL_REF_RE.findall(body):
        cur.add_ref(tok, row.line_no)
    for tok in _MSVC_LABEL_REF_RE.findall(body):
        if "@" in tok:
            cur.add_ref(tok, row.line_no)


@dataclass
class _SymbolState:
    functions: list[FunctionSymbol] = field(default_factory=list)
    out_labels: dict[str, LabelSymbol] = field(default_factory=dict)
    colliding_labels: set[str] = field(default_factory=set)
    colliding_overflow: bool = False
    truncated: bool = False


def _finalize_func(cur: _OpenFunc, state: _SymbolState) -> None:
    if len(state.functions) >= MAX_FUNCTIONS:
        state.truncated = True
        return
    if cur.truncated:
        state.truncated = True

    # Materialize jump-target offsets for Python / JVM bytecode.
    for off in cur.jump_target_offsets:
        def_ln = cur.offset_lines.get(off)
        if def_ln is not None:
            cur.add_def(off, def_ln)
    if cur.truncated:
        state.truncated = True

    fn_labels: dict[str, LabelSymbol] = {}
    for label, def_line in cur.label_defs.items():
        if len(fn_labels) >= MAX_LABELS:
            state.truncated = True
            break
        refs = tuple(sorted(cur.label_refs.get(label, ())))
        fn_labels[label] = LabelSymbol(def_line=def_line, ref_lines=refs)

    func_index = len(state.functions)
    if cur.header_source_line is not None:
        src_line: int | None = cur.header_source_line
        src_kind: SourceLineKind | None = "header"
    elif cur.min_body_source_line is not None:
        src_line = cur.min_body_source_line
        src_kind = "first_insn"
    else:
        src_line = None
        src_kind = None

    state.functions.append(
        FunctionSymbol(
            name=cur.name,
            asm_start=cur.asm_start,
            asm_end=max(cur.asm_start, cur.last_line),
            source_line=src_line,
            source_line_kind=src_kind,
            insn_count=cur.insn_count,
            byte_count=cur.byte_count,
            labels=fn_labels,
        )
    )

    # Top-level labels retain ONLY names unique across all functions in the pane.
    for label, sym in fn_labels.items():
        if label in state.colliding_labels:
            continue
        if label in state.out_labels:
            del state.out_labels[label]
            if len(state.colliding_labels) < MAX_LABELS * 2:
                state.colliding_labels.add(label)
            else:
                state.colliding_overflow = True
                state.truncated = True
        elif state.colliding_overflow:
            # Once colliding_labels is saturated we cannot prove uniqueness safely.
            state.truncated = True
        elif len(state.out_labels) < MAX_LABELS:
            state.out_labels[label] = LabelSymbol(
                def_line=sym.def_line,
                ref_lines=sym.ref_lines,
                func_index=func_index,
            )
        else:
            state.truncated = True


def _extract_rows(
    rows: Iterable[_Row],
    *,
    compiler_id: str | None = None,
    truncated: bool = False,
) -> PaneSymbols:
    compiler_hint = _normalize_compiler_hint(compiler_id)
    state = _SymbolState(truncated=truncated)
    cur: _OpenFunc | None = None
    in_debug_section = False
    raw_files = _RawFileTracker()

    for idx, row in enumerate(rows, start=1):
        if idx > MAX_SYMBOL_LINES:
            state.truncated = True
            break
        text = row.text[:MAX_LINE_SCAN_CHARS]
        stripped = text.strip()

        if row.kind is None:
            if stripped == ".amdgpu_metadata":
                in_debug_section = True
                if cur is not None:
                    _finalize_func(cur, state)
                    cur = None
                continue
            if stripped == ".end_amdgpu_metadata":
                in_debug_section = False
                continue
            m_sec = _RAW_SECTION_RE.match(text)
            if m_sec is not None:
                sec = m_sec.group("sec") or m_sec.group("dir") or ""
                subsec = m_sec.group("subsec")
                in_debug_section = (
                    sec.startswith(_NON_CODE_SECTION_PREFIXES)
                    or "__debug" in sec
                    or (
                        subsec is not None
                        and (subsec.startswith(_NON_CODE_SECTION_PREFIXES) or "__debug" in subsec)
                    )
                )
                if in_debug_section and cur is not None:
                    _finalize_func(cur, state)
                    cur = None
                continue
            if stripped in (".text", ".code"):
                in_debug_section = False
                continue
            if raw_files.handle_line(text):
                continue

        # Explicit end delimiters for structured IR / bytecode formats.
        if cur is not None:
            if cur.flavor == "masm" and _MASM_ENDP_RE.match(text):
                cur.last_line = row.line_no
                _finalize_func(cur, state)
                cur = None
                continue
            if cur.flavor == "spirv" and _SPIRV_END_RE.match(text):
                cur.last_line = row.line_no
                if row.kind == "instruction":
                    cur.insn_count += 1
                _finalize_func(cur, state)
                cur = None
                continue
            if cur.flavor == "v8" and _V8_END_RE.match(stripped):
                _finalize_func(cur, state)
                cur = None
                continue
            if cur.flavor == "llvm" and stripped == "}":
                cur.last_line = row.line_no
                _finalize_func(cur, state)
                cur = None
                continue
            if cur.flavor == "ptx" and stripped.startswith("}"):
                cur.last_line = row.line_no
                _finalize_func(cur, state)
                cur = None
                continue
            if cur.flavor == "mlir":
                # Body-less forward declarations (`func.func private @ext(i32)`) end before next decl or `}`.
                if not cur.saw_brace and _MLIR_FUNC_RE.match(text):
                    _finalize_func(cur, state)
                    cur = None
                elif not cur.saw_brace and stripped == "}":
                    _finalize_func(cur, state)
                    cur = None
                    continue
                else:
                    was_in_body = cur.saw_brace
                    if was_in_body:
                        opens, closes = _count_delims_outside_strings(
                            text, "{", "}", line_comment="//"
                        )
                        inline_body = ""
                    else:
                        opens, closes, inline_body, cur.mlir_attr_depth = _scan_mlir_sig_braces(
                            text, cur.mlir_attr_depth
                        )
                    if opens > 0:
                        cur.saw_brace = True
                    cur.brace_depth += opens - closes
                    cur.last_line = row.line_no
                    bb_label = (
                        _detect_local_label(text, "mlir", in_func=True) if was_in_body else None
                    )
                    if was_in_body:
                        if bb_label is None and (
                            row.kind == "instruction"
                            or (row.kind is None and _is_raw_instruction(text, "mlir"))
                        ):
                            cur.insn_count += 1
                    elif cur.saw_brace and inline_body and _is_raw_instruction(inline_body, "mlir"):
                        cur.insn_count += 1
                    if cur.saw_brace and cur.brace_depth <= 0:
                        _finalize_func(cur, state)
                        cur = None
                        continue
                    if was_in_body:
                        if bb_label is not None:
                            cur.add_def(bb_label, row.line_no)
                        else:
                            _collect_refs_and_offsets(cur, row, text)
                        cur.record_body_source_line(
                            _primary_source_line(row, raw_files.current_hint)
                        )
                    continue
            elif cur.flavor == "wat" and cur.has_parens and ("(" in text or ")" in text):
                opens, closes = _count_delims_outside_strings(text, "(", ")", line_comment=";;")
                cur.paren_depth += opens - closes
                cur.last_line = row.line_no
                if row.kind == "instruction" or (
                    row.kind is None and _is_raw_instruction(text, "wat")
                ):
                    cur.insn_count += 1
                    cur.record_body_source_line(_primary_source_line(row, raw_files.current_hint))
                if cur.paren_depth <= 0:
                    _finalize_func(cur, state)
                    cur = None
                continue

        # Local label inside an active function (check before function-start detection).
        if cur is not None:
            local_lbl = _detect_local_label(text, cur.flavor, in_func=True)
            if local_lbl is not None and not (cur.flavor == "spirv" and _SPIRV_FUNC_RE.match(text)):
                cur.add_def(local_lbl, row.line_no)
                cur.last_line = row.line_no
                continue

        # Function start detection.
        fn_start = _match_function_start(
            row,
            text,
            compiler_hint,
            in_debug_section=in_debug_section,
            cur_func=cur,
        )
        if fn_start is not None:
            name, flavor, hdr_src = fn_start
            if cur is not None and not (
                flavor == "spirv" and cur.flavor == "spirv" and cur.name == name
            ):
                _finalize_func(cur, state)
            if cur is None or cur.name != name or cur.flavor != flavor:
                if row.kind is None:
                    raw_files.current_hint = None
                header_line = hdr_src if hdr_src is not None and hdr_src >= 1 else None
                if header_line is None and row.kind is not None:
                    header_line = _primary_source_line(row, None)
                mlir_inline_body = ""
                mlir_attr_depth = 0
                if flavor == "mlir":
                    opens, closes, mlir_inline_body, mlir_attr_depth = _scan_mlir_sig_braces(text)
                    saw_brace = opens > 0
                    brace_depth = opens - closes
                    has_parens = False
                    paren_depth = 0
                elif flavor == "wat":
                    opens, closes = _count_delims_outside_strings(text, "(", ")", line_comment=";;")
                    saw_brace = False
                    brace_depth = 0
                    has_parens = opens > 0 or closes > 0
                    paren_depth = opens - closes
                else:
                    clean = _strip_inline_comment(text)
                    saw_brace = "{" in clean
                    brace_depth = 0
                    has_parens = False
                    paren_depth = 0
                cur = _OpenFunc(
                    name=name,
                    asm_start=row.line_no,
                    last_line=row.line_no,
                    header_source_line=header_line,
                    flavor=flavor,
                    saw_brace=saw_brace,
                    brace_depth=brace_depth,
                    has_parens=has_parens,
                    paren_depth=paren_depth,
                    mlir_attr_depth=mlir_attr_depth,
                )
                if (
                    flavor == "mlir"
                    and saw_brace
                    and mlir_inline_body
                    and _is_raw_instruction(mlir_inline_body, "mlir")
                ):
                    cur.insn_count += 1
                elif flavor == "wat" and has_parens and paren_depth <= 0:
                    cur.insn_count = _count_wat_inline_insns(text)
                # Close single-line MLIR (`func.func @f() { return }`) or WAT (`(func $f (nop))`).
                if (flavor == "mlir" and saw_brace and brace_depth <= 0) or (
                    flavor == "wat" and has_parens and paren_depth <= 0
                ):
                    _finalize_func(cur, state)
                    cur = None
            continue

        # Inside an active function: update end line, instruction/byte counts, source line, refs.
        if cur is not None and stripped:
            is_insn = (
                row.kind == "instruction"
                if row.kind is not None
                else _is_raw_instruction(text, cur.flavor)
            )
            if is_insn:
                cur.insn_count += 1
                cur.byte_count += _infer_raw_bytes(text)
                cur.last_line = row.line_no
                cur.record_body_source_line(_primary_source_line(row, raw_files.current_hint))
                _collect_refs_and_offsets(cur, row, text)
            elif row.kind == "data" or (
                row.kind is None and not stripped.startswith((".", "#", ";", "//"))
            ):
                cur.last_line = row.line_no

    if cur is not None:
        _finalize_func(cur, state)

    return PaneSymbols(
        ok=True,
        functions=tuple(state.functions),
        labels=state.out_labels,
        truncated=state.truncated,
    )


def extract_pane_symbols(
    lines: Sequence[AsmLine] | Sequence[str],
    *,
    compiler_id: str | None = None,
) -> PaneSymbols:
    """Extract function spans and intra-function local labels from lines or ``AsmLine`` objects."""
    truncated_input = len(lines) > MAX_SYMBOL_LINES

    def _iter_rows() -> Iterable[_Row]:
        for idx, item in enumerate(lines, start=1):
            if idx > MAX_SYMBOL_LINES:
                break
            if isinstance(item, AsmLine):
                yield _Row(
                    line_no=item.asm_line,
                    text=item.text,
                    kind=item.kind,
                    source_file_id=item.source_file_id,
                    source_line=item.source_line,
                )
            elif isinstance(item, str):
                yield _Row(
                    line_no=idx,
                    text=item,
                    kind=None,
                    source_file_id=None,
                    source_line=None,
                )
            else:
                raise TypeError(
                    f"Expected AsmLine or str at index {idx - 1}, got {type(item).__name__}"
                )

    return _extract_rows(_iter_rows(), compiler_id=compiler_id, truncated=truncated_input)


def extract_pane_symbols_from_result(result: CompilationResult) -> PaneSymbols:
    """Extract function spans and labels from a normalized :class:`CompilationResult`."""
    return extract_pane_symbols(result.lines, compiler_id=result.compiler.id)
