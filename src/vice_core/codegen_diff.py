"""Codegen metrics extraction, before/after comparison, and CI regression guard.

Computes instruction, branch, call, SIMD, and memory-op counts from Schema v1
:class:`CompilationResult` outputs, pairs them with label-normalized
:func:`semantic_diff`, optionally includes ``llvm-mca`` throughput metrics,
and formats clean terminal or GitHub PR Markdown reports.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from vice_core._md import md_code
from vice_core.adapters.base import CompilerAdapter
from vice_core.config import WorkspaceTrustStore
from vice_core.diff import SemanticDiffResult, semantic_diff
from vice_core.flag_policy import FlagPolicy
from vice_core.opcodes import extract_mnemonic_from_line
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompilationResult, CompileRequest, SyntaxFlavor

_MCA_KV_RE = re.compile(r"^\s*([A-Za-z0-9 /]+):\s*([0-9]+(?:\.[0-9]+)?)\s*$")
_X86_SIMD_REG_RE = re.compile(r"\b(?:xmm|ymm|zmm)\d+\b", re.IGNORECASE)
_MEM_OPERAND_RE = re.compile(r"\[[^\]]+\]")

_BRANCH_PREFIXES: tuple[str, ...] = (
    "j",  # x86 jmp, je, jne, jg, jl, jge, jle, ja, jb, ...
    "b.",  # ARM64 b.eq, b.ne, ...
    "cbz",
    "cbnz",
    "tbz",
    "tbnz",
    "if",  # JVM if_icmp*, ifeq, ..., WASM if
    "br",  # WASM br, br_if, br_table
)
_BRANCH_EXACT: frozenset[str] = frozenset(
    {
        "b",
        "goto",
        "goto_w",
        "jsr",
        "for_iter",
        "jump_backward",
        "jump_forward",
        "pop_jump_if_false",
        "pop_jump_if_true",
        "pop_jump_if_none",
        "pop_jump_if_not_none",
    }
)
_CALL_EXACT: frozenset[str] = frozenset(
    {
        "call",
        "callq",
        "bl",
        "blr",
        "invokespecial",
        "invokevirtual",
        "invokestatic",
        "invokeinterface",
        "invokedynamic",
        "call_indirect",
    }
)
_SIMD_MNEMONIC_PREFIXES: tuple[str, ...] = (
    "vmov",
    "vadd",
    "vsub",
    "vmul",
    "vdiv",
    "vfmadd",
    "vfmsub",
    "vpadd",
    "vpsub",
    "vpmul",
    "vpxor",
    "vxor",
    "movaps",
    "movups",
    "movdqa",
    "movdqu",
    "addps",
    "addpd",
    "subps",
    "subpd",
    "mulps",
    "mulpd",
    "divps",
    "divpd",
    "pxor",
    "xorps",
    "xorpd",
    "padd",
    "psub",
    "pmul",
)
_MEM_MNEMONICS: frozenset[str] = frozenset(
    {
        "ldr",
        "str",
        "ldp",
        "stp",
        "ldrb",
        "strb",
        "ldrh",
        "strh",
        "i32.load",
        "i64.load",
        "f32.load",
        "f64.load",
        "i32.store",
        "i64.store",
        "f32.store",
        "f64.store",
        "load",
        "store",
    }
)


@dataclass(frozen=True)
class McaMetrics:
    """Summary throughput and cycle metrics parsed from an ``llvm-mca`` report."""

    iterations: int | None = None
    total_cycles: int | None = None
    total_uops: int | None = None
    uops_per_cycle: float | None = None
    ipc: float | None = None
    block_rthroughput: float | None = None

    def to_dict(self) -> dict[str, int | float | None]:
        return {
            "iterations": self.iterations,
            "total_cycles": self.total_cycles,
            "total_uops": self.total_uops,
            "uops_per_cycle": self.uops_per_cycle,
            "ipc": self.ipc,
            "block_rthroughput": self.block_rthroughput,
        }


@dataclass(frozen=True)
class CodegenMetrics:
    """Instruction-level metrics extracted from a compiled output."""

    instruction_count: int
    branch_count: int
    call_count: int
    simd_count: int
    memory_op_count: int
    label_count: int
    mca: McaMetrics | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "instruction_count": self.instruction_count,
            "branch_count": self.branch_count,
            "call_count": self.call_count,
            "simd_count": self.simd_count,
            "memory_op_count": self.memory_op_count,
            "label_count": self.label_count,
        }
        if self.mca is not None:
            payload["mca"] = self.mca.to_dict()
        return payload


@dataclass(frozen=True)
class CodegenDiffResult:
    """Structured comparison between a baseline and candidate implementation."""

    ok: bool
    left_label: str
    right_label: str
    compiler: str
    args: tuple[str, ...]
    left_metrics: CodegenMetrics | None = None
    right_metrics: CodegenMetrics | None = None
    diff: SemanticDiffResult | None = None
    instruction_delta: int = 0
    instruction_delta_pct: float = 0.0
    branch_delta: int = 0
    call_delta: int = 0
    simd_delta: int = 0
    rthroughput_delta: float | None = None
    rthroughput_delta_pct: float | None = None
    regressed: bool = False
    regression_reasons: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "left_label": self.left_label,
            "right_label": self.right_label,
            "compiler": self.compiler,
            "args": list(self.args),
            "left_metrics": self.left_metrics.to_dict() if self.left_metrics else None,
            "right_metrics": self.right_metrics.to_dict() if self.right_metrics else None,
            "diff": self.diff.to_dict() if self.diff else None,
            "deltas": {
                "instructions": self.instruction_delta,
                "instructions_pct": round(self.instruction_delta_pct, 2),
                "branches": self.branch_delta,
                "calls": self.call_delta,
                "simd": self.simd_delta,
                "block_rthroughput": (
                    round(self.rthroughput_delta, 4) if self.rthroughput_delta is not None else None
                ),
                "block_rthroughput_pct": (
                    round(self.rthroughput_delta_pct, 2)
                    if self.rthroughput_delta_pct is not None
                    else None
                ),
            },
            "regressed": self.regressed,
            "regression_reasons": list(self.regression_reasons),
            "error": self.error,
        }


def extract_mca_metrics(lines: Sequence[str]) -> McaMetrics:
    """Extract summary fields (Cycles, IPC, Block RThroughput) from ``llvm-mca`` lines."""
    iterations: int | None = None
    total_cycles: int | None = None
    total_uops: int | None = None
    uops_per_cycle: float | None = None
    ipc: float | None = None
    block_rthroughput: float | None = None

    for line in lines:
        m = _MCA_KV_RE.match(line)
        if m is None:
            continue
        key = m.group(1).strip().lower()
        val_str = m.group(2)
        if key == "iterations":
            iterations = int(float(val_str))
        elif key == "total cycles":
            total_cycles = int(float(val_str))
        elif key == "total uops":
            total_uops = int(float(val_str))
        elif key == "uops per cycle":
            uops_per_cycle = float(val_str)
        elif key == "ipc":
            ipc = float(val_str)
        elif key == "block rthroughput":
            block_rthroughput = float(val_str)

    return McaMetrics(
        iterations=iterations,
        total_cycles=total_cycles,
        total_uops=total_uops,
        uops_per_cycle=uops_per_cycle,
        ipc=ipc,
        block_rthroughput=block_rthroughput,
    )


def _is_branch(mnem_lower: str) -> bool:
    if mnem_lower in _BRANCH_EXACT or "jump" in mnem_lower:
        return True
    return mnem_lower.startswith(_BRANCH_PREFIXES)


def _is_call(mnem_lower: str) -> bool:
    return mnem_lower in _CALL_EXACT or mnem_lower.startswith("call_")


def _is_simd(mnem_lower: str, full_line: str) -> bool:
    if _X86_SIMD_REG_RE.search(full_line):
        return True
    return mnem_lower.startswith(_SIMD_MNEMONIC_PREFIXES)


def _is_mem_op(mnem_lower: str, full_line: str) -> bool:
    if mnem_lower in _MEM_MNEMONICS:
        return True
    if mnem_lower == "lea":
        return False
    return bool(_MEM_OPERAND_RE.search(full_line))


def extract_codegen_metrics(
    result: CompilationResult,
    *,
    mca: McaMetrics | None = None,
) -> CodegenMetrics:
    """Compute instruction, branch, call, SIMD, and memory counts for a compile result."""
    insns = 0
    branches = 0
    calls = 0
    simd = 0
    mem_ops = 0
    labels = 0

    for line in result.lines:
        if line.kind == "label":
            labels += 1
            continue
        if line.kind != "instruction":
            continue
        insns += 1
        mnem = extract_mnemonic_from_line(line.text)
        if not mnem:
            continue
        low = mnem.lower()
        if _is_branch(low):
            branches += 1
        if _is_call(low):
            calls += 1
        if _is_simd(low, line.text):
            simd += 1
        if _is_mem_op(low, line.text):
            mem_ops += 1

    return CodegenMetrics(
        instruction_count=insns,
        branch_count=branches,
        call_count=calls,
        simd_count=simd,
        memory_op_count=mem_ops,
        label_count=labels,
        mca=mca,
    )


def _pct_delta(before: float, after: float) -> float:
    if before == 0:
        return 0.0 if after == 0 else 100.0
    return ((after - before) / before) * 100.0


def _compile_error_summary(label: str, res: CompilationResult) -> str:
    if res.diagnostics:
        first = res.diagnostics[0]
        return f"{label} compilation failed: {first.message}"
    detail = (res.raw_stderr or "").strip().splitlines()
    preview = detail[0] if detail else (res.error_kind or "compile_error")
    return f"{label} compilation failed: {preview}"


def compare_code_versions(
    *,
    left_code: str,
    right_code: str,
    left_label: str = "baseline",
    right_label: str = "candidate",
    left_source_path: str | None = None,
    right_source_path: str | None = None,
    compiler_id: str = "auto",
    extra_args: Sequence[str] = (),
    filetype: str | None = None,
    syntax: SyntaxFlavor = "intel",
    demangle: bool = True,
    include_mca: bool = False,
    mca_args: Sequence[str] = (),
    fail_on_regression_pct: float | None = None,
    timeout_ms: int = 15_000,
    registry: CompilerRegistry | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    validate_extra_args: Callable[[tuple[str, ...], FlagPolicy | None], None] | None = None,
    validate_adapter: Callable[[CompilerAdapter], None] | None = None,
) -> CodegenDiffResult:
    """Compile two versions of code, compute semantic diff & metrics, and check regressions.

    ``validate_adapter`` and ``validate_extra_args`` are forwarded to
    :func:`compile_source` (untrusted caller adapter/flag policies).
    """
    reg = registry or CompilerRegistry()
    store = trust_store or WorkspaceTrustStore()
    args_tuple = tuple(extra_args)

    left_req = CompileRequest(
        source_text=left_code,
        source_path=left_source_path,
        filetype=filetype,
        compiler_id=compiler_id,
        extra_args=args_tuple,
        syntax=syntax,
        demangle=demangle,
        timeout_ms=timeout_ms,
    )
    right_req = CompileRequest(
        source_text=right_code,
        source_path=right_source_path,
        filetype=filetype,
        compiler_id=compiler_id,
        extra_args=args_tuple,
        syntax=syntax,
        demangle=demangle,
        timeout_ms=timeout_ms,
    )

    left_res = compile_source(
        left_req,
        registry=reg,
        trust_store=store,
        validate_extra_args=validate_extra_args,
        validate_adapter=validate_adapter,
    )
    if not left_res.ok:
        return CodegenDiffResult(
            ok=False,
            left_label=left_label,
            right_label=right_label,
            compiler=left_res.compiler.id or compiler_id,
            args=args_tuple,
            error=_compile_error_summary(left_label, left_res),
        )

    right_res = compile_source(
        right_req,
        registry=reg,
        trust_store=store,
        validate_extra_args=validate_extra_args,
        validate_adapter=validate_adapter,
    )
    if not right_res.ok:
        return CodegenDiffResult(
            ok=False,
            left_label=left_label,
            right_label=right_label,
            compiler=right_res.compiler.id or compiler_id,
            args=args_tuple,
            error=_compile_error_summary(right_label, right_res),
        )

    left_mca: McaMetrics | None = None
    right_mca: McaMetrics | None = None
    if include_mca:
        combined_mca = [*args_tuple, *mca_args]
        mca_left_res = compile_source(
            CompileRequest(
                source_text=left_code,
                source_path=left_source_path,
                filetype=filetype,
                compiler_id="llvm-mca",
                extra_args=tuple(combined_mca),
                syntax=syntax,
                demangle=demangle,
                timeout_ms=timeout_ms,
            ),
            registry=reg,
            trust_store=store,
            validate_extra_args=validate_extra_args,
            validate_adapter=validate_adapter,
        )
        mca_right_res = compile_source(
            CompileRequest(
                source_text=right_code,
                source_path=right_source_path,
                filetype=filetype,
                compiler_id="llvm-mca",
                extra_args=tuple(combined_mca),
                syntax=syntax,
                demangle=demangle,
                timeout_ms=timeout_ms,
            ),
            registry=reg,
            trust_store=store,
            validate_extra_args=validate_extra_args,
            validate_adapter=validate_adapter,
        )
        if mca_left_res.ok:
            left_mca = extract_mca_metrics([ln.text for ln in mca_left_res.lines])
        if mca_right_res.ok:
            right_mca = extract_mca_metrics([ln.text for ln in mca_right_res.lines])

    left_metrics = extract_codegen_metrics(left_res, mca=left_mca)
    right_metrics = extract_codegen_metrics(right_res, mca=right_mca)

    diff = semantic_diff(
        [ln.text for ln in left_res.lines],
        [ln.text for ln in right_res.lines],
    )

    insn_delta = right_metrics.instruction_count - left_metrics.instruction_count
    insn_pct = _pct_delta(left_metrics.instruction_count, right_metrics.instruction_count)
    branch_delta = right_metrics.branch_count - left_metrics.branch_count
    call_delta = right_metrics.call_count - left_metrics.call_count
    simd_delta = right_metrics.simd_count - left_metrics.simd_count

    rt_delta: float | None = None
    rt_pct: float | None = None
    if (
        left_mca is not None
        and right_mca is not None
        and left_mca.block_rthroughput is not None
        and right_mca.block_rthroughput is not None
    ):
        rt_delta = right_mca.block_rthroughput - left_mca.block_rthroughput
        rt_pct = _pct_delta(left_mca.block_rthroughput, right_mca.block_rthroughput)

    reasons: list[str] = []
    if fail_on_regression_pct is not None:
        thresh = max(0.0, fail_on_regression_pct)
        if insn_delta > 0 and insn_pct > thresh:
            reasons.append(
                f"Instruction count increased by +{insn_delta} (+{insn_pct:.1f}%, limit {thresh:.1f}%)"
            )
        if rt_delta is not None and rt_pct is not None and rt_delta > 0 and rt_pct > thresh:
            reasons.append(
                f"Block RThroughput regressed by +{rt_delta:.2f} (+{rt_pct:.1f}%, limit {thresh:.1f}%)"
            )

    return CodegenDiffResult(
        ok=True,
        left_label=left_label,
        right_label=right_label,
        compiler=right_res.compiler.id or compiler_id,
        args=args_tuple,
        left_metrics=left_metrics,
        right_metrics=right_metrics,
        diff=diff,
        instruction_delta=insn_delta,
        instruction_delta_pct=insn_pct,
        branch_delta=branch_delta,
        call_delta=call_delta,
        simd_delta=simd_delta,
        rthroughput_delta=rt_delta,
        rthroughput_delta_pct=rt_pct,
        regressed=bool(reasons),
        regression_reasons=tuple(reasons),
    )


def _fmt_signed_int(val: int) -> str:
    if val > 0:
        return f"+{val}"
    return str(val)


def format_markdown_report(res: CodegenDiffResult) -> str:
    """Render a clean GitHub PR-ready Markdown summary table for ``vice diff``."""
    if not res.ok or res.left_metrics is None or res.right_metrics is None:
        return f"### vice Codegen Diff: ERROR\n\n{md_code(res.error or 'Unknown error')}\n"

    status = "REGRESSION DETECTED" if res.regressed else "PASS"
    flags_str = " ".join(res.args) if res.args else "(default)"
    lines = [
        f"### vice Codegen Diff — {md_code(res.compiler)} {md_code(flags_str)} ({status})",
        "",
        f"| Metric | {md_code(res.left_label)} | {md_code(res.right_label)} | Delta |",
        "|---|---:|---:|---:|",
        f"| Instructions | {res.left_metrics.instruction_count} | {res.right_metrics.instruction_count} | {_fmt_signed_int(res.instruction_delta)} ({res.instruction_delta_pct:+.1f}%) |",
        f"| Branches | {res.left_metrics.branch_count} | {res.right_metrics.branch_count} | {_fmt_signed_int(res.branch_delta)} |",
        f"| Calls | {res.left_metrics.call_count} | {res.right_metrics.call_count} | {_fmt_signed_int(res.call_delta)} |",
        f"| SIMD ops | {res.left_metrics.simd_count} | {res.right_metrics.simd_count} | {_fmt_signed_int(res.simd_delta)} |",
        f"| Memory ops | {res.left_metrics.memory_op_count} | {res.right_metrics.memory_op_count} | {_fmt_signed_int(res.right_metrics.memory_op_count - res.left_metrics.memory_op_count)} |",
    ]
    if (
        res.left_metrics.mca is not None
        and res.right_metrics.mca is not None
        and res.left_metrics.mca.block_rthroughput is not None
        and res.right_metrics.mca.block_rthroughput is not None
        and res.rthroughput_delta is not None
        and res.rthroughput_delta_pct is not None
    ):
        lines.append(
            f"| MCA Block RThroughput | {res.left_metrics.mca.block_rthroughput:.2f} | {res.right_metrics.mca.block_rthroughput:.2f} | {res.rthroughput_delta:+.2f} ({res.rthroughput_delta_pct:+.1f}%) |"
        )
        if res.left_metrics.mca.ipc is not None and res.right_metrics.mca.ipc is not None:
            ipc_delta = res.right_metrics.mca.ipc - res.left_metrics.mca.ipc
            lines.append(
                f"| MCA IPC | {res.left_metrics.mca.ipc:.2f} | {res.right_metrics.mca.ipc:.2f} | {ipc_delta:+.2f} |"
            )

    if res.diff is not None:
        s = res.diff.summary
        lines.append("")
        lines.append(
            f"Semantic diff: `{s.equal}` equal, `+{s.added}` added, `-{s.removed}` removed, `~{s.changed}` changed."
        )

    if res.regression_reasons:
        lines.append("")
        lines.append("**Regression checks failed:**")
        for reason in res.regression_reasons:
            lines.append(f"- {md_code(reason)}")

    return "\n".join(lines) + "\n"


def format_text_report(res: CodegenDiffResult) -> str:
    """Render a compact terminal summary for ``vice diff``."""
    if not res.ok or res.left_metrics is None or res.right_metrics is None:
        return f"vice diff: {res.error or 'Unknown error'}\n"

    status = "REGRESSION" if res.regressed else "OK"
    flags_str = " ".join(res.args) if res.args else "(default)"
    lines = [
        f"vice diff [{status}] compiler={res.compiler} args={flags_str}",
        f"  {res.left_label} -> {res.right_label}",
        f"  instructions : {res.left_metrics.instruction_count} -> {res.right_metrics.instruction_count} ({_fmt_signed_int(res.instruction_delta)}, {res.instruction_delta_pct:+.1f}%)",
        f"  branches     : {res.left_metrics.branch_count} -> {res.right_metrics.branch_count} ({_fmt_signed_int(res.branch_delta)})",
        f"  calls        : {res.left_metrics.call_count} -> {res.right_metrics.call_count} ({_fmt_signed_int(res.call_delta)})",
        f"  simd         : {res.left_metrics.simd_count} -> {res.right_metrics.simd_count} ({_fmt_signed_int(res.simd_delta)})",
    ]
    if (
        res.left_metrics.mca is not None
        and res.right_metrics.mca is not None
        and res.left_metrics.mca.block_rthroughput is not None
        and res.right_metrics.mca.block_rthroughput is not None
        and res.rthroughput_delta is not None
        and res.rthroughput_delta_pct is not None
    ):
        lines.append(
            f"  rthroughput  : {res.left_metrics.mca.block_rthroughput:.2f} -> {res.right_metrics.mca.block_rthroughput:.2f} ({res.rthroughput_delta:+.2f}, {res.rthroughput_delta_pct:+.1f}%)"
        )
    if res.diff is not None:
        s = res.diff.summary
        lines.append(f"  semantic diff: ={s.equal} +{s.added} -{s.removed} ~{s.changed}")
    for reason in res.regression_reasons:
        lines.append(f"  REGRESSION: {reason}")
    return "\n".join(lines) + "\n"
