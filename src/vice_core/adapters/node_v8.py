"""Node/V8 Ignition bytecode adapter using compile-only ``new vm.Script()`` (#301).

Security: NEVER executes user JavaScript. The inline harness only reads the
temporary source file and invokes ``new vm.Script(code)`` with ``--no-lazy`` so
V8 emits Ignition bytecode for every function without running top-level code.

Limitations:
* ``new vm.Script()`` parses classic scripts only; ES module ``import``/``export``
  syntax is rejected with a SyntaxError.
* Node emits ~4 MiB of bootstrap bytecode under ``--print-bytecode-filter=*``,
  so ``execute()`` enforces a 16 MiB ``max_output_bytes`` floor to avoid truncating
  user bytecode before the harness runs.
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import NODE_V8_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.v8_bytecode import BEGIN_MARKER, END_MARKER, parse_v8_bytecode
from vice_core.process_utils import creation_flags
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


def _build_harness(begin_marker: str, end_marker: str) -> str:
    """Build compile-only JS harness splitting nonces so V8 never embeds them verbatim."""
    b_mid = len(begin_marker) // 2
    e_mid = len(end_marker) // 2
    b_expr = f'"{begin_marker[:b_mid]}"+"{begin_marker[b_mid:]}"'
    e_expr = f'"{end_marker[:e_mid]}"+"{end_marker[e_mid:]}"'
    return (
        'const fs=require("fs"),vm=require("vm");'
        f'process.stdout.write({b_expr}+"\\n");'
        'const src=fs.readFileSync(process.argv[1],"utf8");'
        "new vm.Script(src,{filename:process.argv[1]});"
        f'process.stdout.write({e_expr}+"\\n");'
    )


_COMPILE_ONLY_HARNESS = _build_harness(BEGIN_MARKER, END_MARKER)
_BOOTSTRAP_OUTPUT_FLOOR = 16 * 1024 * 1024


def _slice_nonce_section(stdout: str, begin_marker: str, end_marker: str) -> str | None:
    """Return content strictly between standalone ``begin_marker`` and ``end_marker`` lines."""
    lines = stdout.replace("\r\n", "\n").splitlines()
    begin_idx: int | None = None
    for idx, line in enumerate(lines):
        if line == begin_marker:
            begin_idx = idx
    if begin_idx is None:
        return None
    end_idx: int | None = None
    for idx in range(begin_idx + 1, len(lines)):
        if lines[idx] == end_marker:
            end_idx = idx
            break
    body = lines[begin_idx + 1 : end_idx] if end_idx is not None else lines[begin_idx + 1 :]
    return "\n".join(body)


class NodeV8Adapter:
    """Compile-only Node/V8 Ignition bytecode adapter."""

    def __init__(self, *, executable_override: str | None = None) -> None:
        self._exe_override = executable_override
        self._cached_version: str | None = None

    @property
    def id(self) -> str:
        return "node-v8"

    @property
    def name(self) -> str:
        return "Node / V8 Ignition Bytecode"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("javascript",)

    def flag_policy(self) -> FlagPolicy:
        return NODE_V8_POLICY

    def _find_exe(self) -> str | None:
        return self._exe_override or shutil.which("node")

    def detect(self) -> CompilerDescriptor:
        exe = self._find_exe()
        if exe is None:
            return CompilerDescriptor(
                id=self.id,
                name=self.name,
                executable="node",
                languages=self.languages,
                available=False,
                target="v8-ignition",
            )
        if self._cached_version is None:
            try:
                proc = subprocess.run(  # noqa: S603
                    [exe, "--version"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5.0,
                    check=False,
                    shell=False,
                    creationflags=creation_flags(),
                )
                self._cached_version = proc.stdout.strip() if proc.returncode == 0 else ""
            except (OSError, subprocess.TimeoutExpired):
                self._cached_version = ""
        return CompilerDescriptor(
            id=self.id,
            name=self.name,
            executable=exe,
            languages=self.languages,
            available=True,
            version=self._cached_version,
            target="v8-ignition",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._find_exe() or "node"
        src = req.source_path or "input.js"
        argv = (
            exe,
            "--no-lazy",
            "--print-bytecode",
            "--print-bytecode-filter=*",
            *project_args,
            *req.extra_args,
            "-e",
            _COMPILE_ONLY_HARNESS,
            src,
        )
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            cwd=cwd_override or req.cwd,
            target="v8-ignition",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        exe = self._find_exe() or "node"
        nonce = secrets.token_hex(8)
        begin_marker = f"===VICE_V8_BEGIN_{nonce}==="
        end_marker = f"===VICE_V8_END_{nonce}==="
        harness = _build_harness(begin_marker, end_marker)
        with tempfile.TemporaryDirectory(prefix="vice-v8-") as tmpdir:
            src_name = Path(req.source_path).name if req.source_path else "input.js"
            if not src_name.endswith((".js", ".mjs", ".cjs")):
                src_name = "input.js"
            tmp_file = Path(tmpdir) / src_name
            tmp_file.write_text(req.source_text, encoding="utf-8")
            argv_list = list(spec.argv)
            try:
                e_idx = argv_list.index("-e")
            except ValueError:
                e_idx = -1
            extra = tuple(argv_list[4:e_idx]) if e_idx >= 4 else req.extra_args
            argv = (
                exe,
                "--no-lazy",
                "--print-bytecode",
                "--print-bytecode-filter=*",
                *extra,
                "-e",
                harness,
                str(tmp_file),
            )
            run_spec = CommandSpec(
                argv=argv,
                input_mode="file",
                output_mode="stdout",
                cwd=spec.cwd or tmpdir,
                env={"NODE_OPTIONS": ""},
                target="v8-ignition",
            )
            res = run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=max(req.max_output_bytes, _BOOTSTRAP_OUTPUT_FLOOR),
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            # Slice user section on per-run nonce line boundaries so neither Node
            # bootstrap noise nor user JS literals can collide with markers.
            sliced = _slice_nonce_section(res.stdout, begin_marker, end_marker)
            if sliced is not None:
                clean_lines = [
                    ln for ln in sliced.splitlines() if ln not in (BEGIN_MARKER, END_MARKER)
                ]
                return replace(
                    res,
                    stdout=f"{BEGIN_MARKER}\n"
                    + "\n".join(clean_lines).strip()
                    + f"\n{END_MARKER}\n",
                )
            return res

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        primary = req.source_path or "<stdin>"
        return parse_v8_bytecode(
            raw_text,
            primary_file=primary,
            source_text=req.source_text,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        desc = self.detect()
        return CompilerInfo(
            id=self.id,
            executable=spec.argv[0] if spec.argv else "node",
            version=desc.version,
            target="v8-ignition",
            args=spec.argv[1:],
        )
