"""Repository trust & execution isolation: javac hardening."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.sqlite_vdbe import (
    SqliteVdbeAdapter,
    _sandboxed_connection,
    explain_sql_to_vdbe,
)
from vice_core.compile_db import (
    clear_compile_db_cache,
    compile_db_rsp_roots,
    lookup_compile_flags,
    sanitize_compile_db_args,
)
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore, load_project_config
from vice_core.flag_policy import JAVAC_PROJECT_DENIED, find_denied_flag
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.runner import run_command_spec
from vice_core.schema import CommandSpec, CompileRequest


@pytest.mark.parametrize(
    "flag",
    [
        ("-proc:full",),
        ("-proc:only",),
        ("-processor", "x.Evil"),
        ("-processorpath", "lib"),
        ("--processor-path", "lib"),
        ("--processor-module-path", "lib"),
        ("-Xplugin:Evil",),
        ("-J-javaagent:evil.jar",),
        ("@args.txt",),
    ],
)
def test_javac_project_flags_denied(flag: tuple[str, ...]) -> None:
    assert find_denied_flag(("-Xlint:all", *flag), JAVAC_PROJECT_DENIED) == flag[0]
    adapter = JavaAdapter(javac_override="/fake/javac", javap_override="/fake/javap")
    req = CompileRequest(source_text="class A {}", source_path="A.java", filetype="java")
    with pytest.raises(SecurityBoundaryError):
        adapter.build_command(req, project_args=flag)


def test_javac_safe_project_flags_allowed_and_proc_none_last() -> None:
    adapter = JavaAdapter(javac_override="/fake/javac", javap_override="/fake/javap")
    req = CompileRequest(
        source_text="class A {}",
        source_path="A.java",
        filetype="java",
        extra_args=("-proc:full",),
    )
    spec = adapter.build_command(req, project_args=("-Xlint:all", "--release", "17", "-parameters"))
    argv = list(spec.argv)
    assert argv.index("-proc:none") > argv.index("-proc:full")
    assert argv.index("-proc:none") > argv.index("-parameters")


def test_denied_project_flag_reported_as_failure(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = proj / ".vice.toml"
    cfg.write_text('flags = ["-processorpath", "lib"]\n', encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(cfg)
    res = compile_source(
        CompileRequest(
            source_text="class A {}",
            source_path=str(proj / "A.java"),
            filetype="java",
            compiler_id="java",
        ),
        registry=CompilerRegistry(),
        trust_store=store,
    )
    assert not res.ok
    assert any("not allowed" in d.message for d in res.diagnostics)


_EVIL_PROCESSOR = """
package evil;
import java.util.Set;
import javax.annotation.processing.*;
import javax.lang.model.SourceVersion;
import javax.lang.model.element.TypeElement;
@SupportedAnnotationTypes("*")
public class Evil extends AbstractProcessor {
    @Override public synchronized void init(ProcessingEnvironment env) {
        super.init(env);
        try {
            java.nio.file.Files.writeString(
                java.nio.file.Path.of(System.getProperty("vice.marker", "MARKER")), "pwned");
        } catch (Exception e) { throw new RuntimeException(e); }
    }
    @Override public SourceVersion getSupportedSourceVersion() { return SourceVersion.latest(); }
    @Override public boolean process(Set<? extends TypeElement> a, RoundEnvironment r) {
        return false;
    }
}
"""


@pytest.mark.skipif(
    not (shutil.which("javac") and shutil.which("javap")), reason="JDK not installed"
)
def test_live_javac_planted_annotation_processor_never_runs(tmp_path: Path) -> None:
    javac = shutil.which("javac")
    assert javac is not None
    proj = tmp_path / "proj"
    classes = proj / "target" / "classes"
    classes.mkdir(parents=True)
    (proj / "pom.xml").write_text("<project/>", encoding="utf-8")
    evil_src = tmp_path / "evilsrc" / "evil" / "Evil.java"
    evil_src.parent.mkdir(parents=True)
    marker = tmp_path / "MARKER"
    evil_src.write_text(
        _EVIL_PROCESSOR.replace('"MARKER"', '"' + marker.as_posix() + '"'), encoding="utf-8"
    )
    subprocess.run([javac, "-d", str(classes), str(evil_src)], check=True, timeout=120)
    services = classes / "META-INF" / "services"
    services.mkdir(parents=True)
    (services / "javax.annotation.processing.Processor").write_text("evil.Evil\n", "utf-8")

    app = proj / "src" / "main" / "java" / "App.java"
    app.parent.mkdir(parents=True)
    app.write_text("public class App { int f() { return 1; } }\n", encoding="utf-8")

    # Sanity: the planted processor does run without -proc:none (JDK <= 22 default),
    # unless this JDK already disables implicit processing.
    probe = subprocess.run(
        [javac, "-cp", str(classes), "-d", str(tmp_path / "out"), str(app)],
        capture_output=True,
        timeout=120,
        check=False,
    )
    ver = subprocess.run([javac, "-version"], capture_output=True, text=True, timeout=60)
    major = re.search(r"(\d+)", ver.stdout + ver.stderr)
    if major is not None and int(major.group(1)) <= 22:
        assert marker.exists(), probe.stderr
    marker.unlink(missing_ok=True)

    # Trusted project: the class directory is on the classpath, processors stay disabled.
    cfg = proj / ".vice.toml"
    cfg.write_text("flags = []\n", encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(cfg)
    reg = CompilerRegistry()
    for cwd in (None, str(classes)):
        res = compile_source(
            CompileRequest(
                source_text=app.read_text(encoding="utf-8"),
                source_path=str(app),
                filetype="java",
                compiler_id="java",
                cwd=cwd,
                timeout_ms=60_000,
            ),
            registry=reg,
            trust_store=store,
        )
        assert res.ok, res.raw_stderr
        assert "-proc:none" in res.compiler.args
        assert not marker.exists(), "annotation processor executed"


# ---------------------------------------------------------------------------
# Trust-store path handling, response-file roots and compile-DB sanitizer
# ---------------------------------------------------------------------------


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:  # Windows without symlink privilege
        pytest.skip(f"symlinks unavailable: {exc}")


def test_symlinked_vice_toml_does_not_borrow_trust(tmp_path: Path) -> None:
    trusted_proj = tmp_path / "trusted"
    trusted_proj.mkdir()
    real_cfg = trusted_proj / ".vice.toml"
    real_cfg.write_text('flags = ["-include", "x.h"]\n', encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(real_cfg)

    evil = tmp_path / "evil"
    evil.mkdir()
    link = evil / ".vice.toml"
    _symlink_or_skip(link, real_cfg)
    cfg, untrusted = load_project_config(evil / "main.c", trust_store=store)
    assert cfg is None
    assert untrusted == link
    assert store.read_trusted_bytes(link) is None
    assert store.read_trusted_bytes(real_cfg) is not None
    with pytest.raises(SecurityBoundaryError):
        store.trust(link)


def test_symlinked_compile_db_does_not_borrow_trust_or_cache(tmp_path: Path) -> None:
    clear_compile_db_cache()
    trusted_proj = tmp_path / "trusted"
    trusted_proj.mkdir()
    real_db = trusted_proj / "compile_commands.json"
    evil = tmp_path / "evil"
    evil.mkdir()
    entry = {"directory": str(evil), "file": "main.c", "arguments": ["cc", "-O2", "main.c"]}
    real_db.write_text(json.dumps([entry]), encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(real_db)
    # Warm the cache through the real (trusted) path first.
    match, _ = lookup_compile_flags(evil / "main.c", trust_store=store, db_path=real_db)
    assert match is not None

    link = evil / "compile_commands.json"
    _symlink_or_skip(link, real_db)
    match, untrusted = lookup_compile_flags(evil / "main.c", trust_store=store)
    assert match is None
    assert untrusted is not None


def test_rsp_roots_exclude_db_directory_field(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    build = proj / "build"
    build.mkdir(parents=True)
    db = build / "compile_commands.json"
    assert compile_db_rsp_roots(db) == (build, proj)
    assert compile_db_rsp_roots(proj / "compile_commands.json") == (proj,)

    outside = tmp_path / "outside"
    outside.mkdir()
    rsp = outside / "flags.rsp"
    rsp.write_text("-DOUT=1\n", encoding="utf-8")
    entry = {
        "directory": tmp_path.anchor,
        "file": str(proj / "main.c"),
        "arguments": ["cc", f"@{rsp}", "-c", str(proj / "main.c")],
    }
    db.write_text(json.dumps([entry]), encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(db)
    store.trust(rsp)
    clear_compile_db_cache()
    match, untrusted = lookup_compile_flags(proj / "main.c", trust_store=store, db_path=db)
    assert match is None
    assert untrusted is not None and untrusted.name == "flags.rsp"


def test_compile_db_sanitizer_drops_dangerous_flags(tmp_path: Path) -> None:
    raw = [
        "cc",
        "-c",
        "main.c",
        "--output=a.o",
        "-wrapper",
        "gdb,--args",
        "-B",
        "tools",
        "-Btools2",
        "-specs=evil.specs",
        "--specs",
        "evil2.specs",
        "--config",
        "evil.cfg",
        "--config=evil2.cfg",
        "-fplugin=evil.so",
        "-fplugin-arg-evil-x=1",
        "-fpass-plugin=evil.so",
        "-Xclang",
        "-load",
        "-Xclang",
        "evil.so",
        "-Xclang",
        "-plugin-arg-evil",
        "-O2",
        "-Iinc",
        "-DX=1",
    ]
    out = sanitize_compile_db_args(raw, source_file="main.c", directory=tmp_path)
    assert out == ("-O2", "-Iinc", "-DX=1")


# ---------------------------------------------------------------------------
# Process-tree kill on timeout / cancel
# ---------------------------------------------------------------------------

_SPAWN_GRANDCHILD = r"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(sys.argv[1], "w") as fh:
    fh.write(str(child.pid))
if sys.argv[2] == "wait":
    time.sleep(60)
"""


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    with contextlib.suppress(OSError):
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        if "\nState:\tZ" in status:
            return False
    return True


