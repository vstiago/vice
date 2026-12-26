"""Two-step Java bytecode adapter (``javac -g`` -> ``javap -c -p -l``)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.adapters.c_cpp import _probe_compiler
from vice_core.config import SecurityBoundaryError
from vice_core.flag_policy import JAVAC_POLICY, JAVAC_PROJECT_DENIED, FlagPolicy, find_denied_flag
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.javap import parse_javap_bytecode
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"//[^\r\n]*")
_PUBLIC_TYPE_RE = re.compile(
    r"\bpublic\s+(?:(?:abstract|final|static|sealed|non-sealed)\s+)*"
    r"(?:class|interface|enum|record)\s+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)\b"
)
_JAVA_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


_JAVA_PROJECT_CLASSPATH_DIRS: tuple[str, ...] = (
    "target/classes",
    "target/test-classes",
    "build/classes/java/main",
    "build/classes/java/test",
)


def discover_java_classpath(source_path: str | None) -> tuple[Path, ...]:
    """Walk upward from ``source_path`` to detect Maven/Gradle compiled class directories."""
    return discover_java_project(source_path)[1]


def _is_trusted_root(project_root: Path, trusted_root: Path | None) -> bool:
    """True iff ``project_root`` is ``trusted_root`` or lies inside it."""
    if trusted_root is None:
        return False
    try:
        project_root.resolve().relative_to(trusted_root.resolve())
    except (ValueError, OSError):
        return False
    return True


def discover_java_project(source_path: str | None) -> tuple[Path | None, tuple[Path, ...]]:
    """Return ``(project_root, class_dirs)`` for the nearest Maven/Gradle project.

    ``project_root`` is the directory holding the compiled class directories (or
    ``None`` when nothing was found).
    """
    if not source_path:
        return None, ()
    cur = Path(source_path).resolve()
    if cur.is_file() or cur.suffix:
        cur = cur.parent
    for parent in (cur, *cur.parents):
        has_marker = any(
            (parent / marker).is_file()
            for marker in (
                "pom.xml",
                "build.gradle",
                "build.gradle.kts",
                "settings.gradle",
                "settings.gradle.kts",
            )
        )
        found = [parent / rel for rel in _JAVA_PROJECT_CLASSPATH_DIRS if (parent / rel).is_dir()]
        if found:
            return parent, tuple(found)
        if has_marker:
            return None, ()
    return None, ()


def detect_java_filename(source_text: str, source_path: str | None = None) -> str:
    """Choose the ``.java`` filename required by ``javac`` for public top-level types."""
    stripped = _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", source_text))
    match = _PUBLIC_TYPE_RE.search(stripped)
    if match:
        return f"{match.group('name')}.java"
    if source_path:
        path = Path(source_path)
        if path.suffix.lower() == ".java" and _JAVA_IDENT_RE.match(path.stem):
            return path.name
    return "ViceSnippet.java"


class JavaAdapter:
    """Compiles Java source with ``javac -g`` and disassembles JVM bytecode via ``javap``."""

    def __init__(
        self,
        *,
        adapter_id: str = "java",
        javac_override: str | None = None,
        javap_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._javac_override = javac_override
        self._javap_override = javap_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Java Bytecode (javac + javap)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("java",)

    def _resolve_javac(self) -> str | None:
        if self._javac_override:
            return self._javac_override
        return shutil.which("javac")

    def _resolve_javap(self) -> str | None:
        if self._javap_override:
            return self._javap_override
        return shutil.which("javap")

    def detect(self) -> CompilerDescriptor:
        javac = self._resolve_javac()
        javap = self._resolve_javap()
        available = javac is not None and javap is not None
        version = ""
        if javac is not None:
            version, _ = _probe_compiler(javac, allow_dumpmachine=False)
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=javac or "javac",
            languages=self.languages,
            available=available,
            version=version,
            target="jvm",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return JAVAC_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
        trusted_root: Path | None = None,
    ) -> CommandSpec:
        """Build the ``javac`` step.

        Annotation processing is always disabled (``-proc:none`` comes after every
        user/project flag), project flags that would load code into javac are
        rejected, and the auto-discovered Maven/Gradle classpath is only used when
        the project lies under ``trusted_root`` (the directory of a trusted ``.vice.toml``).
        """
        denied = find_denied_flag(project_args, JAVAC_PROJECT_DENIED)
        if denied is not None:
            raise SecurityBoundaryError(
                f"Project javac flag not allowed: {denied!r} "
                "(annotation processors, plugins, JVM options and @argfiles are disabled)"
            )
        javac = self._resolve_javac() or "javac"
        filename = detect_java_filename(req.source_text, req.source_path)
        combined = [*project_args, *req.extra_args]
        has_g = any(a == "-g" or a.startswith("-g:") for a in combined)
        has_cp = any(a in ("-cp", "-classpath", "--class-path") for a in combined)
        argv: list[str] = [javac]
        if not has_g:
            argv.append("-g")
        if not has_cp:
            cp_root, cp_dirs = discover_java_project(req.source_path)
            if cp_root is not None and cp_dirs and _is_trusted_root(cp_root, trusted_root):
                argv.extend(["-cp", os.pathsep.join(str(p) for p in cp_dirs)])
        argv.extend(combined)
        argv.append("-proc:none")
        argv.extend(["-d", "{outdir}", "{input}"])
        return CommandSpec(
            argv=tuple(argv),
            input_mode="file",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            stdin_filename=filename,
            temp_suffix=".java",
            template_indices=(len(argv) - 2, len(argv) - 1),
        )

    def project_notices(
        self, req: CompileRequest, *, trusted_root: Path | None = None
    ) -> tuple[Diagnostic, ...]:
        """Explain why an auto-discovered classpath was skipped (untrusted project)."""
        combined = [*req.extra_args]
        if any(a in ("-cp", "-classpath", "--class-path") for a in combined):
            return ()
        cp_root, cp_dirs = discover_java_project(req.source_path)
        if cp_root is None or not cp_dirs or _is_trusted_root(cp_root, trusted_root):
            return ()
        return (
            Diagnostic(
                file=str(req.source_path or ""),
                line=None,
                col=None,
                severity="note",
                message=(
                    f"Project classpath not used for untrusted project {cp_root}. "
                    "Add a .vice.toml at the project root and run `vice trust <path>` "
                    "or your editor's trust command to enable it."
                ),
            ),
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        javac = self._resolve_javac()
        javap = self._resolve_javap()
        if javac is None or javap is None:
            missing = "javac" if javac is None else "javap"
            return RunResult(
                exit_code=127,
                stdout="",
                stderr=f"Required Java tool not found on PATH: {missing}",
                compile_ms=0,
                raw_bytes=0,
                not_found=True,
            )

        filename = detect_java_filename(req.source_text, req.source_path)
        primary_stem = Path(filename).stem

        with tempfile.TemporaryDirectory(prefix="vice_java_", ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            src_file = tmp_dir / filename
            src_file.write_text(req.source_text, encoding="utf-8")

            eligible = (
                frozenset(spec.template_indices) if spec.template_indices is not None else None
            )
            javac_argv = tuple(
                (
                    str(src_file)
                    if tok == "{input}"
                    else (str(tmp_dir) if tok == "{outdir}" else tok)
                )
                if (eligible is None or i in eligible)
                else tok
                for i, tok in enumerate(spec.argv)
            )
            javac_spec = CommandSpec(
                argv=javac_argv,
                input_mode="stdin",
                output_mode="stdout",
                cwd=spec.cwd or str(tmp_dir),
                env=dict(spec.env),
                stdin_filename=filename,
                temp_suffix=".java",
            )
            step1 = run_command_spec(
                javac_spec,
                "",
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if step1.not_found or step1.timed_out or step1.cancelled or step1.exit_code != 0:
                return step1

            class_files = sorted(
                tmp_dir.rglob("*.class"),
                key=lambda p: (0 if p.stem == primary_stem else 1, len(p.stem), str(p)),
            )
            if not class_files:
                return RunResult(
                    exit_code=1,
                    stdout="",
                    stderr=step1.stderr or "javac succeeded but produced no .class files",
                    compile_ms=step1.compile_ms,
                    raw_bytes=0,
                )

            javap_spec = CommandSpec(
                argv=(javap, "-c", "-p", "-l", *[str(cf) for cf in class_files]),
                input_mode="stdin",
                output_mode="stdout",
                cwd=str(tmp_dir),
                stdin_filename=filename,
                temp_suffix=".java",
            )
            remaining_ms = max(1000, req.timeout_ms - step1.compile_ms)
            step2 = run_command_spec(
                javap_spec,
                "",
                timeout_ms=remaining_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            combined_stderr = "\n".join(
                s for s in (step1.stderr.strip(), step2.stderr.strip()) if s
            )
            return RunResult(
                exit_code=step2.exit_code,
                stdout=step2.stdout,
                stderr=combined_stderr,
                compile_ms=step1.compile_ms + step2.compile_ms,
                raw_bytes=step2.raw_bytes,
                timed_out=step2.timed_out,
                cancelled=step2.cancelled,
                truncated=step2.truncated,
                not_found=step2.not_found,
            )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        filename = detect_java_filename(req.source_text, req.source_path)
        return parse_javap_bytecode(raw_text, primary_file=filename, max_lines=req.max_lines)

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else desc.executable,
            version=desc.version,
            target=desc.target,
            args=tuple(spec.argv[1:]),
        )
