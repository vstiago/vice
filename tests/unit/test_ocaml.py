"""Unit tests for OCaml adapter, caml* cleanup, FlagPolicy & registry (#310)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from vice_core.adapters import ocaml as ocaml_mod
from vice_core.adapters.ocaml import OcamlAdapter, cleanup_ocaml_symbol
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "ocaml" / "sample.s"


def test_parse_ocaml_fixture_and_symbol_cleanup() -> None:
    assert cleanup_ocaml_symbol("camlMath__add_123") == "Math.add"
    assert cleanup_ocaml_symbol("camlMath__entry") == "Math.entry"
    assert cleanup_ocaml_symbol("plain_sym") == "plain_sym"

    adapter = OcamlAdapter(executable_override="/usr/bin/ocamlopt")
    req = CompileRequest(
        source_text="let add a b = a + b\n",
        source_path="math.ml",
        compiler_id="ocaml",
        demangle=True,
    )
    parsed = adapter.parse_assembly(FX.read_text(encoding="utf-8"), req)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "Math.add:" in labels
    assert "Math.entry:" in labels
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert insns[0].source_line == 1

    req_raw = CompileRequest(
        source_text="let add a b = a + b\n",
        source_path="math.ml",
        compiler_id="ocaml",
        demangle=False,
    )
    parsed_raw = adapter.parse_assembly(FX.read_text(encoding="utf-8"), req_raw)
    assert "camlMath__add_123:" in [ln.text for ln in parsed_raw.lines if ln.kind == "label"]


def test_ocaml_execute_forwards_project_args_and_reads_asm(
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
        src = Path(spec.argv[-1])
        src.with_suffix(".s").write_text(FX.read_text(encoding="utf-8"), encoding="utf-8")
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(ocaml_mod, "run_command_spec", _fake_run)
    adapter = OcamlAdapter(executable_override="/usr/bin/ocamlopt")
    req = CompileRequest(source_text="let x = 1\n", source_path="math.ml", extra_args=("-O3",))
    spec = adapter.build_command(req, project_args=("-inline", "20"))
    res = adapter.execute(req, spec)
    assert res.exit_code == 0 and "camlMath__add_123" in res.stdout
    assert "-inline" in captured[0].argv and "20" in captured[0].argv and "-O3" in captured[0].argv


def test_ocaml_policy_and_registry() -> None:
    pol = OcamlAdapter().flag_policy()
    check_args(["-O2", "-O3", "-Oclassic", "-g", "-inline", "10", "-compact"], pol)
    for bad in (["-o", "evil"], ["-ppx", "evil"], ["-pp", "sh"], ["@args.rsp"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)

    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias in ("ocaml", "ocamlopt"):
        got = reg.get(alias)
        assert got is not None and got.id == "ocaml"
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(OcamlAdapter(executable_override="/usr/bin/ocamlopt"))
    for name in ("lib.ml", "lib.mli"):
        resolved = reg2.resolve("auto", source_path=name)
        assert resolved is not None and resolved.id == "ocaml"


@pytest.mark.skipif(shutil.which("ocamlopt") is None, reason="ocamlopt not installed")
def test_ocaml_live() -> None:
    adapter = OcamlAdapter()
    req = CompileRequest(
        source_text="let add a b = a + b\n",
        source_path="add.ml",
        timeout_ms=60_000,
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