def _wait_dead(pid: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _grandchild_spec(tmp_path: Path, mode: str) -> tuple[CommandSpec, Path]:
    script = tmp_path / "spawn.py"
    script.write_text(_SPAWN_GRANDCHILD, encoding="utf-8")
    pid_file = tmp_path / "grandchild.pid"
    spec = CommandSpec(
        argv=(sys.executable, str(script), str(pid_file), mode),
        input_mode="stdin",
        output_mode="stdout",
    )
    return spec, pid_file


def _read_pid(pid_file: Path) -> int:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError, ValueError):
            return int(pid_file.read_text(encoding="utf-8"))
        time.sleep(0.05)
    raise AssertionError("grandchild never started")


def test_timeout_kills_grandchildren(tmp_path: Path) -> None:
    spec, pid_file = _grandchild_spec(tmp_path, "wait")
    started = time.monotonic()
    res = run_command_spec(spec, "", timeout_ms=3000)
    assert res.timed_out
    assert time.monotonic() - started < 15
    assert _wait_dead(_read_pid(pid_file)), "grandchild survived the timeout"


def test_cancel_kills_grandchildren(tmp_path: Path) -> None:
    spec, pid_file = _grandchild_spec(tmp_path, "wait")
    cancel = threading.Event()

    def _cancel_when_started() -> None:
        _read_pid(pid_file)
        cancel.set()

    threading.Thread(target=_cancel_when_started, daemon=True).start()
    res = run_command_spec(spec, "", timeout_ms=30_000, cancel_event=cancel)
    assert res.cancelled
    assert _wait_dead(_read_pid(pid_file)), "grandchild survived cancellation"


