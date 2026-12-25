"""Pure optimization-remark parsers (no PyYAML, no I/O).

Supported inputs:

* LLVM optimization records written by ``clang -fsave-optimization-record``
  (``--- !Passed`` / ``!Missed`` / ``!Analysis*`` YAML documents).  Only the tiny
  YAML subset LLVM emits is understood (top-level ``Key: value`` pairs, flow
  mappings such as ``DebugLoc: { File: ..., Line: 8, Column: 70 }`` and the
  ``Args:`` block sequence).  The scanner is iterative with explicit size, depth
  and count guards so hostile or truncated records can never recurse or
  allocate without bound.
* GCC ``-fopt-info-all=<file>`` text (``file:line:col: optimized|missed|note: msg``).
* Clang ``-Rpass*`` stderr remarks (``file:line:col: remark: msg [-Rpass=pass]``).
* rustc ``-C remark=all`` stderr notes (``note: file:line:col pass (kind): msg``).

Parsers return :class:`RawRemark` items carrying the compiler-reported path;
:func:`resolve_remarks` maps paths onto a ``CompilationResult.files`` table,
normalising ``<stdin>`` / ``<anon>`` / runner temp-file paths to the primary
buffer (``file_id=0``).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import cast

from vice_core.schema import (
    VALID_REMARKS_MODES,
    OptRemark,
    RemarkKind,
)

#: Hard cap on remarks kept per compilation (protects editors and MCP clients).
MAX_REMARKS = 5000
#: Hard cap on characters scanned from a single remark source.
MAX_REMARK_INPUT_CHARS = 16 * 1024 * 1024
#: Longest physical line scanned by any remark parser (longer lines are skipped).
MAX_RAW_LINE_CHARS = 8192
#: Longest logical YAML line (after joining wrapped flow mappings) we accept.
MAX_LOGICAL_LINE_CHARS = 64 * 1024
#: Maximum physical lines joined into one logical YAML line.
MAX_PHYSICAL_LINES_PER_LOGICAL = 64
#: Maximum ``Args:`` entries per YAML remark document.
MAX_ARGS_PER_REMARK = 512
#: Maximum flow-collection nesting depth before a value is rejected.
MAX_FLOW_DEPTH = 4
#: Longest remark message kept (longer messages are truncated with an ellipsis).
MAX_MESSAGE_CHARS = 2000
#: Longest pass name kept.
MAX_PASS_NAME_CHARS = 128

_PRIMARY_ALIASES = frozenset({"<stdin>", "<anon>", "-", "stdin"})
_UNKNOWN_FILES = frozenset({"", "<unknown file>", "<unknown>", "<built-in>", "<command line>"})
# Runner temp inputs: <tmp>/vice_XXXX/source.<ext>
_TEMP_SOURCE_RE = re.compile(r"(?:^|[/\\])vice_[^/\\]+[/\\]source\.[A-Za-z0-9_+-]+$")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]")


@dataclass(frozen=True)
class RawRemark:
    """Parser-level remark with an unresolved compiler-reported file path."""

    kind: RemarkKind
    pass_name: str
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None
    function: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clip(text: str) -> str:
    return text if len(text) <= MAX_MESSAGE_CHARS else text[: MAX_MESSAGE_CHARS - 1] + "…"


def _clip_pass(name: str) -> str:
    return name if len(name) <= MAX_PASS_NAME_CHARS else name[:MAX_PASS_NAME_CHARS]


def _allowed_kinds(mode: str) -> frozenset[RemarkKind] | None:
    """Return the set of kinds allowed for ``mode``, or ``None`` for ``all``."""
    if mode not in VALID_REMARKS_MODES:
        raise ValueError(f"Invalid remarks mode: {mode!r}")
    if mode == "off":
        return frozenset()
    if mode == "all":
        return None
    return frozenset((cast(RemarkKind, mode),))


def _pos_int(raw: str | None) -> int | None:
    """Return a positive int (1-based) or ``None`` for missing/zero/garbage values."""
    if raw is None:
        return None
    raw = raw.strip()
    if not raw.isdigit() or len(raw) > 9:
        return None
    value = int(raw)
    return value if value >= 1 else None


def _cap(text: str) -> str:
    return text[:MAX_REMARK_INPUT_CHARS] if len(text) > MAX_REMARK_INPUT_CHARS else text


# ---------------------------------------------------------------------------
# LLVM optimization records (YAML subset)
# ---------------------------------------------------------------------------

_DOC_START_RE = re.compile(r"^---\s*(?:!(?P<tag>[A-Za-z][\w-]*))?\s*$")
_TOP_KEY_RE = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):(?:\s+(?P<value>.*))?$")
_ARG_ITEM_RE = re.compile(r"^\s*-\s+(?P<key>[A-Za-z_][\w-]*):(?:\s+(?P<value>.*))?$")
_ARG_CONT_RE = re.compile(r"^\s+(?P<key>[A-Za-z_][\w-]*):(?:\s+(?P<value>.*))?$")


def _tag_to_kind(tag: str | None) -> RemarkKind | None:
    if not tag:
        return None
    if tag == "Passed":
        return "passed"
    if tag in ("Missed", "Failure"):
        return "missed"
    if tag.startswith("Analysis"):
        return "analysis"
    return None


def _scan_open_state(
    text: str,
    depth: int,
    quote: str | None,
    last_sig: str,
) -> tuple[int, str | None, str, bool]:
    """Incrementally update ``(depth, quote, last_sig_char, overflow)`` over ``text``."""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                quote = None
                last_sig = ch
        elif quote == '"':
            if ch == "\\":
                if i + 1 < n:
                    i += 2
                    continue
                break
            if ch == '"':
                quote = None
                last_sig = ch
        elif ch in ("'", '"'):
            # Quotes only open a scalar at the start of a value token.
            if not last_sig or last_sig in ":,{[-":
                quote = ch
            else:
                last_sig = ch
        elif ch in "{[":
            depth += 1
            if depth > MAX_FLOW_DEPTH:
                return depth, quote, ch, True
            last_sig = ch
        elif ch in "}]":
            depth = max(0, depth - 1)
            last_sig = ch
        elif not ch.isspace():
            last_sig = ch
        i += 1
    return depth, quote, last_sig, False


def _open_state(text: str) -> tuple[int, str | None, bool]:
    """Return ``(flow_depth, open_quote, overflow)`` after scanning ``text``."""
    depth, quote, _last_sig, overflow = _scan_open_state(text, 0, None, "")
    return depth, quote, overflow


def _unquote_single(raw: str) -> str:
    body = raw[1:-1] if len(raw) >= 2 and raw.endswith("'") else raw[1:]
    return body.replace("''", "'")


_DQ_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/", "0": "\0"}


def _unquote_double(raw: str) -> str:
    body = raw[1:-1] if len(raw) >= 2 and raw.endswith('"') else raw[1:]
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            nxt = body[i + 1]
            if nxt in _DQ_ESCAPES:
                out.append(_DQ_ESCAPES[nxt])
                i += 2
                continue
            width = {"x": 2, "u": 4, "U": 8}.get(nxt)
            if width is not None:
                hex_part = body[i + 2 : i + 2 + width]
                if len(hex_part) == width and all(c in "0123456789abcdefABCDEF" for c in hex_part):
                    code = int(hex_part, 16)
                    out.append(chr(code) if code <= 0x10FFFF else "?")
                    i += 2 + width
                    continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_scalar(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("'"):
        return _unquote_single(raw)
    if raw.startswith('"'):
        return _unquote_double(raw)
    return raw


def _split_top_level(body: str, sep: str) -> list[str]:
    """Split ``body`` on ``sep`` outside quotes and nested flow collections."""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    start = 0
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and body[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(body[start:i])
            start = i + 1
        i += 1
    parts.append(body[start:])
    return parts


def _parse_flow_mapping(raw: str) -> dict[str, str] | None:
    """Parse a single-level ``{ Key: value, ... }`` mapping (nested values kept raw)."""
    raw = raw.strip()
    if not raw.startswith("{"):
        return None
    _depth, _quote, overflow = _open_state(raw)
    if overflow:
        return None
    body = raw[1:-1] if raw.endswith("}") else raw[1:]
    out: dict[str, str] = {}
    for part in _split_top_level(body, ","):
        part = part.strip()
        if not part:
            continue
        key, sep, value = part.partition(":")
        if not sep:
            continue
        out[key.strip()] = _parse_scalar(value)
    return out


def _value(raw: str | None) -> str | dict[str, str] | None:
    if raw is None:
        return None
    stripped = raw.strip()
    if stripped.startswith("{"):
        return _parse_flow_mapping(stripped)
    return _parse_scalar(stripped)


def _logical_lines(lines: Iterable[str]) -> Iterable[str | None]:
    """Join physical lines wrapped inside flow mappings / quoted scalars.

    Scans each physical segment once (O(n) total) and yields ``None`` when a
    logical line exceeds :data:`MAX_LOGICAL_LINE_CHARS`, spans more than
    :data:`MAX_PHYSICAL_LINES_PER_LOGICAL` physical lines, or nests deeper than
    :data:`MAX_FLOW_DEPTH` (the caller drops the document).
    """
    parts: list[str] = []
    total_len = 0
    depth = 0
    quote: str | None = None
    last_sig = ""
    for line in lines:
        if len(line) > MAX_RAW_LINE_CHARS:
            yield None
            return
        seg = line.rstrip() if not parts else line.strip()
        add_len = len(seg) if not parts else len(seg) + 1
        total_len += add_len
        if total_len > MAX_LOGICAL_LINE_CHARS or len(parts) + 1 > MAX_PHYSICAL_LINES_PER_LOGICAL:
            yield None
            return
        parts.append(seg)
        depth, quote, last_sig, overflow = _scan_open_state(seg, depth, quote, last_sig)
        if overflow:
            yield None
            return
        if depth == 0 and quote is None:
            yield " ".join(parts)
            parts = []
            total_len = 0
            last_sig = ""
    if parts:
        yield " ".join(parts)


def _debugloc(value: str | dict[str, str] | None) -> tuple[str | None, int | None, int | None]:
    if not isinstance(value, dict):
        return None, None, None
    return value.get("File"), _pos_int(value.get("Line")), _pos_int(value.get("Column"))


def _remark_from_doc(kind: RemarkKind, doc_lines: list[str]) -> RawRemark | None:
    top: dict[str, str | dict[str, str] | None] = {}
    args: list[dict[str, str | dict[str, str] | None]] = []
    in_args = False
    for logical in _logical_lines(doc_lines):
        if logical is None:
            return None
        if not logical.strip() or logical.lstrip().startswith("#"):
            continue
        if not logical[0].isspace() and not logical.startswith("-"):
            match = _TOP_KEY_RE.match(logical)
            if match is None:
                continue
            key = match.group("key")
            in_args = key == "Args"
            if not in_args:
                top[key] = _value(match.group("value"))
            continue
        if not in_args:
            continue
        item = _ARG_ITEM_RE.match(logical)
        if item is not None:
            if len(args) >= MAX_ARGS_PER_REMARK:
                continue
            args.append({item.group("key"): _value(item.group("value"))})
            continue
        cont = _ARG_CONT_RE.match(logical)
        if cont is not None and args:
            args[-1].setdefault(cont.group("key"), _value(cont.group("value")))

    pass_name = top.get("Pass")
    name = top.get("Name")
    function = top.get("Function")
    file, line, column = _debugloc(top.get("DebugLoc"))
    pieces: list[str] = []
    for arg in args:
        for key, value in arg.items():
            if key == "DebugLoc":
                continue
            if isinstance(value, str):
                pieces.append(value)
            break
    message = "".join(pieces).strip()
    if not message:
        message = name if isinstance(name, str) else ""
    if not message and not isinstance(pass_name, str):
        return None
    return RawRemark(
        kind=kind,
        pass_name=_clip_pass(pass_name) if isinstance(pass_name, str) else "",
        message=_clip(" ".join(message.split())),
        file=file,
        line=line,
        column=column,
        function=function if isinstance(function, str) and function else None,
    )


def parse_optimization_records(
    text: str, *, limit: int = MAX_REMARKS, mode: str = "all"
) -> list[RawRemark]:
    """Parse LLVM ``-fsave-optimization-record`` YAML (subset) into raw remarks.

    Unknown document tags are skipped; truncated trailing documents are parsed
    best-effort; ``mode`` filters *before* counting toward ``limit``.
    """
    allowed = _allowed_kinds(mode)
    if allowed is not None and not allowed:
        return []
    out: list[RawRemark] = []
    kind: RemarkKind | None = None
    doc: list[str] = []
    in_doc = False

    def _flush() -> None:
        if (
            in_doc
            and kind is not None
            and (allowed is None or kind in allowed)
            and len(out) < limit
        ):
            remark = _remark_from_doc(kind, doc)
            if remark is not None:
                out.append(remark)

    for line in _cap(text).replace("\r\n", "\n").split("\n"):
        if len(line) > MAX_RAW_LINE_CHARS:
            if in_doc:
                # Drop oversized line's document so we don't join partial state.
                in_doc = False
                kind = None
                doc = []
            continue
        start = _DOC_START_RE.match(line)
        if start is not None:
            _flush()
            if len(out) >= limit:
                return out
            kind = _tag_to_kind(start.group("tag"))
            doc = []
            in_doc = True
            continue
        if line.rstrip() == "...":
            _flush()
            in_doc = False
            kind = None
            doc = []
            if len(out) >= limit:
                return out
            continue
        if in_doc and (allowed is None or kind in allowed):
            doc.append(line)
    _flush()
    return out[:limit]


# ---------------------------------------------------------------------------
# GCC -fopt-info
# ---------------------------------------------------------------------------

_GCC_OPT_INFO_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s+"
    r"(?P<kind>optimized|missed|note):\s+(?P<msg>.*)$"
)
_GCC_KIND: dict[str, RemarkKind] = {"optimized": "passed", "missed": "missed", "note": "analysis"}


def _gcc_pass_name(message: str) -> str:
    lowered = message.lower()
    if "slp" in lowered:
        return "slp-vect"
    if "vectoriz" in lowered or "vector mode" in lowered or "vectype" in lowered:
        return "vect"
    if "inlin" in lowered:
        return "inline"
    if "unroll" in lowered or "peeled" in lowered or "peeling" in lowered:
        return "loop-unroll"
    if "versioning" in lowered:
        return "loop-version"
    if "invariant" in lowered or "hoist" in lowered:
        return "lim"
    if "loop" in lowered:
        return "loop"
    return "opt-info"


def parse_gcc_opt_info(
    text: str, *, limit: int = MAX_REMARKS, mode: str = "all"
) -> list[RawRemark]:
    """Parse GCC ``-fopt-info-all`` output; unlocated dump noise lines are ignored."""
    allowed = _allowed_kinds(mode)
    if allowed is not None and not allowed:
        return []
    out: list[RawRemark] = []
    for line in _cap(text).replace("\r\n", "\n").split("\n"):
        if len(line) > MAX_RAW_LINE_CHARS:
            continue
        match = _GCC_OPT_INFO_RE.match(line)
        if match is None:
            continue
        kind = _GCC_KIND[match.group("kind")]
        if allowed is not None and kind not in allowed:
            continue
        message = match.group("msg").rstrip().lstrip("* ").strip()
        if not message:
            continue
        out.append(
            RawRemark(
                kind=kind,
                pass_name=_clip_pass(_gcc_pass_name(message)),
                message=_clip(" ".join(message.split())),
                file=match.group("file").strip(),
                line=_pos_int(match.group("line")),
                column=_pos_int(match.group("col")),
            )
        )
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Clang -Rpass* stderr
# ---------------------------------------------------------------------------

_CLANG_REMARK_HDR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?)(?::(?P<line>\d+)(?::(?P<col>\d+))?)?:\s*remark:\s*"
    r"(?P<msg>.*)$"
)
_RPASS_KIND: dict[str, RemarkKind] = {"": "passed", "-missed": "missed", "-analysis": "analysis"}
_MAX_RPASS_CONTINUATION = 64


def _split_rpass_tail(text: str) -> tuple[str, RemarkKind, str] | None:
    """Split trailing ``[-Rpass(-missed|-analysis)?=pass]`` without regex backtracking."""
    s = text.rstrip()
    if not s.endswith("]"):
        return None
    idx = s.rfind("[-Rpass")
    if idx < 0:
        return None
    tag = s[idx + 1 : -1]
    eq = tag.find("=")
    if eq < 0:
        return None
    suffix = tag[len("-Rpass") : eq]
    kind = _RPASS_KIND.get(suffix)
    if kind is None:
        return None
    pass_name = tag[eq + 1 :]
    if not pass_name or any(ch.isspace() or ch == "]" for ch in pass_name):
        return None
    return s[:idx].rstrip(), kind, _clip_pass(pass_name)


def parse_clang_rpass(
    stderr: str, *, limit: int = MAX_REMARKS, mode: str = "all"
) -> list[RawRemark]:
    """Parse Clang ``-Rpass`` / ``-Rpass-missed`` / ``-Rpass-analysis`` stderr remarks.

    Multi-line remarks (e.g. ``asm-printer`` basic-block tables) whose
    ``[-Rpass...=pass]`` tag appears on a later line are folded into one message.
    Remarks without a ``-Rpass`` tag (other ``remark:`` diagnostics) are ignored.
    """
    allowed = _allowed_kinds(mode)
    if allowed is not None and not allowed:
        return []
    out: list[RawRemark] = []
    lines = _cap(stderr).replace("\r\n", "\n").split("\n")
    idx = 0
    n = len(lines)
    while idx < n and len(out) < limit:
        raw_line = lines[idx]
        idx += 1
        if len(raw_line) > MAX_RAW_LINE_CHARS:
            continue
        header = _CLANG_REMARK_HDR_RE.match(raw_line.strip())
        if header is None:
            continue
        hdr_msg = header.group("msg").rstrip()
        tail = _split_rpass_tail(hdr_msg)
        pieces: list[str] = []
        if tail is None:
            pieces.append(hdr_msg)
            look = idx
            while look < n and look - idx < _MAX_RPASS_CONTINUATION:
                cont_raw = lines[look]
                if len(cont_raw) > MAX_RAW_LINE_CHARS:
                    break
                candidate = cont_raw.strip()
                if _CLANG_REMARK_HDR_RE.match(candidate):
                    break
                look += 1
                tail = _split_rpass_tail(candidate)
                if tail is not None:
                    idx = look
                    break
                pieces.append(candidate)
            if tail is None:
                continue
        tail_msg, kind, pass_name = tail
        if allowed is not None and kind not in allowed:
            continue
        pieces.append(tail_msg)
        message = " ".join(p for p in pieces if p)
        out.append(
            RawRemark(
                kind=kind,
                pass_name=pass_name,
                message=_clip(" ".join(message.split())),
                file=header.group("file").strip(),
                line=_pos_int(header.group("line")),
                column=_pos_int(header.group("col")),
            )
        )
    return out


# ---------------------------------------------------------------------------
# rustc -C remark=all stderr
# ---------------------------------------------------------------------------

RUSTC_REMARK_RE = re.compile(
    r"^note:\s+(?P<file>.+?):(?P<line>\d+):(?P<col>\d+)\s+(?P<pass>[\w.\-]+)\s+"
    r"\((?P<kind>success|missed|analysis|failure)\):\s?(?P<msg>.*)$"
)
_RUSTC_KIND: dict[str, RemarkKind] = {
    "success": "passed",
    "missed": "missed",
    "failure": "missed",
    "analysis": "analysis",
}


def strip_rustc_remarks(stderr: str) -> str:
    """Drop ``rustc -C remark=all`` note blocks from ``stderr`` to avoid duplicating them."""
    if not stderr:
        return stderr
    kept: list[str] = []
    in_remark = False
    for line in stderr.replace("\r\n", "\n").split("\n"):
        if len(line) <= MAX_RAW_LINE_CHARS and RUSTC_REMARK_RE.match(line) is not None:
            in_remark = True
            continue
        if in_remark and line[:1].isspace():
            continue
        in_remark = False
        kept.append(line)
    return "\n".join(kept)


def parse_rustc_remarks(
    stderr: str, *, limit: int = MAX_REMARKS, mode: str = "all"
) -> list[RawRemark]:
    """Parse rustc ``-C remark=all`` notes, folding indented continuation lines."""
    allowed = _allowed_kinds(mode)
    if allowed is not None and not allowed:
        return []
    out: list[RawRemark] = []
    current: dict[str, object] | None = None
    extra: list[str] = []

    def _flush() -> None:
        if current is None or len(out) >= limit:
            return
        kind = cast(RemarkKind, current["kind"])
        if allowed is not None and kind not in allowed:
            return
        message = " ".join([str(current["msg"]).strip(), *extra]).strip()
        out.append(
            RawRemark(
                kind=kind,
                pass_name=_clip_pass(str(current["pass"])),
                message=_clip(" ".join(message.split())),
                file=cast("str | None", current["file"]),
                line=cast("int | None", current["line"]),
                column=cast("int | None", current["col"]),
            )
        )

    for line in _cap(stderr).replace("\r\n", "\n").split("\n"):
        if len(line) > MAX_RAW_LINE_CHARS:
            _flush()
            current = None
            extra = []
            continue
        match = RUSTC_REMARK_RE.match(line)
        if match is not None:
            _flush()
            extra = []
            if len(out) >= limit:
                return out
            current = {
                "kind": _RUSTC_KIND[match.group("kind")],
                "pass": match.group("pass"),
                "msg": match.group("msg"),
                "file": match.group("file").strip(),
                "line": _pos_int(match.group("line")),
                "col": _pos_int(match.group("col")),
            }
            continue
        if current is not None and line[:1].isspace():
            stripped = line.strip()
            if stripped and len(extra) < 64:
                extra.append(stripped)
            continue
        _flush()
        current = None
        extra = []
    _flush()
    return out[:limit]


# ---------------------------------------------------------------------------
# Filtering & file-id resolution
# ---------------------------------------------------------------------------


def filter_remarks(remarks: Iterable[RawRemark], mode: str) -> list[RawRemark]:
    """Keep remarks matching ``mode`` (``off`` drops everything, ``all`` keeps everything)."""
    allowed = _allowed_kinds(mode)
    if allowed is not None and not allowed:
        return []
    if allowed is None:
        return list(remarks)
    return [r for r in remarks if r.kind in allowed]


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _norm_cmp(path: str) -> str:
    norm = _norm(path)
    if sys.platform == "win32" or _WIN_DRIVE_RE.match(path):
        return norm.lower()
    return norm


def _is_primary(path: str, source_path: str | None, primary_name: str) -> bool:
    if path in _PRIMARY_ALIASES:
        return True
    norm = _norm_cmp(path)
    if norm.endswith("/<stdin>") or norm.endswith("/<anon>"):
        return True
    if _TEMP_SOURCE_RE.search(path):
        return True
    for candidate in (source_path, primary_name):
        if not candidate:
            continue
        cand = _norm_cmp(candidate)
        if norm == cand:
            return True
        # Relative compiler path that is a suffix of the editor's absolute path.
        if not norm.startswith("/") and ":" not in norm and cand.endswith("/" + norm):
            return True
    return False


def resolve_remarks(
    raw: Iterable[RawRemark],
    files: Sequence[str],
    *,
    source_path: str | None = None,
    limit: int = MAX_REMARKS,
) -> tuple[tuple[OptRemark, ...], tuple[str, ...]]:
    """Map raw remarks onto ``files`` and return ``(remarks, extended_files)``.

    Primary-buffer aliases (``<stdin>``, ``<anon>``, ``<cwd>/<stdin>``, runner temp
    sources, ``source_path``) resolve to ``file_id=0``.  Unknown headers are
    appended to the file table.  Exact duplicates are dropped and at most
    ``limit`` remarks are returned.
    """
    table = list(files) or [source_path or "<stdin>"]
    primary_name = table[0]
    index = {_norm_cmp(name): idx for idx, name in enumerate(table)}
    out: list[OptRemark] = []
    seen: set[OptRemark] = set()
    for item in raw:
        file_id: int | None = None
        line = item.line
        column = item.column
        path = (item.file or "").strip()
        if path in _UNKNOWN_FILES or line is None:
            # No usable location: keep the remark, but never invent a line.
            file_id = None
            line = None
            column = None
        elif _is_primary(path, source_path, primary_name):
            file_id = 0
        else:
            key = _norm_cmp(path)
            found = index.get(key)
            if found is None:
                found = len(table)
                table.append(path)
                index[key] = found
            file_id = found
        remark = OptRemark(
            kind=item.kind,
            pass_name=_clip_pass(item.pass_name),
            message=item.message,
            file_id=file_id,
            line=line,
            column=column,
            function=item.function,
        )
        if remark in seen:
            continue
        seen.add(remark)
        out.append(remark)
        if len(out) >= limit:
            break
    if not out and not files:
        return (), tuple(files)
    return tuple(out), tuple(table)


def summarize_remarks(remarks: Sequence[OptRemark]) -> dict[str, int]:
    """Return per-kind counts (``passed``/``missed``/``analysis``/``total``)."""
    counts = {"passed": 0, "missed": 0, "analysis": 0}
    for remark in remarks:
        counts[remark.kind] += 1
    counts["total"] = len(remarks)
    return counts
