"""Unit tests for Haskell GHC asm & Core adapters, parser & policy (#311)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vice_core.adapters import haskell as hs_mod
from vice_core.adapters.haskell import HaskellAsmAdapter, HaskellCoreAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.parsers.ghc import parse_ghc_asm, parse_ghc_core
from vice_core.registry import _AUXILIARY_ANALYSIS_IDS, CompilerRegistry
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

FX_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "haskell"


def test_parse_ghc_asm_and_core_fixtures() -> None:
    asm = parse_ghc_asm((FX_DIR / "sample.s").read_text(encoding="utf-8"), source_path="Main.hs")
    insns = [ln for ln in asm.lines if ln.kind == "instruction"]
    assert len(insns) == 3 and insns[0].source_line == 2

    core = parse_ghc_core(
        (FX_DIR / "sample.core").read_text(encoding="utf-8"), primary_file="Main.hs"
    )
    labels = [ln.text for ln in core.lines if ln.kind == "label"]
    assert "add :: Int -> Int -> Int" in labels
    assert any("+# a b" in ln.text for ln in core.lines if ln.kind == "instruction")


def test_haskell_execute_forwards_project_args_and_isolates_outputdir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[CommandSpec] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        max_output_bytes: int,
        cancel_event: object = None,
        on_process_start: object = None,
    ) -> RunResult:
        captured.append(spec)
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(hs_mod, "run_command_spec", _fake_run)
    asm_ad = HaskellAsmAdapter(executable_override="/usr/bin/ghc")
    req = CompileRequest(
        source_text="add x y = x + y\n", source_path="Main.hs", extra_args=("-O1",)
    )
    spec = asm_ad.build_command(req, project_args=("-Wall",))
    asm_ad.execute(req, spec)
    assert "-outputdir" in captured[0].argv
    assert "-Wall" in captured[0].argv and "-O1" in captured[0].argv
    assert "-ddump-asm" in captured[0].argv

    core_ad = HaskellCoreAdapter(executable_override="/usr/bin/ghc")
    core_spec = core_ad.build_command(req, project_args=("-fno-full-laziness",))
    core_ad.execute(req, core_spec)
    assert "-ddump-simpl" in captured[1].argv
    assert "-fno-full-laziness" in captured[1].argv


def test_ghc_banner_parser_is_linear_time() -> None:
    import time

    adversarial = "=" * 2000 + "a" + "=" * 2000 + "x"
    t0 = time.monotonic()
    parsed = parse_ghc_core(adversarial, primary_file="Main.hs")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.2, f"banner parser too slow: {elapsed:.3f}s"
    assert all(ln.kind != "comment" for ln in parsed.lines)


def test_haskell_lhs_preservation(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[CommandSpec] = []

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        max_output_bytes: int,
        cancel_event: object = None,
        on_process_start: object = None,
    ) -> RunResult:
        captured.append(spec)
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(hs_mod, "run_command_spec", _fake_run)
    asm_ad = HaskellAsmAdapter(executable_override="/usr/bin/ghc")
    req = CompileRequest(source_text="> add x y = x + y\n", source_path="Lit.lhs")
    spec = asm_ad.build_command(req)
    assert spec.temp_suffix == ".lhs"
    asm_ad.execute(req, spec)
    assert captured[0].argv[-1].endswith("Lit.lhs")


def test_haskell_policy_and_registry() -> None:
    pol = HaskellAsmAdapter().flag_policy()
    check_args(["-O2", "-g2", "-Wall", "-fno-full-laziness", "-XBangPatterns"], pol)
    for bad in (
        ["-o", "evil"],
        ["-outputdir", "/tmp"],
        ["-pgmc", "sh"],
        ["-fplugin=X"],
        ["@r.rsp"],
        ["-XTemplateHaskell"],
        ["-XTemplateHaskellQuotes"],
        ["-XQuasiQuotes"],
        ["-XCPP"],
    ):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)

    assert "haskell-core" in _AUXILIARY_ANALYSIS_IDS
    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias, expected in (
        ("haskell", "haskell"),
        ("ghc", "haskell"),
        ("hs", "haskell"),
        ("haskell-core", "haskell-core"),
        ("ghc-core", "haskell-core"),
        ("haskell-simpl", "haskell-core"),
    ):
        got = reg.get(alias)
        assert got is not None and got.id == expected

    # Auto-routing prefers primary `haskell`, NOT auxiliary `haskell-core`.
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(HaskellCoreAdapter(executable_override="/usr/bin/ghc"))
    reg2.register(HaskellAsmAdapter(executable_override="/usr/bin/ghc"))
    for name in ("Main.hs", "Lit.lhs"):
        resolved = reg2.resolve("auto", source_path=name)
        assert resolved is not None and resolved.id == "haskell"


def test_ghc_asm_code_banner_ghc9() -> None:
    raw = (
        "==================== Asm code ====================\n"
        "\t.text\n"
        "M_add_info:\n"
        "\taddq\t%rsi, %rdi\n"
        "\tjmp\t*0(%rbp)\n"
    )
    parsed = parse_ghc_asm(raw, source_path="M.hs")
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(insns) == 2


@pytest.mark.requires_tool("ghc")
def test_haskell_live() -> None:
    adapter = HaskellAsmAdapter()
    req = CompileRequest(
        source_text="module M where\nadd :: Int -> Int -> Int\nadd a b = a + b\n",
        source_path="M.hs",
        timeout_ms=60_000,
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines), res.stdout[:500]
