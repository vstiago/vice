"""Unit tests for Nim & Odin adapters, FlagPolicies & registry routing (#312)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vice_core.adapters import nim_odin as no_mod
from vice_core.adapters.nim_odin import NimAdapter, OdinAdapter
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

FX_NIM = Path(__file__).resolve().parents[1] / "fixtures" / "nim" / "sample.s"
FX_ODIN = Path(__file__).resolve().parents[1] / "fixtures" / "odin" / "sample.s"


def test_parse_nim_and_odin_fixtures() -> None:
    nim = NimAdapter(executable_override="/usr/bin/nim")
    nim_parsed = nim.parse_assembly(
        FX_NIM.read_text(encoding="utf-8"),
        CompileRequest(source_text="proc add(a, b: int): int = a + b\n", source_path="math.nim"),
    )
    assert nim_parsed.files == ("math.nim",)
    nim_insns = [ln for ln in nim_parsed.lines if ln.kind == "instruction"]
    assert len(nim_insns) == 2 and nim_insns[0].source_line == 2

    odin = OdinAdapter(executable_override="/usr/bin/odin")
    odin_parsed = odin.parse_assembly(
        FX_ODIN.read_text(encoding="utf-8"),
        CompileRequest(
            source_text="package math\nadd :: proc(a, b: int) -> int { return a + b }\n",
            source_path="math.odin",
        ),
    )
    assert odin_parsed.files == ("math.odin",)
    odin_insns = [ln for ln in odin_parsed.lines if ln.kind == "instruction"]
    assert len(odin_insns) == 2 and odin_insns[0].source_line == 3


def test_nim_execute_forwards_project_args_and_reads_cache(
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
        cache_arg = next(a for a in spec.argv if a.startswith("--nimcache:"))
        cache_dir = Path(cache_arg.split(":", 1)[1])
        (cache_dir / "@mstdlib_assertions.nim.c.o").write_text("STDLIB_WRONG\n", encoding="utf-8")
        (cache_dir / "@ma.nim.c.o").write_text(FX_NIM.read_text(encoding="utf-8"), encoding="utf-8")
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(no_mod, "run_command_spec", _fake_run)
    nim = NimAdapter(executable_override="/usr/bin/nim")
    req = CompileRequest(
        source_text="proc f() = discard\n", source_path="a.nim", extra_args=("--mm:orc",)
    )
    spec = nim.build_command(req, project_args=("-d:danger",))
    res = nim.execute(req, spec)
    assert res.exit_code == 0 and "add__math_u1" in res.stdout
    assert "STDLIB_WRONG" not in res.stdout
    assert "-d:danger" in captured[0].argv and "--mm:orc" in captured[0].argv
    assert "--noLinking" in captured[0].argv and "--compileOnly" not in captured[0].argv

    # Single-dash -opt: must prevent prepending -d:release in both build_command and execute.
    req_opt = CompileRequest(
        source_text="proc f() = discard\n", source_path="a.nim", extra_args=("-opt:size",)
    )
    spec_opt = nim.build_command(req_opt)
    assert "-opt:size" in spec_opt.argv and "-d:release" not in spec_opt.argv
    nim.execute(req_opt, spec_opt, project_args=())
    assert "-opt:size" in captured[1].argv and "-d:release" not in captured[1].argv


def test_nim_odin_policies_and_registry() -> None:
    nim_pol = NimAdapter().flag_policy()
    check_args(["-d:release", "-d:danger", "--opt:speed", "--mm:orc", "--threads:on"], nim_pol)
    for bad in (["--passC:-o/tmp/x"], ["--passL:-lfoo"], ["--nimcache:/tmp"], ["-o:x"], ["@r.rsp"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, nim_pol)

    odin_pol = OdinAdapter().flag_policy()
    check_args(["-o:speed", "-debug", "-no-bounds-check", "-microarch:native"], odin_pol)
    for bad in (["-out:/tmp/x"], ["-extra-linker-flags:-lfoo"], ["-collection:x=/tmp"], ["@r.rsp"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, odin_pol)

    odin = OdinAdapter(executable_override="/usr/bin/odin")
    spec = odin.build_command(
        CompileRequest(source_text="", source_path="m.odin", extra_args=("-o:size",)),
        project_args=("-no-bounds-check",),
    )
    assert CommandSpec.input_placeholder in spec.argv
    assert f"-out:{CommandSpec.output_placeholder}" in spec.argv
    assert "-build-mode:assembly" in spec.argv and "-debug" in spec.argv
    assert "-o:size" in spec.argv and "-o:speed" not in spec.argv
    assert "-no-bounds-check" in spec.argv

    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias, expected in (("nim", "nim"), ("nimc", "nim"), ("odin", "odin"), ("odinc", "odin")):
        got = reg.get(alias)
        assert got is not None and got.id == expected

    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(NimAdapter(executable_override="/usr/bin/nim"))
    reg2.register(OdinAdapter(executable_override="/usr/bin/odin"))
    assert (r := reg2.resolve("auto", source_path="a.nim")) is not None and r.id == "nim"
    assert (r := reg2.resolve("auto", source_path="b.odin")) is not None and r.id == "odin"


@pytest.mark.requires_tool("nim")
def test_nim_live() -> None:
    adapter = NimAdapter()
    req = CompileRequest(
        source_text="proc add*(a, b: int): int {.exportc.} = a + b\n",
        source_path="add.nim",
        timeout_ms=60_000,
    )
    res = adapter.execute(req, adapter.build_command(req))
    assert res.exit_code == 0, res.stderr
    assert any(ln.kind == "instruction" for ln in adapter.parse_assembly(res.stdout, req).lines), (
        res.stdout[:500]
    )


@pytest.mark.requires_tool("odin")
def test_odin_live() -> None:
    from vice_core.runner import run_command_spec

    adapter = OdinAdapter()
    req = CompileRequest(
        source_text="package p\nadd :: proc(a, b: int) -> int { return a + b }\n",
        source_path="add.odin",
        timeout_ms=60_000,
    )
    res = run_command_spec(adapter.build_command(req), req.source_text, timeout_ms=req.timeout_ms)
    assert res.exit_code == 0, res.stderr
    assert any(ln.kind == "instruction" for ln in adapter.parse_assembly(res.stdout, req).lines)
