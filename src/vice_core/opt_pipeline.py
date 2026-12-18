"""Clang/LLVM optimization pass pipeline runner (``-mllvm -print-after-all``).

Runs Clang safely with ``shell=False``, workspace-trust-checked project flags,
timeouts, cooperative cancellation, and returns an :class:`OptPipelineResult`.
"""

from __future__ import annotations

import json
import subprocess
import threading
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.c_cpp import ClangAdapter, infer_c_cpp_language
from vice_core.adapters.mlir import MlirAdapter
from vice_core.compile_db import lookup_compile_flags
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore, load_project_config
from vice_core.parsers.opt_pipeline import OptPipelineResult, parse_opt_pipeline
from vice_core.runner import run_command_spec
from vice_core.schema import CommandSpec


def _has_opt_flag(args: Sequence[str]) -> bool:
    return any(a.startswith("-O") for a in args)


def _is_mlir_request(filetype: str | None, source_path: str | None) -> bool:
    if filetype and filetype.strip().lower() == "mlir":
        return True
    return bool(source_path and Path(source_path).suffix.lower() == ".mlir")


def _run_mlir_opt_pipeline(
    *,
    source_text: str,
    source_path: str | None,
    extra_args: Sequence[str],
    changed_only: bool,
    strip_metadata: bool,
    demangle: bool,
    max_passes: int,
    timeout_ms: int,
    cwd: str | None,
    cancel_event: threading.Event | None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None,
    executable_override: str | None,
) -> OptPipelineResult:
    adapter = MlirAdapter(executable_override=executable_override)
    exe = adapter._resolve_driver() or "mlir-opt"
    if executable_override is None and not adapter.detect().available:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compiler=exe,
            error="mlir-opt executable not found on PATH (required for :VicePasses on MLIR).",
        )

    combined_args: list[str] = list(extra_args)
    if not combined_args:
        combined_args = ["--canonicalize", "--cse"]

    argv: list[str] = [
        exe,
        "--mlir-print-ir-after-all",
        "--mlir-print-ir-module-scope",
        *combined_args,
        "-",
    ]
    source_dir: str | None = None
    if source_path:
        parent = Path(source_path).parent
        if str(parent) not in ("", "."):
            source_dir = str(parent)

    spec = CommandSpec(
        argv=tuple(argv),
        input_mode="stdin",
        output_mode="stdout",
        cwd=cwd or source_dir,
        stdin_filename="<stdin>",
    )
    run_res = run_command_spec(
        spec,
        source_text,
        timeout_ms=timeout_ms,
        max_output_bytes=4 * 1024 * 1024,
        max_stderr_bytes=24 * 1024 * 1024,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if run_res.not_found:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=f"Compiler not found: {exe}",
        )
    if run_res.cancelled:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error="MLIR pass dump cancelled.",
        )
    if run_res.timed_out:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=f"MLIR pass dump timed out after {timeout_ms} ms.",
        )
    if run_res.exit_code != 0:
        err_preview = "\n".join(run_res.stderr.splitlines()[:12]).strip()
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=err_preview or f"mlir-opt exited with status {run_res.exit_code}",
        )

    passes, total_raw, passes_truncated = parse_opt_pipeline(
        run_res.stderr,
        changed_only=changed_only,
        strip_metadata=strip_metadata,
        demangle=demangle,
        max_passes=max_passes,
    )
    if not passes:
        return OptPipelineResult(
            ok=False,
            total_raw_passes=total_raw,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error="No MLIR passes were captured (pass flags like --canonicalize or --pass-pipeline=...).",
        )
    return OptPipelineResult(
        ok=True,
        passes=tuple(passes),
        total_raw_passes=total_raw,
        changed_only=changed_only,
        truncated=run_res.truncated or passes_truncated,
        compile_ms=run_res.compile_ms,
        compiler=exe,
        args=tuple(combined_args),
        error=None,
    )


