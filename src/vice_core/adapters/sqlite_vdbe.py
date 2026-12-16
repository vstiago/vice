"""Zero-external-dependency SQLite VDBE ``EXPLAIN`` bytecode adapter.

Uses Python 3.11+ stdlib ``sqlite3`` against an isolated ``:memory:`` database.
DDL statements (``CREATE TABLE``, ``CREATE INDEX``, ``CREATE VIEW``) populate
the ephemeral in-memory schema; query/DML statements are NEVER executed and are
only inspected via ``EXPLAIN`` and ``EXPLAIN QUERY PLAN``.
"""

from __future__ import annotations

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


def explain_sql_to_vdbe(source_text: str) -> tuple[bool, str, str]:
    """Explain SQL statements in an isolated ``:memory:`` SQLite DB.

    Returns ``(ok, formatted_vdbe_text, error_text)``.
    """
    stmts = _split_sql_statements_with_lines(source_text)
    if not stmts:
        return True, "; (empty SQL buffer)\n", ""

    conn = sqlite3.connect(":memory:")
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
                )

            first_line = " ".join(stmt.splitlines()[0].strip().split())
            if len(first_line) > 72:
                first_line = first_line[:69] + "..."

            if kw in _DDL_LEADING_KEYWORDS:
                try:
                    cur.execute(stmt)
                except sqlite3.Error as exc:
                    return False, "", f"<stdin>:{start_line}:1: error: {exc}"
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
            except sqlite3.Error as exc:
                return False, "", f"<stdin>:{start_line}:1: error: {exc}"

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

    return True, "\n".join(out_lines) + "\n", ""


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
        ok, stdout_text, stderr_text = explain_sql_to_vdbe(req.source_text)
        elapsed_ms = int((time.monotonic() - start) * 1000)
        return RunResult(
            exit_code=0 if ok else 1,
            stdout=stdout_text,
            stderr=stderr_text,
            raw_bytes=len(stdout_text.encode("utf-8")),
            compile_ms=elapsed_ms,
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