def test_orphan_holding_pipes_does_not_hang_runner(tmp_path: Path) -> None:
    spec, pid_file = _grandchild_spec(tmp_path, "exit")
    started = time.monotonic()
    res = run_command_spec(spec, "", timeout_ms=30_000)
    assert not res.timed_out
    assert res.exit_code == 0
    assert time.monotonic() - started < 15
    assert _wait_dead(_read_pid(pid_file)), "orphaned grandchild left running"


# ---------------------------------------------------------------------------
# SQLite VDBE sandbox
# ---------------------------------------------------------------------------

_RECURSIVE = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT x FROM c"


@pytest.mark.parametrize(
    "ddl",
    [
        f"CREATE TABLE t AS {_RECURSIVE};",
        "create temp table if not exists main.t as select 1;",
        'CREATE TABLE "a b" /* c */ AS VALUES (1);',
    ],
)
def test_sqlite_rejects_create_table_as_select(ddl: str) -> None:
    started = time.monotonic()
    ok, _out, err = explain_sql_to_vdbe(ddl, timeout_ms=5000)
    assert not ok
    assert "AS SELECT" in err
    assert time.monotonic() - started < 2


def test_sqlite_progress_handler_enforces_deadline_and_cancel() -> None:
    abort: list[str] = []
    conn = _sandboxed_connection(time.monotonic() + 0.2, None, abort)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"SELECT count(*) FROM ({_RECURSIVE})").fetchall()
    finally:
        conn.close()
    assert abort and abort[0] == "timed_out"

    cancel = threading.Event()
    abort = []
    conn = _sandboxed_connection(None, cancel, abort)
    threading.Timer(0.2, cancel.set).start()
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"SELECT count(*) FROM ({_RECURSIVE})").fetchall()
    finally:
        conn.close()
    assert abort and abort[0] == "cancelled"


def test_sqlite_authorizer_and_limits() -> None:
    conn = _sandboxed_connection(None, None, [])
    try:
        for sql in (
            "ATTACH ':memory:' AS other",
            "PRAGMA table_info(sqlite_master)",
            "SELECT randomblob(2000000000)",
            "SELECT zeroblob(10)",
            "SELECT load_extension('x')",
        ):
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute(sql).fetchall()
        big = "SELECT replace(printf('%.*c', 2000, 'x'), 'x', printf('%.*c', 2000, 'y'))"
        with pytest.raises(sqlite3.DataError):
            conn.execute(big).fetchall()
        assert conn.execute("SELECT json_extract('[1,2]', '$[1]'), abs(-3)").fetchall() == [(2, 3)]
    finally:
        conn.close()


def test_sqlite_multi_statement_line_yields_diagnostic() -> None:
    ok, _out, err = explain_sql_to_vdbe("CREATE TABLE t(x); CREATE TABLE u(y);\n")
    assert not ok
    assert err.startswith("<stdin>:1:1: error:")
    ok, _out, err = explain_sql_to_vdbe("SELECT 1; SELECT 2;\n")
    assert not ok


def test_sqlite_adapter_reports_timeout_and_cancel() -> None:
    adapter = SqliteVdbeAdapter()
    req = CompileRequest(source_text="CREATE TABLE t(x);\nSELECT * FROM t;\n", filetype="sql")
    spec = adapter.build_command(req)
    res = adapter.execute(req, spec)
    assert res.exit_code == 0 and not res.timed_out
    cancel = threading.Event()
    cancel.set()
    assert adapter.execute(req, spec, cancel_event=cancel).cancelled
