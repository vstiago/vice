"""Unit tests for MLIR parser, MlirAdapter, MLIR_POLICY, and MLIR :VicePasses pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest

from vice_core.adapters.mlir import MlirAdapter
from vice_core.flag_policy import MLIR_POLICY, FlagPolicyError, check_args
from vice_core.opt_pipeline import run_opt_pipeline
from vice_core.parsers.mlir import parse_mlir
from vice_core.parsers.opt_pipeline import parse_opt_pipeline
from vice_core.registry import CompilerRegistry, infer_source_language
from vice_core.runner import CommandSpec, RunResult
from vice_core.schema import CompileRequest

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "mlir"


def test_parse_mlir_golden_fixture() -> None:
    raw = (FIXTURES_DIR / "matmul_lowered.mlir").read_text(encoding="utf-8")
    parsed = parse_mlir(raw, source_path="/proj/matmul.mlir")

    assert parsed.files == ("/proj/matmul.mlir",)
    # `#loc = ...` definitions stripped by default; trailing `loc(...)` stripped from ops.
    assert not any(ln.text.startswith("#loc") for ln in parsed.lines)
    assert not any("loc(" in ln.text for ln in parsed.lines)

    # Function header classified as label; dialect ops classified as instructions.
    assert any(ln.kind == "label" and "func.func @add_vec" in ln.text for ln in parsed.lines)
    assert parsed.instruction_count >= 9

    # Source-line mappings resolved through inline, alias, named, and callsite locations.
    assert 3 in parsed.mappings.source_to_asm  # arith.constant / scf.for (#loc1)
    assert 4 in parsed.mappings.source_to_asm  # memref.load arg0 (#loc2)
    assert 5 in parsed.mappings.source_to_asm  # memref.load arg1 (#loc3)
    assert (
        6 in parsed.mappings.source_to_asm
    )  # arith.addf (#loc4 -> #loc5) & memref.store (callsite)
    assert 9 in parsed.mappings.source_to_asm  # inline return loc


def test_parse_mlir_keeps_locations_and_filters_comments() -> None:
    raw = (FIXTURES_DIR / "matmul_lowered.mlir").read_text(encoding="utf-8")
    parsed = parse_mlir(
        raw,
        source_path="/proj/matmul.mlir",
        filter_directives=False,
        filter_comments=True,
    )
    assert any(ln.text.startswith("#loc1 = ") for ln in parsed.lines)
    assert any("loc(#loc1)" in ln.text for ln in parsed.lines)
    assert not any(ln.kind == "comment" for ln in parsed.lines)


def test_parse_mlir_normalizes_stdin_and_block_labels() -> None:
    raw = (
        "module {\n"
        "  func.func @f(%x: i32) -> i32 {\n"
        "  ^bb0:\n"
        '    return %x : i32 loc("<stdin>":2:5)\n'
        "  }\n"
        "}\n"
    )
    parsed = parse_mlir(raw, source_path="/proj/test.mlir")
    assert parsed.files == ("/proj/test.mlir",)
    assert any(ln.kind == "label" and "^bb0:" in ln.text for ln in parsed.lines)
    assert 2 in parsed.mappings.source_to_asm


def test_mlir_adapter_command_parse_and_registry() -> None:
    adapter = MlirAdapter(executable_override="mlir-opt")
    assert adapter.id == "mlir"
    assert adapter.name == "MLIR (mlir-opt)"
    assert adapter.languages == ("mlir",)
    assert adapter.flag_policy() is MLIR_POLICY

    req = CompileRequest(
        source_text="module {}",
        source_path="/proj/matmul.mlir",
        filetype="mlir",
        extra_args=("--canonicalize", "--cse"),
    )
    spec = adapter.build_command(req)
    assert spec.argv == ("mlir-opt", "--mlir-print-debuginfo", "--canonicalize", "--cse", "-")
    assert spec.input_mode == "stdin"
    assert spec.output_mode == "stdout"

    info = adapter.compiler_info(spec)
    assert info.id == "mlir"
    assert info.target == "mlir"

    raw = (FIXTURES_DIR / "matmul_lowered.mlir").read_text(encoding="utf-8")
    parsed = adapter.parse_assembly(raw, req)
    assert parsed.instruction_count >= 9

    diags = adapter.parse_diagnostics("<stdin>:3:5: error: custom op failed", req)
    assert len(diags) == 1
    assert diags[0].severity == "error"

    assert infer_source_language(source_path="kernel.mlir") == "mlir"
    assert infer_source_language(filetype="mlir") == "mlir"
    reg = CompilerRegistry(load_plugins=False)
    assert reg.get("mlir") is not None
    assert reg.get("mlir-opt") is not None
    assert reg.get("mlir-opt").id == "mlir"  # type: ignore[union-attr]


def test_mlir_flag_policy_allows_safe_and_blocks_dangerous() -> None:
    check_args(
        (
            "--canonicalize",
            "--cse",
            "--sccp",
            "--convert-linalg-to-loops",
            "--convert-scf-to-cf",
            "--convert-func-to-llvm",
            "--one-shot-bufferize",
            "--pass-pipeline=builtin.module(func.func(canonicalize,cse))",
            "--allow-unregistered-dialect",
        ),
        MLIR_POLICY,
    )

    dangerous = [
        ("-o", "/tmp/out.mlir"),
        ("--output=/tmp/out.mlir",),
        ("--load-pass-plugin=/tmp/evil.so",),
        ("--load-dialect-plugin", "/tmp/evil.so"),
        ("--mlir-print-ir-tree-dir=/tmp/dump",),
        ("@/tmp/flags.rsp",),
        ("--pass-pipeline=builtin.module($(id))",),
    ]
    for bad in dangerous:
        with pytest.raises(FlagPolicyError):
            check_args(bad, MLIR_POLICY)


def test_parse_mlir_opt_pipeline_fixture() -> None:
    raw = (FIXTURES_DIR / "pass_dump.txt").read_text(encoding="utf-8")

    # changed_only=True should drop the unchanged CSE pass, leaving 2 passes.
    changed_passes, total_raw, truncated = parse_opt_pipeline(
        raw, changed_only=True, demangle=False
    )
    assert total_raw == 3
    assert truncated is False
    assert len(changed_passes) == 2
    assert changed_passes[0].name == "Canonicalizer (canonicalize)"
    assert changed_passes[0].scope == "@add_vec"
    assert changed_passes[1].name == "ConvertFuncToLLVM (convert-func-to-llvm)"
    assert changed_passes[1].scope == "[module]"
    assert (changed_passes[1].added + changed_passes[1].modified) > 0

    all_passes, _, _ = parse_opt_pipeline(raw, changed_only=False, demangle=False)
    assert len(all_passes) == 3
    assert all_passes[1].changed is False


def test_run_opt_pipeline_mlir_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    from vice_core import opt_pipeline as opt_mod

    dump = (FIXTURES_DIR / "pass_dump.txt").read_text(encoding="utf-8")
    seen_argv: list[tuple[str, ...]] = []

    def fake_run(spec: CommandSpec, source: str, **kwargs: object) -> RunResult:
        seen_argv.append(spec.argv)
        return RunResult(
            exit_code=0,
            stdout="module {}",
            stderr=dump,
            raw_bytes=9,
            compile_ms=11,
        )

    monkeypatch.setattr(opt_mod, "run_command_spec", fake_run)

    res = run_opt_pipeline(
        source_text="module {}",
        source_path="/proj/matmul.mlir",
        filetype="mlir",
        extra_args=("--canonicalize", "--convert-func-to-llvm"),
        executable_override="mlir-opt",
        demangle=False,
    )
    assert res.ok is True
    assert res.total_raw_passes == 3
    assert len(res.passes) == 2
    assert seen_argv[0][:3] == (
        "mlir-opt",
        "--mlir-print-ir-after-all",
        "--mlir-print-ir-module-scope",
    )
