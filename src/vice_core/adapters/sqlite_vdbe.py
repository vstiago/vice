"""Zero-external-dependency SQLite VDBE ``EXPLAIN`` bytecode adapter.

Uses Python 3.11+ stdlib ``sqlite3`` against an isolated ``:memory:`` database.
DDL statements (``CREATE TABLE``, ``CREATE INDEX``, ``CREATE VIEW``) populate
the ephemeral in-memory schema; query/DML statements are NEVER executed and are
only inspected via ``EXPLAIN`` and ``EXPLAIN QUERY PLAN``.

Sandbox: an authorizer denies ``ATTACH``/``DETACH``/``PRAGMA`` and functions outside
an allowlist, a progress handler enforces the request deadline and cancellation,
``setlimit`` caps value/SQL sizes, and ``CREATE TABLE ... AS SELECT`` (the only DDL
that would run a query) is rejected.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import OPT_LEVEL_ONLY_POLICY, FlagPolicy
from vice_core.parsers.gas import ParsedAssembly
from vice_core.parsers.sqlite_vdbe import parse_sqlite_vdbe
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_BLOCKED_LEADING_KEYWORDS: frozenset[str] = frozenset({"ATTACH", "DETACH", "PRAGMA", "VACUUM"})
_DDL_LEADING_KEYWORDS: frozenset[str] = frozenset({"CREATE", "ALTER", "DROP"})
_CTAS_RE = re.compile(
    r"^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r"(?:\"(?:[^\"]|\"\")*\"|\[[^\]]*\]|`[^`]*`|[\w$]+)"
    r"(?:\s*\.\s*(?:\"(?:[^\"]|\"\")*\"|\[[^\]]*\]|`[^`]*`|[\w$]+))?\s*AS\b",
    re.IGNORECASE,
)

#: Opcodes between progress-handler callbacks (deadline / cancel checks).
_PROGRESS_OPS = 1000
#: Limits applied with ``Connection.setlimit`` (name, value); missing names are skipped.
_SQLITE_LIMITS: tuple[tuple[str, int], ...] = (
    ("SQLITE_LIMIT_LENGTH", 1_000_000),
    ("SQLITE_LIMIT_SQL_LENGTH", 1_000_000),
    ("SQLITE_LIMIT_COLUMN", 2000),
    ("SQLITE_LIMIT_EXPR_DEPTH", 1000),
    ("SQLITE_LIMIT_COMPOUND_SELECT", 500),
    ("SQLITE_LIMIT_VDBE_OP", 250_000),
    ("SQLITE_LIMIT_FUNCTION_ARG", 127),
    ("SQLITE_LIMIT_ATTACHED", 0),
    ("SQLITE_LIMIT_LIKE_PATTERN_LENGTH", 50_000),
    ("SQLITE_LIMIT_VARIABLE_NUMBER", 32_766),
    ("SQLITE_LIMIT_TRIGGER_DEPTH", 10),
    ("SQLITE_LIMIT_WORKER_THREADS", 0),
)
#: Built-in SQL functions allowed in the sandbox (core, aggregate, window, date, math, JSON).
_ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        # core scalar
        "abs", "changes", "char", "coalesce", "concat", "concat_ws", "format", "glob",
        "hex", "ifnull", "iif", "instr", "last_insert_rowid", "length", "like",
        "likelihood", "likely", "lower", "ltrim", "max", "min", "nullif", "octet_length",
        "printf", "quote", "random", "replace", "round", "rtrim", "sign", "soundex",
        "sqlite_version", "substr", "substring", "total_changes", "trim", "typeof",
        "unhex", "unicode", "unlikely", "upper",
        # aggregate
        "avg", "count", "group_concat", "string_agg", "sum", "total",
        # window
        "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag",
        "lead", "first_value", "last_value", "nth_value",
        # date/time
        "date", "time", "datetime", "julianday", "unixepoch", "strftime", "timediff",
        # math
        "acos", "acosh", "asin", "asinh", "atan", "atan2", "atanh", "ceil", "ceiling",
        "cos", "cosh", "degrees", "exp", "floor", "ln", "log", "log10", "log2", "mod",
        "pi", "pow", "power", "radians", "sin", "sinh", "sqrt", "tan", "tanh", "trunc",
        # JSON
        "json", "jsonb", "json_array", "jsonb_array", "json_array_length", "json_error_position",
        "json_extract", "jsonb_extract", "json_insert", "jsonb_insert", "json_object",
        "jsonb_object", "json_patch", "jsonb_patch", "json_pretty", "json_remove",
        "jsonb_remove", "json_replace", "jsonb_replace", "json_set", "jsonb_set", "json_type",
        "json_valid", "json_quote", "json_group_array", "jsonb_group_array",
        "json_group_object", "jsonb_group_object", "json_each", "json_tree",
    }
)  # fmt: skip
_DENIED_ACTIONS: frozenset[int] = frozenset(
    getattr(sqlite3, name)
    for name in ("SQLITE_ATTACH", "SQLITE_DETACH", "SQLITE_PRAGMA")
    if hasattr(sqlite3, name)
)
_SQLITE_FUNCTION: int = getattr(sqlite3, "SQLITE_FUNCTION", 31)


def _authorizer(
    action: int, arg1: str | None, arg2: str | None, _db: str | None, _trigger: str | None
) -> int:
    if action in _DENIED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == _SQLITE_FUNCTION:
        name = (arg2 or "").lower()
        if name not in _ALLOWED_FUNCTIONS:
            return sqlite3.SQLITE_DENY
    _ = arg1
    return sqlite3.SQLITE_OK


def _sandboxed_connection(
    deadline: float | None, cancel_event: threading.Event | None, abort: list[str]
) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for name, value in _SQLITE_LIMITS:
        category = getattr(sqlite3, name, None)
        if isinstance(category, int):
            with contextlib.suppress(sqlite3.Error, AttributeError):
                conn.setlimit(category, value)

    def _progress() -> int:
        if cancel_event is not None and cancel_event.is_set():
            abort.append("cancelled")
            return 1
        if deadline is not None and time.monotonic() >= deadline:
            abort.append("timed_out")
            return 1
        return 0

    conn.set_authorizer(_authorizer)
    conn.set_progress_handler(_progress, _PROGRESS_OPS)
    return conn


def _leading_keyword(stmt: str) -> str:
    cleaned = _BLOCK_COMMENT_RE.sub(" ", _LINE_COMMENT_RE.sub(" ", stmt)).strip()
    if not cleaned:
        return ""
    return cleaned.split(None, 1)[0].upper()


def _split_sql_statements_with_lines(source_text: str) -> list[tuple[int, str]]:
    """Split SQL source into ``(1-based start_line, statement)`` tuples."""
    stmts: list[tuple[int, str]] = []
    buf: list[str] = []
    start_line: int | None = None

    for idx, line in enumerate(source_text.replace("\r\n", "\n").splitlines(), start=1):
        stripped = line.strip()
        if not buf and (not stripped or stripped.startswith("--")):
            continue
        if start_line is None:
            start_line = idx
        buf.append(line)
        joined = "\n".join(buf)
        if sqlite3.complete_statement(joined):
            stmts.append((start_line, joined.strip()))
            buf = []
            start_line = None

    if buf and start_line is not None:
        rem = "\n".join(buf).strip()
        if rem:
            stmts.append((start_line, rem))
    return stmts


def explain_sql_to_vdbe(
    source_text: str,
    *,
    timeout_ms: int | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str, str]:
    """Explain SQL statements in an isolated ``:memory:`` SQLite DB.

    Returns ``(ok, formatted_vdbe_text, error_text)``.
    """
    ok, out, err, _abort = _explain_sql(
        source_text, timeout_ms=timeout_ms, cancel_event=cancel_event
    )
    return ok, out, err


def _explain_sql(
    source_text: str,
    *,
    timeout_ms: int | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str, str, str | None]:
    """Like :func:`explain_sql_to_vdbe`, plus the abort reason (``timed_out``/``cancelled``)."""
    stmts = _split_sql_statements_with_lines(source_text)
    if not stmts:
        return True, "; (empty SQL buffer)\n", "", None

    deadline = None if timeout_ms is None else time.monotonic() + max(timeout_ms, 1) / 1000.0
    abort: list[str] = []

    def _fail(line: int, exc: BaseException) -> tuple[bool, str, str, str | None]:
        if abort:
            reason = abort[0]
            what = "timed out" if reason == "timed_out" else "cancelled"
            return False, "", f"<stdin>:{line}:1: error: SQLite statement {what}", reason
        return False, "", f"<stdin>:{line}:1: error: {exc}", None

    try:
        conn = _sandboxed_connection(deadline, cancel_event, abort)
    except sqlite3.Error as exc:
        return False, "", f"<stdin>:1:1: error: {exc}", None
    out_lines: list[str] = [
        f"; SQLite {sqlite3.sqlite_version} VDBE bytecode (:memory:)",
        "; addr  opcode           p1    p2    p3    p4                      p5  comment",
    ]
    explained_any = False

    try:
        cur = conn.cursor()
        for start_line, stmt in stmts:
            kw = _leading_keyword(stmt)
            if not kw:
                continue
            if kw in _BLOCKED_LEADING_KEYWORDS:
                return (
                    False,
                    "",
                    f"<stdin>:{start_line}:1: error: Statement '{kw}' is disallowed in vice sqlite sandbox",
                    None,
                )

            first_line = " ".join(stmt.splitlines()[0].strip().split())
            if len(first_line) > 72:
                first_line = first_line[:69] + "..."

            if kw in _DDL_LEADING_KEYWORDS:
                cleaned = _BLOCK_COMMENT_RE.sub(" ", _LINE_COMMENT_RE.sub(" ", stmt))
                if _CTAS_RE.match(cleaned):
                    return (
                        False,
                        "",
                        f"<stdin>:{start_line}:1: error: CREATE TABLE ... AS SELECT is "
                        "disallowed in vice sqlite sandbox (declare the columns instead)",
                        None,
                    )
                try:
                    cur.execute(stmt)
                except (sqlite3.Error, sqlite3.Warning) as exc:
                    return _fail(start_line, exc)
                out_lines.append(f"; schema@L{start_line}: {first_line}")
                continue

            # Strip leading EXPLAIN if the user already wrote it.
            target_sql = stmt
            if kw == "EXPLAIN":
                target_sql = re.sub(
                    r"^\s*EXPLAIN(?:\s+QUERY\s+PLAN)?\s+", "", stmt, flags=re.IGNORECASE
                )

            out_lines.append(f"-- stmt@{start_line}: {first_line}")
            try:
                plan_rows = cur.execute(f"EXPLAIN QUERY PLAN {target_sql}").fetchall()
                for prow in plan_rows:
                    detail = prow[-1] if prow else ""
                    out_lines.append(f"; plan: {detail}")
                rows = cur.execute(f"EXPLAIN {target_sql}").fetchall()
            except (sqlite3.Error, sqlite3.Warning) as exc:
                return _fail(start_line, exc)

            explained_any = True
            for row in rows:
                addr, opcode, p1, p2, p3, p4, p5, comment = row
                p4_s = "" if p4 is None else str(p4)
                cmt_s = "" if comment is None else str(comment)
                row_txt = f"  {addr:<4}  {opcode:<15}  {p1:<4}  {p2:<4}  {p3:<4}  {p4_s:<22}  {p5:<2}  {cmt_s}".rstrip()
                out_lines.append(row_txt)

        if not explained_any:
            out_lines.append(
                "; (DDL schema loaded; add a SELECT/INSERT/UPDATE/DELETE query to inspect VDBE bytecode)"
            )
    finally:
        conn.close()

    return True, "\n".join(out_lines) + "\n", "", None


class SqliteVdbeAdapter:
    """Zero-install SQLite VDBE ``EXPLAIN`` bytecode adapter using Python stdlib ``sqlite3``."""

    def __init__(self, *, adapter_id: str = "sqlite") -> None:
        self._id = adapter_id

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "SQLite VDBE Bytecode (EXPLAIN)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("sql",)

    def detect(self) -> CompilerDescriptor:
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=sys.executable,
            languages=self.languages,
            available=True,
            version=f"SQLite {sqlite3.sqlite_version}",
            target="sqlite-vdbe",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return OPT_LEVEL_ONLY_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        _ = (req, project_args)
        return CommandSpec(
            argv=(sys.executable, "-c", "import sqlite3"),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            stdin_filename="<stdin>",
            target="sqlite-vdbe",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        _ = (spec, on_process_start)
        start = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            return RunResult(
                exit_code=-1,
                stdout="",
                stderr="",
                raw_bytes=0,
                cancelled=True,
                compile_ms=0,
            )
        ok, stdout_text, stderr_text, abort = _explain_sql(
            req.source_text, timeout_ms=req.timeout_ms, cancel_event=cancel_event
        )
        elapsed_ms = int((time.monotonic() - start) * 1000)
        return RunResult(
            exit_code=0 if ok else (-1 if abort else 1),
            stdout=stdout_text,
            stderr=stderr_text,
            raw_bytes=len(stdout_text.encode("utf-8")),
            compile_ms=elapsed_ms,
            timed_out=abort == "timed_out",
            cancelled=abort == "cancelled",
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_sqlite_vdbe(
            raw_text,
            source_file=req.source_path or "<stdin>",
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, raw_stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        m = re.match(r"^([^:]+):(\d+):(\d+):\s*error:\s*(.+)$", raw_stderr.strip())
        if m is not None:
            return (
                Diagnostic(
                    file=m.group(1),
                    line=int(m.group(2)),
                    col=int(m.group(3)),
                    severity="error",
                    message=m.group(4).strip(),
                ),
            )
        if raw_stderr.strip():
            return (
                Diagnostic(
                    file=req.source_path or "<stdin>",
                    line=None,
                    col=None,
                    severity="error",
                    message=raw_stderr.strip(),
                ),
            )
        return ()

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        _ = spec
        return CompilerInfo(
            id=self._id,
            executable=sys.executable,
            version=f"SQLite {sqlite3.sqlite_version}",
            target="sqlite-vdbe",
            args=("EXPLAIN",),
        )
