"""Unit tests for Swift adapter, FlagPolicy & demangling (#309)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from vice_core.adapters import swift as swift_mod
from vice_core.adapters.swift import SwiftAdapter, _apply_swift_demangle
from vice_core.flag_policy import FlagPolicyError, check_args
from vice_core.registry import CompilerRegistry
from vice_core.schema import CompileRequest

FX = Path(__file__).resolve().parents[1] / "fixtures" / "swift" / "sample.s"


def test_parse_swift_fixture_and_demangle_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            stdout="math.add(Swift.Int, Swift.Int) -> Swift.Int\n",
            stderr="",
        )

    monkeypatch.setattr(swift_mod.subprocess, "run", _fake_run)
    adapter = SwiftAdapter(demangle_exe_override="/usr/bin/swift-demangle")
    req = CompileRequest(
        source_text="func add(_ a: Int, _ b: Int) -> Int {\n  return a + b\n}\n",
        source_path="math.swift",
        compiler_id="swift",
        demangle=True,
    )
    parsed = adapter.parse_assembly(FX.read_text(encoding="utf-8"), req)
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "math.add(Swift.Int, Swift.Int) -> Swift.Int:" in labels
    insns = [ln for ln in parsed.lines if ln.kind == "instruction"]
    assert len(insns) == 2 and insns[0].source_line == 2
    # No-op helper check
    assert _apply_swift_demangle(parsed, {}) is parsed
    # demangle=False keeps mangled symbol
    req_raw = CompileRequest(
        source_text="func add(_ a: Int, _ b: Int) -> Int {\n  return a + b\n}\n",
        source_path="math.swift",
        compiler_id="swift",
        demangle=False,
    )
    parsed_raw = adapter.parse_assembly(FX.read_text(encoding="utf-8"), req_raw)
    assert "$s4math3addyS2i_SitF:" in [ln.text for ln in parsed_raw.lines if ln.kind == "label"]

    # Non-zero swift-demangle falls back gracefully to mangled name
    def _fail_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=args[0], returncode=1, stdout="", stderr="err")

    monkeypatch.setattr(swift_mod.subprocess, "run", _fail_run)
    parsed_fb = adapter.parse_assembly(FX.read_text(encoding="utf-8"), req)
    assert "$s4math3addyS2i_SitF:" in [ln.text for ln in parsed_fb.lines if ln.kind == "label"]


def test_swift_build_command_policy_and_registry() -> None:
    adapter = SwiftAdapter(executable_override="/usr/bin/swiftc")
    req = CompileRequest(source_text="func f() {}", source_path="f.swift", extra_args=("-Onone",))
    spec = adapter.build_command(req, project_args=("-swift-version", "5"))
    assert "-emit-assembly" in spec.argv and "-g" in spec.argv
    assert "-Onone" in spec.argv and "-O" not in spec.argv
    assert "-swift-version" in spec.argv and "5" in spec.argv

    pol = adapter.flag_policy()
    check_args(["-O", "-Onone", "-Osize", "-g", "-swift-version", "6", "-D", "DEBUG"], pol)
    for bad in (["-o", "evil"], ["-emit-executable"], ["@args.rsp"], ["-load-plugin-library", "x"]):
        with pytest.raises(FlagPolicyError):
            check_args(bad, pol)

    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    for alias in ("swift", "swiftc"):
        got = reg.get(alias)
        assert got is not None and got.id == "swift"
    reg2 = CompilerRegistry(
        user_config_path=Path(os.devnull), load_defaults=False, load_plugins=False
    )
    reg2.register(adapter)
    resolved = reg2.resolve("auto", source_path="main.swift")
    assert resolved is not None and resolved.id == "swift"


@pytest.mark.skipif(shutil.which("swiftc") is None, reason="swiftc not installed")
def test_swift_live() -> None:
    from vice_core.runner import run_command_spec

    adapter = SwiftAdapter()
    req = CompileRequest(
        source_text="public func add(_ a: Int, _ b: Int) -> Int { return a + b }\n",
        source_path="add.swift",
        compiler_id="swift",
        timeout_ms=60_000,
    )
    res = run_command_spec(adapter.build_command(req), req.source_text, timeout_ms=req.timeout_ms)
    assert res.exit_code == 0, res.stderr
    parsed = adapter.parse_assembly(res.stdout, req)
    assert any(ln.kind == "instruction" for ln in parsed.lines)
