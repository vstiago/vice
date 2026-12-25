"""Unit tests for Haskell GHC asm & Core adapters, parser & policy (#311)."""

from __future__ import annotations

import os
import shutil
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


def test_haskell_policy_and_registry() -> None:
    pol = HaskellAsmAdapter().flag_policy()
    check_args(["-O2", "-g2", "-Wall", "-fno-full-laziness", "-XBangPatterns"], pol)
    for bad in (
        ["-o", "evil"],
        ["-outputdir", "/tmp"],
        ["-pgmc", "sh"],
        ["-fplugin=X"],
        ["@r.rsp"],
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
    ):
        got = reg.get(alias)
        assert got is not None and got.id == expected

    # Auto-routing prefers primary `haskell`, NOT auxiliary `haskell-core`.
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(HaskellCoreAdapter(executable_override="/usr/bin/ghc"))
    reg2.register(HaskellAsmAdapter(executable_override="/usr/bin/ghc"))
    resolved = reg2.resolve("auto", source_path="Main.hs")
    assert resolved is not None and resolved.id == "haskell"


@pytest.mark.skipif(shutil.which("ghc") is None, reason="ghc not installed")
def test_haskell_live() -> None:
    adapter = HaskellAsmAdapter()
    req = CompileRequest(
        source_text="module M where\nadd :: Int -> Int -> Int\nadd a b = a + b\n",
        source_path="M.hs",
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
