"""Command-line interface for ``vice-core`` (compile, list-compilers, trust, serve)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from vice_core import __version__

if TYPE_CHECKING:
    from vice_core.schema import CompilationResult, RemarksMode, SyntaxFlavor

# Populated lazily on first use so `vice --help` / `vice serve` avoid importing
# heavy subcommand graphs; remains directly patchable by tests.
CompilerRegistry: Any = None
compile_source: Any = None
McpServer: Any = None


def _get_registry_cls() -> Any:
    if CompilerRegistry is not None:
        return CompilerRegistry
    from vice_core.registry import CompilerRegistry as RegistryCls

    return RegistryCls


def _get_compile_source() -> Any:
    if compile_source is not None:
        return compile_source
    from vice_core.registry import compile_source as fn

    return fn


def _read_source_input(
    file_arg: str | None,
    *,
    label: str,
    stdin_source_path: str | None = None,
) -> tuple[str, str | None] | None:
    """Read source text from stdin (``None``/``'-'``) or a file path; ``None`` on error."""
    if file_arg is None or file_arg == "-":
        return sys.stdin.read(), stdin_source_path
    path = Path(file_arg)
    if not path.is_file():
        print(f"{label}: source file not found: {path}", file=sys.stderr)
        return None
    return path.read_text(encoding="utf-8"), str(path)


def _parse_extra_args(raw_groups: Sequence[str] | None) -> list[str]:
    """Split repeated ``--args`` strings into a flat argument list."""
    if not raw_groups:
        return []
    from vice_core.compile_db import split_command_line

    extra_args: list[str] = []
    for raw_arg_group in raw_groups:
        extra_args.extend(split_command_line(raw_arg_group))
    return extra_args


def _format_text_result(result: CompilationResult) -> str:
    if not result.ok:
        if result.diagnostics:
            return "\n".join(
                f"{d.file}:{d.line or 0}:{d.col or 0}: {d.severity}: {d.message}"
                for d in result.diagnostics
            )
        return result.raw_stderr or f"Compilation failed ({result.error_kind})"
    return "\n".join(line.text for line in result.lines)


def _cmd_compile(args: argparse.Namespace) -> int:
    from vice_core.schema import CompileRequest

    loaded = _read_source_input(args.file, label="vice", stdin_source_path=args.source_path)
    if loaded is None:
        return 2
    source_text, source_path = loaded
    extra_args = _parse_extra_args(args.args)

    req = CompileRequest(
        source_text=source_text,
        source_path=source_path,
        filetype=args.filetype,
        compiler_id=args.compiler,
        extra_args=tuple(extra_args),
        syntax=cast("SyntaxFlavor", args.syntax),
        demangle=not args.no_demangle,
        filter_directives=not args.keep_directives,
        filter_comments=not args.keep_comments,
        filter_unused_labels=not args.keep_unused_labels,
        timeout_ms=args.timeout_ms,
        remarks=cast("RemarksMode", args.remarks),
    )

    result = _get_compile_source()(req)

    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(result.to_json(indent=indent) + "\n")
    else:
        output = _format_text_result(result)
        if output:
            stream = sys.stdout if result.ok else sys.stderr
            stream.write(output + "\n")

    if result.ok:
        return 0
    if result.error_kind == "compiler_not_found":
        return 127
    return 1


def _cmd_list_compilers(args: argparse.Namespace) -> int:
    from vice_core.demangle import get_default_demangler

    reg = _get_registry_cls()()
    compilers = reg.list_compilers()
    if args.format == "json":
        payload = {
            "compilers": [c.to_dict() for c in compilers],
            "demanglers": get_default_demangler().available_tools,
            "plugin_errors": [e.to_dict() for e in reg.plugin_errors],
            "config_errors": list(reg.config_errors),
        }
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")
        return 0

    for comp in compilers:
        status = "available" if comp.available else "missing"
        langs = ",".join(comp.languages) if comp.languages else "*"
        target = f" [{comp.target}]" if comp.target else ""
        sys.stdout.write(
            f"{comp.id:<12} {status:<10} ({comp.source}) [{langs}]{target} -> {comp.executable}\n"
        )
    return 0


def _cmd_trust(args: argparse.Namespace) -> int:
    from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore

    store = WorkspaceTrustStore()
    if args.list:
        entries = store.list_trusted()
        if args.format == "json":
            sys.stdout.write(json.dumps(entries, indent=2) + "\n")
        else:
            for path, digest in sorted(entries.items()):
                sys.stdout.write(f"{digest[:12]}  {path}\n")
        return 0

    if not args.path:
        print("vice trust: provide a path or --list", file=sys.stderr)
        return 2

    target = Path(args.path)
    if args.revoke:
        removed = store.revoke(target)
        sys.stdout.write(f"{'Revoked' if removed else 'Not trusted'}: {target}\n")
        return 0

    if not target.is_file():
        print(f"vice trust: file not found: {target}", file=sys.stderr)
        return 2
    try:
        digest = store.trust(target)
    except SecurityBoundaryError as exc:
        print(f"vice trust: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(f"Trusted {target} (sha256:{digest[:12]})\n")
    return 0


def _cmd_serve(_args: argparse.Namespace) -> int:
    from vice_core.rpc import RpcServer

    return RpcServer().serve_stdio()


def _cmd_mcp(args: argparse.Namespace) -> int:
    from vice_core.mcp_server import clear_trust_exec_env

    root = args.workspace_root or os.getcwd()
    if not os.path.isdir(root):
        print(f"vice mcp: --workspace-root is not a directory: {root}", file=sys.stderr)
        return 2
    clear_trust_exec_env()
    allow_plugins = bool(getattr(args, "allow_plugins", False))
    if McpServer is not None:
        return int(McpServer(workspace_root=root, allow_plugins=allow_plugins).serve_stdio())
    from vice_core.mcp_server import McpServer as ServerCls

    return int(ServerCls(workspace_root=root, allow_plugins=allow_plugins).serve_stdio())


def _cmd_explain(args: argparse.Namespace) -> int:
    from vice_core.opcodes import explain_opcode

    info = explain_opcode(args.mnemonic, arch=args.arch, compiler_id=args.compiler)
    if info is None:
        if args.format == "json":
            sys.stdout.write(json.dumps({"found": False, "query": args.mnemonic}) + "\n")
        else:
            print(f"vice explain: unknown opcode: {args.mnemonic!r}", file=sys.stderr)
        return 1
    if args.format == "json":
        indent = 2 if args.pretty else None
        payload = {"found": True, **info.to_dict(), "lines": info.format_lines()}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")
    else:
        sys.stdout.write("\n".join(info.format_lines()) + "\n")
    return 0


def _cmd_passes(args: argparse.Namespace) -> int:
    from vice_core.opt_pipeline import run_opt_pipeline

    loaded = _read_source_input(args.file, label="vice passes", stdin_source_path=args.source_path)
    if loaded is None:
        return 2
    source_text, source_path = loaded
    extra_args = _parse_extra_args(args.args)

    result = run_opt_pipeline(
        source_text=source_text,
        source_path=source_path,
        filetype=args.filetype,
        extra_args=extra_args,
        changed_only=not args.all,
        strip_metadata=not args.keep_metadata,
        demangle=not args.no_demangle,
        max_passes=args.max_passes,
        timeout_ms=args.timeout_ms,
    )

    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(result.to_dict(), ensure_ascii=False, indent=indent) + "\n")
        return 0 if result.ok else 1

    if not result.ok:
        print(result.error or "Failed to capture LLVM optimization passes", file=sys.stderr)
        return 1

    header = (
        f"LLVM Optimization Pipeline ({len(result.passes)}/{result.total_raw_passes} passes, "
        f"args: {' '.join(result.args)}, {result.compile_ms} ms)"
    )
    sys.stdout.write(header + "\n")
    for p in result.passes:
        delta = f"+{p.added}/-{p.removed}/~{p.modified}" if p.index > 1 else "initial"
        sys.stdout.write(f"  {p.index:>3}. [{delta:<12}] {p.name} ({p.scope})\n")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    from vice_core.codegen_diff import (
        compare_code_versions,
        format_markdown_report,
        format_text_report,
    )
    from vice_core.git_source import GitSourceError, read_file_at_git_ref

    left_path = Path(args.left)
    if args.git:
        if not left_path.is_file():
            print(f"vice diff: file not found: {left_path}", file=sys.stderr)
            return 2
        try:
            left_code, left_label = read_file_at_git_ref(left_path, args.git)
        except GitSourceError as exc:
            print(f"vice diff --git: {exc}", file=sys.stderr)
            return 2
        right_path = Path(args.right) if args.right else left_path
        if not right_path.is_file():
            print(f"vice diff: candidate file not found: {right_path}", file=sys.stderr)
            return 2
        right_code = right_path.read_text(encoding="utf-8")
        right_label = right_path.name
    else:
        if not args.right:
            print(
                "vice diff: provide two files <left> <right>, or use --git <ref> <file>",
                file=sys.stderr,
            )
            return 2
        right_path = Path(args.right)
        if not left_path.is_file():
            print(f"vice diff: baseline file not found: {left_path}", file=sys.stderr)
            return 2
        if not right_path.is_file():
            print(f"vice diff: candidate file not found: {right_path}", file=sys.stderr)
            return 2
        left_code = left_path.read_text(encoding="utf-8")
        left_label = left_path.name
        right_code = right_path.read_text(encoding="utf-8")
        right_label = right_path.name

    extra_args = _parse_extra_args(args.args)

    mca_args: list[str] = []
    if args.mcpu:
        mca_args.append(f"-mcpu={args.mcpu}")

    result = compare_code_versions(
        left_code=left_code,
        right_code=right_code,
        left_label=left_label,
        right_label=right_label,
        left_source_path=str(left_path),
        right_source_path=str(right_path),
        compiler_id=args.compiler,
        extra_args=extra_args,
        filetype=args.filetype,
        syntax=cast("SyntaxFlavor", args.syntax),
        demangle=not args.no_demangle,
        include_mca=bool(args.mca),
        mca_args=mca_args,
        fail_on_regression_pct=args.fail_on_regression,
        timeout_ms=args.timeout_ms,
    )

    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(result.to_dict(), ensure_ascii=False, indent=indent) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(format_markdown_report(result))
    else:
        stream = sys.stdout if result.ok else sys.stderr
        stream.write(format_text_report(result))

    if not result.ok or result.regressed:
        return 1
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    from vice_core.binary_inspect import (
        BinaryInspectError,
        disassemble_binary_symbol,
        list_binary_symbols,
    )

    try:
        if args.symbol:
            res = disassemble_binary_symbol(
                args.binary,
                args.symbol,
                syntax=args.syntax,
                demangle=not args.no_demangle,
                max_lines=args.max_lines,
                timeout_ms=args.timeout_ms,
                workspace_root=args.workspace_root,
                debug_lines=not args.no_debug_lines,
            )
        else:
            res = list_binary_symbols(
                args.binary,
                demangle=not args.no_demangle,
                timeout_ms=args.timeout_ms,
            )
    except BinaryInspectError as exc:
        print(f"vice inspect: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(res.to_dict(), ensure_ascii=False, indent=indent) + "\n")
        return 0 if res.ok else 1

    if not res.ok:
        print(f"vice inspect: {res.error}", file=sys.stderr)
        return 1

    if res.mode == "symbols":
        for sym in res.symbols:
            size_s = f"{sym.size:6d}B" if sym.size is not None else "      -"
            sys.stdout.write(f"{sym.address}  {size_s}  {sym.demangled}\n")
    else:
        for ln in res.lines:
            sys.stdout.write(ln.text + "\n")
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    from vice_core.binary_inspect import BinaryInspectError, disassemble_binary_symbol
    from vice_core.profile import (
        ProfileSecurityError,
        format_profile_markdown,
        format_profile_text,
        load_profile_file,
        map_profile_samples,
    )

    ws_root = Path(args.workspace_root).resolve() if args.workspace_root else Path.cwd().resolve()
    try:
        parsed = load_profile_file(args.profile_file, workspace_root=ws_root, fmt=args.input_format)
    except (ProfileSecurityError, ValueError) as exc:
        print(f"vice profile: {exc}", file=sys.stderr)
        return 2

    from vice_core.schema import AsmLine

    asm_lines: tuple[AsmLine, ...] = ()
    files: tuple[str, ...] = ()
    if args.binary:
        bin_path = Path(args.binary)
        if not bin_path.is_absolute():
            bin_path = ws_root / bin_path
        try:
            bin_resolved = bin_path.resolve()
            bin_resolved.relative_to(ws_root)
        except ValueError:
            print("vice profile: binary path escapes workspace root", file=sys.stderr)
            return 2
        try:
            dis = disassemble_binary_symbol(
                bin_resolved,
                args.symbol or "*",
                workspace_root=ws_root,
                confine_root=ws_root,
            )
            if dis.ok:
                asm_lines = dis.lines
                files = dis.files
        except BinaryInspectError as exc:
            print(f"vice profile: {exc}", file=sys.stderr)
            return 2

    report = map_profile_samples(
        parsed,
        asm_lines=asm_lines,
        files=files,
        symbol_filter=args.symbol,
        top_n=max(1, min(args.top, 200)),
    )
    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(report.to_dict(), ensure_ascii=False, indent=indent) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(format_profile_markdown(report))
    else:
        sys.stdout.write(format_profile_text(report))
    return 0 if report.ok else 1


def _cmd_size(args: argparse.Namespace) -> int:
    from vice_core.binary_size import (
        BinarySizeError,
        analyze_binary_size,
        diff_binary_sizes,
        format_size_diff_markdown,
        format_size_markdown,
        format_size_text,
    )

    ws_root = Path(args.workspace_root).resolve() if args.workspace_root else None
    try:
        base = analyze_binary_size(
            args.binary,
            workspace_root=ws_root,
            demangle=not args.no_demangle,
            alloc_only=args.alloc_only,
            timeout_ms=args.timeout_ms,
        )
        cand = (
            analyze_binary_size(
                args.diff,
                workspace_root=ws_root,
                demangle=not args.no_demangle,
                alloc_only=args.alloc_only,
                timeout_ms=args.timeout_ms,
            )
            if args.diff
            else None
        )
    except BinarySizeError as exc:
        print(f"vice size: {exc}", file=sys.stderr)
        return 2

    if cand is not None:
        diff = diff_binary_sizes(base, cand, fail_on_growth_pct=args.fail_on_growth)
        if args.format == "json":
            indent = 2 if args.pretty else None
            sys.stdout.write(json.dumps(diff.to_dict(), ensure_ascii=False, indent=indent) + "\n")
        else:
            sys.stdout.write(format_size_diff_markdown(diff))
        if not diff.ok or diff.regressed:
            return 1
        return 0

    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(base.to_dict(), ensure_ascii=False, indent=indent) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(format_size_markdown(base))
    else:
        sys.stdout.write(format_size_text(base))
    return 0 if base.ok else 1


def _cmd_ci_check(args: argparse.Namespace) -> int:
    from vice_core.ci_manifest import (
        CiManifestError,
        format_ci_markdown,
        run_ci_manifest,
    )
    from vice_core.config import SecurityBoundaryError
    from vice_core.git_source import GitSourceError

    ws_root = Path(args.workspace_root).resolve()
    try:
        res = run_ci_manifest(
            args.manifest,
            workspace_root=ws_root,
            base_ref_override=args.base_ref,
        )
    except (CiManifestError, SecurityBoundaryError, GitSourceError) as exc:
        print(f"vice ci-check: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        indent = 2 if args.pretty else None
        rendered = json.dumps(res.to_dict(), ensure_ascii=False, indent=indent) + "\n"
    else:
        rendered = format_ci_markdown(res)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return res.exit_code


def _cmd_cost(args: argparse.Namespace) -> int:
    from vice_core.parsers.llvm_mca import McaInstructionMetric, parse_llvm_mca_metrics
    from vice_core.schema import CompileRequest
    from vice_core.source_cost import (
        compute_source_cost,
        format_source_cost_markdown,
        format_source_cost_text,
    )

    loaded = _read_source_input(args.file, label="vice cost")
    if loaded is None:
        return 2
    source_text, source_path = loaded
    extra_args = _parse_extra_args(args.args)
    compile_fn = _get_compile_source()

    req = CompileRequest(
        source_text=source_text,
        source_path=source_path,
        filetype=args.lang,
        compiler_id=args.compiler,
        extra_args=tuple(extra_args),
        syntax=cast("SyntaxFlavor", args.syntax),
        demangle=not args.no_demangle,
        timeout_ms=args.timeout_ms,
    )
    res = compile_fn(req)
    mca_metrics: tuple[McaInstructionMetric, ...] = ()
    if args.mca and res.ok:
        mca_req = CompileRequest(
            source_text=source_text,
            source_path=source_path,
            filetype=args.lang,
            compiler_id="llvm-mca",
            extra_args=tuple(extra_args),
            syntax=cast("SyntaxFlavor", args.syntax),
            demangle=not args.no_demangle,
            timeout_ms=args.timeout_ms,
        )
        mca_res = compile_fn(mca_req)
        if mca_res.ok:
            mca_metrics = parse_llvm_mca_metrics("\n".join(ln.text for ln in mca_res.lines))
        else:
            print(
                f"vice cost: llvm-mca unavailable ({mca_res.error_kind or 'error'}), "
                "continuing without cycle counts",
                file=sys.stderr,
            )

    report = compute_source_cost(res, mca_metrics=mca_metrics, file_id=args.file_id)
    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(report.to_dict(), ensure_ascii=False, indent=indent) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(format_source_cost_markdown(report) + "\n")
    else:
        sys.stdout.write(format_source_cost_text(report) + "\n")
    return 0 if report.ok else 1


def _cmd_matrix(args: argparse.Namespace) -> int:
    from vice_core.config import load_user_matrix_presets
    from vice_core.matrix import (
        MAX_MATRIX_ENTRIES,
        MatrixEntrySpec,
        discover_versioned_toolchains,
        format_matrix_markdown,
        format_matrix_text,
        register_discovered_toolchains,
        run_compiler_matrix,
        select_default_matrix_compilers,
    )

    loaded = _read_source_input(args.file, label="vice matrix")
    if loaded is None:
        return 2
    source_text, source_path = loaded
    extra_args = _parse_extra_args(args.args)

    reg = _get_registry_cls()()
    if args.discover:
        register_discovered_toolchains(reg, discover_versioned_toolchains())

    compiler_ids: list[str] = []
    if args.preset:
        import tomllib

        try:
            presets = {p.name: p for p in load_user_matrix_presets()}
        except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
            print(f"vice matrix: invalid compilers.toml: {exc}", file=sys.stderr)
            return 2
        preset = presets.get(args.preset)
        if preset is None:
            print(f"vice matrix: unknown preset {args.preset!r}", file=sys.stderr)
            return 2
        compiler_ids = list(preset.compilers)
        if not extra_args:
            extra_args = list(preset.extra_args)
    elif args.compilers:
        compiler_ids = [c.strip() for c in args.compilers.split(",") if c.strip()]
    else:
        compiler_ids = select_default_matrix_compilers(
            reg,
            filetype=args.lang,
            source_path=source_path,
        )

    if len(compiler_ids) > MAX_MATRIX_ENTRIES:
        print(
            f"vice matrix: too many compilers ({len(compiler_ids)} > {MAX_MATRIX_ENTRIES})",
            file=sys.stderr,
        )
        return 2

    entries = [
        MatrixEntrySpec(compiler_id=cid, extra_args=tuple(extra_args)) for cid in compiler_ids
    ]
    report = run_compiler_matrix(
        source_text,
        entries,
        source_path=source_path,
        filetype=args.lang,
        syntax=cast("SyntaxFlavor", args.syntax),
        demangle=not args.no_demangle,
        include_mca=args.mca,
        timeout_ms=args.timeout_ms,
        registry=reg,
    )
    if args.format == "json":
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(report.to_dict(), ensure_ascii=False, indent=indent) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(format_matrix_markdown(report) + "\n")
    else:
        sys.stdout.write(format_matrix_text(report) + "\n")
    return 0 if report.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vice",
        description="Local-first Compiler Explorer engine for Vim and Neovim",
    )
    parser.add_argument("--version", action="version", version=f"vice-core {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p_compile = sub.add_parser("compile", help="Compile a file or stdin and output assembly/JSON")
    p_compile.add_argument("file", nargs="?", help="Source file path (or '-' for stdin)")
    p_compile.add_argument("--compiler", default="auto", help="Compiler ID (default: auto)")
    p_compile.add_argument(
        "--args",
        action="append",
        help="Extra compiler flags (may be repeated, e.g. --args='-O2 -std=c++20')",
    )
    p_compile.add_argument("--filetype", default=None, help="Override filetype (e.g. c, cpp)")
    p_compile.add_argument(
        "--source-path",
        default=None,
        help="Virtual source path when reading from stdin (used for relative #include)",
    )
    p_compile.add_argument(
        "--syntax",
        choices=("intel", "att", "auto"),
        default="intel",
        help="Assembly syntax flavor on x86/x86-64 (default: intel)",
    )
    p_compile.add_argument("--no-demangle", action="store_true", help="Disable symbol demangling")
    p_compile.add_argument("--keep-directives", action="store_true", help="Keep directives")
    p_compile.add_argument("--keep-comments", action="store_true", help="Keep comments")
    p_compile.add_argument("--keep-unused-labels", action="store_true", help="Keep unused labels")
    p_compile.add_argument("--timeout-ms", type=int, default=10_000, help="Compile timeout in ms")
    p_compile.add_argument(
        "--remarks",
        choices=("off", "missed", "passed", "analysis", "all"),
        default="off",
        help="Collect optimization remarks of this kind into the JSON 'remarks' field",
    )
    p_compile.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text)",
    )
    p_compile.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    p_compile.set_defaults(handler=_cmd_compile)

    p_list = sub.add_parser("list-compilers", help="List detected built-in and user compilers")
    p_list.add_argument("--format", choices=("text", "json"), default="text")
    p_list.add_argument("--pretty", action="store_true")
    p_list.set_defaults(handler=_cmd_list_compilers)

    p_trust = sub.add_parser("trust", help="Manage trusted workspace .vice.toml / compile_commands")
    p_trust.add_argument("path", nargs="?", help="Path to .vice.toml or compile_commands.json")
    p_trust.add_argument("--revoke", action="store_true", help="Revoke trust for path")
    p_trust.add_argument("--list", action="store_true", help="List trusted files")
    p_trust.add_argument("--format", choices=("text", "json"), default="text")
    p_trust.set_defaults(handler=_cmd_trust)

    p_serve = sub.add_parser("serve", help="Run persistent binary NDJSON JSON-RPC 2.0 stdio worker")
    p_serve.set_defaults(handler=_cmd_serve)

    p_mcp = sub.add_parser(
        "mcp", help="Run Model Context Protocol (MCP) stdio server for AI agents"
    )
    p_mcp.add_argument(
        "--workspace-root",
        default=None,
        metavar="DIR",
        help="Reject MCP source_path values outside DIR (default: current directory)",
    )
    p_mcp.add_argument(
        "--allow-plugins",
        action="store_true",
        default=False,
        help="Enable entry-point compiler plugins inside vice mcp (disabled by default)",
    )
    p_mcp.set_defaults(handler=_cmd_mcp)

    p_explain = sub.add_parser(
        "explain",
        help="Explain an x86-64, ARM64, PTX, AMDGPU, SPIR-V, RISC-V, Python, JVM, or WebAssembly opcode offline",
    )
    p_explain.add_argument("mnemonic", help="Opcode mnemonic or full assembly line")
    p_explain.add_argument(
        "--arch",
        default="auto",
        choices=(
            "auto",
            "x86-64",
            "arm64",
            "ptx",
            "amdgpu",
            "spirv",
            "riscv",
            "python",
            "jvm",
            "wasm",
        ),
        help="Target ISA/runtime hint (default: auto)",
    )
    p_explain.add_argument("--compiler", default=None, help="Optional vice compiler ID hint")
    p_explain.add_argument("--format", choices=("text", "json"), default="text")
    p_explain.add_argument("--pretty", action="store_true")
    p_explain.set_defaults(handler=_cmd_explain)

    p_passes = sub.add_parser(
        "passes", help="Inspect LLVM or MLIR optimization passes for C/C++ or .mlir"
    )
    p_passes.add_argument("file", nargs="?", help="Source file path (or '-' for stdin)")
    p_passes.add_argument(
        "--args",
        action="append",
        help="Extra Clang/mlir-opt flags (default: -O2 for C/C++, --canonicalize --cse for MLIR)",
    )
    p_passes.add_argument("--filetype", default=None, help="Override filetype (e.g. c, cpp, mlir)")
    p_passes.add_argument("--source-path", default=None, help="Virtual source path for stdin")
    p_passes.add_argument(
        "--all",
        action="store_true",
        help="Include no-op passes that did not modify the IR",
    )
    p_passes.add_argument("--keep-metadata", action="store_true", help="Keep LLVM metadata lines")
    p_passes.add_argument("--no-demangle", action="store_true", help="Disable symbol demangling")
    p_passes.add_argument(
        "--max-passes", type=int, default=200, help="Maximum passes to return (default: 200)"
    )
    p_passes.add_argument("--timeout-ms", type=int, default=15_000, help="Timeout in ms")
    p_passes.add_argument("--format", choices=("text", "json"), default="text")
    p_passes.add_argument("--pretty", action="store_true")
    p_passes.set_defaults(handler=_cmd_passes)

    p_diff = sub.add_parser(
        "diff", help="Compare compiled codegen of two files or against a Git ref (CI guard)"
    )
    p_diff.add_argument("left", help="Baseline source file path (or target file when using --git)")
    p_diff.add_argument(
        "right",
        nargs="?",
        default=None,
        help="Candidate source file path (optional when using --git <ref>)",
    )
    p_diff.add_argument(
        "--git",
        default=None,
        metavar="REF",
        help="Compare working file against its Git revision at REF (e.g. HEAD, HEAD~1, main)",
    )
    p_diff.add_argument("--compiler", default="auto", help="Compiler ID (default: auto)")
    p_diff.add_argument(
        "--args",
        action="append",
        help="Extra compiler flags (e.g. --args='-O2')",
    )
    p_diff.add_argument("--filetype", default=None, help="Override filetype (e.g. c, cpp, py)")
    p_diff.add_argument(
        "--syntax",
        choices=("intel", "att", "auto"),
        default="intel",
        help="Assembly syntax flavor on x86/x86-64 (default: intel)",
    )
    p_diff.add_argument("--no-demangle", action="store_true", help="Disable symbol demangling")
    p_diff.add_argument(
        "--mca",
        action="store_true",
        help="Also run llvm-mca on both versions to compare Block RThroughput & IPC",
    )
    p_diff.add_argument("--mcpu", default=None, help="Optional target CPU for --mca (e.g. skylake)")
    p_diff.add_argument(
        "--fail-on-regression",
        nargs="?",
        const=0.0,
        default=None,
        type=float,
        metavar="PCT",
        help="Exit non-zero if instruction count or MCA RThroughput grows by more than PCT%% (default: 0%%)",
    )
    p_diff.add_argument(
        "--format",
        choices=("text", "markdown", "json"),
        default="text",
        help="Output format (default: text)",
    )
    p_diff.add_argument("--pretty", action="store_true")
    p_diff.add_argument("--timeout-ms", type=int, default=15_000, help="Timeout in ms")
    p_diff.set_defaults(handler=_cmd_diff)

    p_inspect = sub.add_parser(
        "inspect",
        help="List symbols or disassemble a single symbol in a compiled binary (.o/.so/ELF)",
    )
    p_inspect.add_argument("binary", help="Path to compiled object file, shared library, or binary")
    p_inspect.add_argument(
        "symbol",
        nargs="?",
        default=None,
        help="Optional symbol name to disassemble (omit to list defined function symbols)",
    )
    p_inspect.add_argument(
        "--syntax",
        choices=("intel", "att", "auto"),
        default="intel",
        help="Assembly syntax flavor on x86/x86-64 (default: intel)",
    )
    p_inspect.add_argument("--no-demangle", action="store_true", help="Disable symbol demangling")
    p_inspect.add_argument(
        "--workspace-root",
        default=None,
        help="Prefer primary source files located inside this directory",
    )
    p_inspect.add_argument(
        "--no-debug-lines",
        action="store_true",
        help="Skip DWARF/PDB debug line-table enrichment",
    )
    p_inspect.add_argument(
        "--max-lines", type=int, default=10_000, help="Maximum disassembly lines (default: 10000)"
    )
    p_inspect.add_argument("--timeout-ms", type=int, default=15_000, help="Timeout in ms")
    p_inspect.add_argument("--format", choices=("text", "json"), default="text")
    p_inspect.add_argument("--pretty", action="store_true")
    p_inspect.set_defaults(handler=_cmd_inspect)

    p_cost = sub.add_parser(
        "cost",
        help="Aggregate instruction count, bytes, and optional llvm-mca cycles per source line",
    )
    p_cost.add_argument("file", nargs="?", help="Source file path (or '-' for stdin)")
    p_cost.add_argument("-c", "--compiler", default="auto", help="Compiler ID (default: auto)")
    p_cost.add_argument("--lang", default=None, help="Explicit source filetype override")
    p_cost.add_argument(
        "--args",
        action="append",
        help="Extra compiler flags (repeatable, e.g. --args '-O2 -march=native')",
    )
    p_cost.add_argument(
        "--syntax", choices=("intel", "att", "auto"), default="intel", help="x86 syntax flavor"
    )
    p_cost.add_argument("--no-demangle", action="store_true", help="Disable symbol demangling")
    p_cost.add_argument("--mca", action="store_true", help="Join llvm-mca per-instruction cycles")
    p_cost.add_argument(
        "--file-id", type=int, default=None, help="Filter output to a single file_id (0 = primary)"
    )
    p_cost.add_argument("--timeout-ms", type=int, default=15_000, help="Timeout in ms")
    p_cost.add_argument(
        "--format", choices=("text", "json", "markdown"), default="text", help="Output format"
    )
    p_cost.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    p_cost.set_defaults(handler=_cmd_cost)

    p_matrix = sub.add_parser(
        "matrix",
        help="Compile a source file across multiple compilers/versions in parallel",
    )
    p_matrix.add_argument("file", nargs="?", help="Source file path (or '-' for stdin)")
    p_matrix.add_argument(
        "--compilers", default=None, help="Comma-separated compiler IDs (e.g. gcc,clang)"
    )
    p_matrix.add_argument(
        "--preset", default=None, help="Named [[matrix]] preset from user compilers.toml"
    )
    p_matrix.add_argument(
        "--discover", action="store_true", help="Scan PATH/LLVM/Homebrew/vswhere for versions"
    )
    p_matrix.add_argument("--lang", default=None, help="Explicit source filetype override")
    p_matrix.add_argument(
        "--args", action="append", help="Extra compiler flags (repeatable, e.g. --args '-O3')"
    )
    p_matrix.add_argument("--syntax", choices=("intel", "att", "auto"), default="intel")
    p_matrix.add_argument("--no-demangle", action="store_true")
    p_matrix.add_argument("--mca", action="store_true", help="Include llvm-mca RThroughput")
    p_matrix.add_argument("--timeout-ms", type=int, default=15_000)
    p_matrix.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p_matrix.add_argument("--pretty", action="store_true")
    p_matrix.set_defaults(handler=_cmd_matrix)

    p_profile = sub.add_parser(
        "profile",
        help="Map read-only perf script/annotate or CSV samples onto asm/source lines",
    )
    p_profile.add_argument("profile_file", help="Path to profile file inside workspace root")
    p_profile.add_argument("--binary", default=None, help="Optional binary inside workspace root")
    p_profile.add_argument("--symbol", default=None, help="Optional symbol filter")
    p_profile.add_argument(
        "--workspace-root", default=None, help="Workspace root directory (default: cwd)"
    )
    p_profile.add_argument(
        "--input-format",
        choices=("auto", "perf_script", "perf_annotate", "csv"),
        default="auto",
    )
    p_profile.add_argument("--top", type=int, default=25, help="Maximum hotspots (default: 25)")
    p_profile.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p_profile.add_argument("--pretty", action="store_true")
    p_profile.set_defaults(handler=_cmd_profile)

    p_size = sub.add_parser(
        "size",
        help="Binary section/symbol/template size attribution with optional --diff gate",
    )
    p_size.add_argument("binary", help="Path to compiled binary or object file")
    p_size.add_argument("--diff", default=None, help="Candidate binary to diff against baseline")
    p_size.add_argument(
        "--fail-on-growth",
        type=float,
        default=None,
        help="Exit 1 if total byte growth exceeds this percentage",
    )
    p_size.add_argument("--workspace-root", default=None, help="Optional confinement root")
    p_size.add_argument("--alloc-only", action="store_true", help="Include allocatable sections")
    p_size.add_argument("--no-demangle", action="store_true")
    p_size.add_argument("--timeout-ms", type=int, default=15_000)
    p_size.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p_size.add_argument("--pretty", action="store_true")
    p_size.set_defaults(handler=_cmd_size)

    p_ci = sub.add_parser(
        "ci-check",
        help="Validate and run .vice-ci.toml codegen diff & binary size guards for CI/PRs",
    )
    p_ci.add_argument("--manifest", default=".vice-ci.toml", help="Path to .vice-ci.toml manifest")
    p_ci.add_argument("--base-ref", default=None, help="Override base Git ref from manifest")
    p_ci.add_argument("--workspace-root", default=".", help="Workspace confinement root")
    p_ci.add_argument("--format", choices=("markdown", "json"), default="markdown")
    p_ci.add_argument("--output", default=None, help="Optional file path to write formatted report")
    p_ci.add_argument("--pretty", action="store_true")
    p_ci.set_defaults(handler=_cmd_ci_check)

    return parser


def _normalize_cli_argv(argv: Sequence[str]) -> list[str]:
    """Allow ``--args -O2`` without argparse treating ``-O2`` as an unknown flag."""
    normalized: list[str] = []
    idx = 0
    n = len(argv)
    while idx < n:
        tok = argv[idx]
        if tok == "--args" and idx + 1 < n:
            normalized.append(f"--args={argv[idx + 1]}")
            idx += 2
            continue
        normalized.append(tok)
        idx += 1
    return normalized


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(_normalize_cli_argv(raw_argv))
    handler = args.handler
    return int(handler(args))


if __name__ == "__main__":
    sys.exit(main())
