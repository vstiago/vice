"""Unit and live tests for M9.3 real-project workflows (:VicePreprocess, project helpers, SQLite VDBE)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from vice_core.adapters.java import JavaAdapter, discover_java_classpath
from vice_core.adapters.preprocess import parse_preprocessed_output
from vice_core.compile_db import find_all_compile_commands
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ORDERS_SQL = FIXTURES / "sql" / "orders.sql"


def _has_clang() -> bool:
    return bool(shutil.which("clang") or Path(r"C:\Program Files\LLVM\bin\clang.exe").is_file())


def test_parse_preprocessed_output_maps_primary_and_omits_system_headers() -> None:
    raw = (
        '# 1 "<stdin>"\n'
        '# 1 "<built-in>" 1\n'
        "typedef long ptrdiff_t;\n"
        '# 1 "/usr/include/stdio.h" 1 3\n'
        "extern int printf(const char *, ...);\n"
        '# 2 "<stdin>" 2\n'
        "int answer = (40 + 2);\n"
    )
    parsed = parse_preprocessed_output(raw, filter_system_headers=True)
    texts = [ln.text for ln in parsed.lines]
    assert any("system header lines omitted" in t for t in texts)
    assert "int answer = (40 + 2);" in texts
    assert 2 in parsed.mappings.source_to_asm


@pytest.mark.skipif(not _has_clang(), reason="clang not installed")
def test_preprocess_adapter_live_macro_expansion() -> None:
    src = "#define SQUARE(x) ((x) * (x))\nint f(int n) { return SQUARE(n + 1); }\n"
    res = compile_source(
        CompileRequest(
            source_text=src,
            filetype="cpp",
            compiler_id="preprocess",
        )
    )
    assert res.ok is True
    joined = "\n".join(ln.text for ln in res.lines)
    assert "((n + 1) * (n + 1))" in joined
    assert 2 in res.mappings.source_to_asm


def test_find_all_compile_commands_discovers_multi_build_dirs(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_file = src_dir / "main.cpp"
    src_file.write_text("int main() { return 0; }\n", encoding="utf-8")

    for rel in (
        "build-debug/compile_commands.json",
        "build-release/compile_commands.json",
        "out/build/x64-release/compile_commands.json",
    ):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("[]", encoding="utf-8")

    found = find_all_compile_commands(src_file)
    found_names = [f"{p.parent.name}/{p.name}" for p in found]
    assert "build-debug/compile_commands.json" in found_names
    assert "build-release/compile_commands.json" in found_names
    assert "x64-release/compile_commands.json" in found_names


def test_discover_java_classpath_maven_and_gradle(tmp_path: Path) -> None:
    # Maven layout
    mvn_root = tmp_path / "mvn_proj"
    (mvn_root / "pom.xml").parent.mkdir(parents=True)
    (mvn_root / "pom.xml").write_text("<project/>", encoding="utf-8")
    (mvn_root / "target/classes").mkdir(parents=True)
    java_src = mvn_root / "src/main/java/App.java"
    java_src.parent.mkdir(parents=True)
    java_src.write_text("public class App {}\n", encoding="utf-8")

    cp = discover_java_classpath(str(java_src))
    assert cp == (mvn_root / "target/classes",)

    adapter = JavaAdapter(javac_override="/usr/bin/javac", javap_override="/usr/bin/javap")
    app_req = CompileRequest(
        source_text="public class App {}\n",
        source_path=str(java_src),
        filetype="java",
        compiler_id="java",
    )
    # Untrusted project: no auto classpath, but an informational notice.
    untrusted = adapter.build_command(app_req)
    assert "-cp" not in untrusted.argv
    assert untrusted.argv[-4:] == ("-proc:none", "-d", "{outdir}", "{input}")
    notices = adapter.project_notices(app_req)
    assert len(notices) == 1 and notices[0].severity == "note"

    spec = adapter.build_command(app_req, trusted_root=mvn_root)
    assert adapter.project_notices(app_req, trusted_root=mvn_root) == ()
    assert "-cp" in spec.argv
    cp_idx = spec.argv.index("-cp")
    assert str(mvn_root / "target/classes") in spec.argv[cp_idx + 1]
    # A trusted subdirectory does not trust its parent project.
    sub_spec = adapter.build_command(app_req, trusted_root=mvn_root / "src")
    assert "-cp" not in sub_spec.argv

    # Gradle layout
    grd_root = tmp_path / "gradle_proj"
    (grd_root / "build.gradle").parent.mkdir(parents=True)
    (grd_root / "build.gradle").write_text("", encoding="utf-8")
    (grd_root / "build/classes/java/main").mkdir(parents=True)
    g_src = grd_root / "src/main/java/Main.java"
    g_src.parent.mkdir(parents=True)
    g_src.write_text("public class Main {}\n", encoding="utf-8")
    assert discover_java_classpath(str(g_src)) == (grd_root / "build/classes/java/main",)


def test_sqlite_vdbe_adapter_auto_routing_explain_and_sandbox() -> None:
    reg = CompilerRegistry(load_plugins=False)
    resolved = reg.resolve("auto", filetype="sql", source_path=str(ORDERS_SQL))
    assert resolved is not None and resolved.id == "sqlite"

    res = compile_source(
        CompileRequest(
            source_text=ORDERS_SQL.read_text(encoding="utf-8"),
            source_path=str(ORDERS_SQL),
            filetype="sql",
            compiler_id="auto",
        ),
        registry=reg,
    )
    assert res.ok is True
    assert res.compiler.id == "sqlite"
    assert res.compiler.target == "sqlite-vdbe"
    assert res.stats.instruction_count >= 5
    joined = "\n".join(ln.text for ln in res.lines)
    assert "idx_orders_customer" in joined
    assert "ResultRow" in joined
    assert "Halt" in joined
    # Line 9 is the SELECT statement -> mapped to VDBE instructions
    assert 9 in res.mappings.source_to_asm

    # Disallowed filesystem-touching statements are blocked cleanly
    blocked = compile_source(
        CompileRequest(
            source_text="ATTACH DATABASE '/tmp/evil.db' AS evil;\n",
            filetype="sql",
            compiler_id="sqlite",
        ),
        registry=reg,
    )
    assert blocked.ok is False
    assert blocked.diagnostics and "disallowed" in blocked.diagnostics[0].message.lower()

    # Syntax errors surface structured diagnostics with line number
    bad_sql = compile_source(
        CompileRequest(
            source_text="SELECT FROM WHERE;\n",
            filetype="sql",
            compiler_id="sqlite",
        ),
        registry=reg,
    )
    assert bad_sql.ok is False
    assert bad_sql.diagnostics and bad_sql.diagnostics[0].line == 1
