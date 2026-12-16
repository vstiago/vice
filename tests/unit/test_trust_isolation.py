"""Repository trust & execution isolation: javac hardening."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from vice_core.adapters.java import JavaAdapter
from vice_core.compile_db import (
    clear_compile_db_cache,
    compile_db_rsp_roots,
    lookup_compile_flags,
    sanitize_compile_db_args,
)
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore, load_project_config
from vice_core.flag_policy import JAVAC_PROJECT_DENIED, find_denied_flag
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest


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