def run_opt_pipeline(
    *,
    source_text: str,
    source_path: str | None = None,
    filetype: str | None = None,
    extra_args: Sequence[str] = (),
    changed_only: bool = True,
    strip_metadata: bool = True,
    demangle: bool = True,
    max_passes: int = 200,
    timeout_ms: int = 15_000,
    cwd: str | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    executable_override: str | None = None,
) -> OptPipelineResult:
    """Compile ``source_text`` with Clang ``-emit-llvm -mllvm -print-after-all`` (or ``mlir-opt`` for MLIR)."""
    if _is_mlir_request(filetype, source_path):
        return _run_mlir_opt_pipeline(
            source_text=source_text,
            source_path=source_path,
            extra_args=extra_args,
            changed_only=changed_only,
            strip_metadata=strip_metadata,
            demangle=demangle,
            max_passes=max_passes,
            timeout_ms=timeout_ms,
            cwd=cwd,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
            executable_override=executable_override,
        )
    lang = infer_c_cpp_language(filetype=filetype, source_path=source_path, default_lang="c++")
    adapter = ClangAdapter(
        adapter_id="clang++" if lang == "c++" else "clang",
        default_lang=lang,
        executable_override=executable_override,
    )
    exe = adapter._resolve_driver(lang)
    if executable_override is None and not adapter.detect().available:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compiler=exe,
            error="Clang/LLVM executable not found on PATH (required for :VicePasses).",
        )

    store = trust_store or WorkspaceTrustStore()
    project_args: list[str] = []
    cwd_override: str | None = None
    if source_path:
        src = Path(source_path)
        try:
            proj_cfg, _ = load_project_config(src, trust_store=store)
            if proj_cfg is not None:
                project_args.extend(proj_cfg.flags)
        except SecurityBoundaryError as exc:
            return OptPipelineResult(
                ok=False,
                changed_only=changed_only,
                compiler=exe,
                error=str(exc),
            )
        except (OSError, tomllib.TOMLDecodeError, ValueError):
            pass

        try:
            db_match, _ = lookup_compile_flags(src, trust_store=store)
            if db_match is not None:
                project_args.extend(db_match.args)
                if db_match.directory:
                    cwd_override = db_match.directory
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    combined_args: list[str] = [*project_args, *extra_args]
    if not _has_opt_flag(combined_args):
        combined_args.insert(0, "-O2")

    argv: list[str] = [
        exe,
        "-S",
        "-emit-llvm",
        "-fno-color-diagnostics",
        "-mllvm",
        "-print-after-all",
        "-mllvm",
        "-print-module-scope",
    ]
    source_dir: str | None = None
    if source_path:
        parent = Path(source_path).parent
        if str(parent) not in ("", "."):
            source_dir = str(parent)
            argv.extend(["-iquote", source_dir])

    argv.extend(combined_args)
    if "-x" not in combined_args:
        argv.extend(["-x", lang])
    argv.extend(["-", "-o", "-"])

    spec = CommandSpec(
        argv=tuple(argv),
        input_mode="stdin",
        output_mode="stdout",
        cwd=cwd_override or cwd or source_dir,
        stdin_filename="<stdin>",
    )

    run_res = run_command_spec(
        spec,
        source_text,
        timeout_ms=timeout_ms,
        max_output_bytes=4 * 1024 * 1024,
        max_stderr_bytes=24 * 1024 * 1024,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )

    if run_res.not_found:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=f"Compiler not found: {exe}",
        )
    if run_res.cancelled:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error="Optimization pass dump cancelled.",
        )
    if run_res.timed_out:
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=f"Optimization pass dump timed out after {timeout_ms} ms.",
        )
    if run_res.exit_code != 0:
        err_preview = "\n".join(run_res.stderr.splitlines()[:12]).strip()
        return OptPipelineResult(
            ok=False,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error=err_preview or f"Clang exited with status {run_res.exit_code}",
        )

    passes, total_raw, passes_truncated = parse_opt_pipeline(
        run_res.stderr,
        changed_only=changed_only,
        strip_metadata=strip_metadata,
        demangle=demangle,
        max_passes=max_passes,
    )
    if not passes:
        return OptPipelineResult(
            ok=False,
            total_raw_passes=total_raw,
            changed_only=changed_only,
            compile_ms=run_res.compile_ms,
            compiler=exe,
            args=tuple(combined_args),
            error="No LLVM optimization passes were captured (try -O1, -O2, or -O3).",
        )

    return OptPipelineResult(
        ok=True,
        passes=tuple(passes),
        total_raw_passes=total_raw,
        changed_only=changed_only,
        truncated=run_res.truncated or passes_truncated,
        compile_ms=run_res.compile_ms,
        compiler=exe,
        args=tuple(combined_args),
        error=None,
    )
