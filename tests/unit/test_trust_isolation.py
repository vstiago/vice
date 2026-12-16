"""Repository trust & execution isolation: javac hardening."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from vice_core.adapters.java import JavaAdapter
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore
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
