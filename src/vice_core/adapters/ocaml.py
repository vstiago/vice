"""Built-in OCaml native compiler adapter (``ocamlopt -S -g``) (#310).

Reuses the pure GAS parser and performs ``camlModule__fn_123`` -> ``Module.fn``
label cleanup when ``demangle=True``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import OCAML_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_CAML_SYM_RE = re.compile(r"^caml(?P<mod>[A-Z][A-Za-z0-9_]*?)__(?P<fn>[A-Za-z0-9_]+?)_\d+$")
_CAML_ENTRY_RE = re.compile(r"^caml(?P<mod>[A-Z][A-Za-z0-9_]*?)__entry$")
_LABEL_RE = re.compile(r"^([A-Za-z_.$][A-Za-z0-9_.$]*):$")


def cleanup_ocaml_symbol(sym: str) -> str:
    """Turn ``camlMath__add_123`` into ``Math.add`` (returns input unchanged otherwise)."""
    m_entry = _CAML_ENTRY_RE.match(sym)
    if m_entry is not None:
        return f"{m_entry.group('mod')}.entry"
    m = _CAML_SYM_RE.match(sym)
    if m is not None:
        return f"{m.group('mod')}.{m.group('fn')}"
    return sym


def _apply_ocaml_cleanup(parsed: ParsedAssembly) -> ParsedAssembly:
    new_lines = []
    changed = False
    for ln in parsed.lines:
        if ln.kind == "label":
            m = _LABEL_RE.match(ln.text.strip())
            if m:
                cleaned = cleanup_ocaml_symbol(m.group(1))
                if cleaned != m.group(1):
                    new_lines.append(replace(ln, text=f"{cleaned}:"))
                    changed = True
                    continue
        new_lines.append(ln)
    return replace(parsed, lines=tuple(new_lines)) if changed else parsed


class OcamlAdapter:
    """Compiles OCaml sources via ``ocamlopt -S -g -c`` and reads the generated ``.s`` file."""

    def __init__(
        self,
        *,
        adapter_id: str = "ocaml",
        executable_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._exe_override = executable_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "OCaml (ocamlopt -S -g)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("ocaml",)

    def flag_policy(self) -> FlagPolicy:
        return OCAML_POLICY

    def detect(self) -> CompilerDescriptor:
        resolved = self._exe_override or shutil.which("ocamlopt")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "ocamlopt",
            languages=self.languages,
            available=resolved is not None,
            target="ocaml-native",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("ocamlopt") or "ocamlopt"
        src = req.source_path or "Module.ml"
        argv = (exe, "-S", "-g", "-c", *project_args, *req.extra_args, src)
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            temp_suffix=".ml",
            cwd=cwd_override or req.cwd,
            target="ocaml-native",
        )

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        project_args: Sequence[str] | None = None,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        exe = self._exe_override or shutil.which("ocamlopt") or "ocamlopt"
        if project_args is not None:
            extra: tuple[str, ...] = (*project_args, *req.extra_args)
        else:
            argv_list = list(spec.argv)
            try:
                c_idx = argv_list.index("-c")
                extra = tuple(argv_list[c_idx + 1 : -1]) if c_idx + 1 < len(argv_list) else ()
            except ValueError:
                extra = req.extra_args
        raw_name = Path(req.source_path).name if req.source_path else "module.ml"
        stem = Path(raw_name).stem or "module"
        if not stem.replace("_", "").isalnum():
            stem = "module"
        with tempfile.TemporaryDirectory(
            prefix="vice-ocaml-", ignore_cleanup_errors=True
        ) as tmpdir:
            src_file = Path(tmpdir) / f"{stem}.ml"
            asm_file = Path(tmpdir) / f"{stem}.s"
            src_file.write_text(req.source_text, encoding="utf-8")
            run_spec = CommandSpec(
                argv=(exe, "-S", "-g", "-c", *extra, str(src_file)),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                target="ocaml-native",
            )
            res = run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if res.exit_code == 0 and asm_file.exists():
                asm_text = asm_file.read_text(encoding="utf-8", errors="replace")
                return replace(res, stdout=asm_text, raw_bytes=len(asm_text.encode("utf-8")))
            return res

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        parsed = parse_gas_assembly(
            raw_text,
            source_path=req.source_path,
            demangle=False,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
            max_lines=req.max_lines,
        )
        return _apply_ocaml_cleanup(parsed) if req.demangle else parsed

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else "ocamlopt",
            target="ocaml-native",
            args=spec.argv[1:],
        )
