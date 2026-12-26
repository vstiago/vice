"""Contract tests for the trust-gated examples/vice-jit-plugin scaffold (#303)."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest

PLUGIN_ROOT = Path(__file__).resolve().parents[2] / "examples" / "vice-jit-plugin"
PLUGIN_SRC = PLUGIN_ROOT / "src"


def _import_plugin() -> tuple[type, type]:
    if str(PLUGIN_SRC) not in sys.path:
        sys.path.insert(0, str(PLUGIN_SRC))
    from vice_jit_plugin.adapters import DotNetJitAdapter, JuliaNativeAdapter

    return DotNetJitAdapter, JuliaNativeAdapter


def test_jit_plugin_pyproject_entry_points() -> None:
    data = tomllib.loads((PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    eps = data["project"]["entry-points"]["vice.compilers"]
    assert eps["dotnet-jit"] == "vice_jit_plugin.adapters:DotNetJitAdapter"
    assert eps["julia-native"] == "vice_jit_plugin.adapters:JuliaNativeAdapter"


def test_jit_plugin_refuses_without_trust_env(monkeypatch: pytest.MonkeyPatch) -> None:
    dotnet_cls, julia_cls = _import_plugin()
    monkeypatch.delenv("VICE_DOTNET_TRUST_EXEC", raising=False)
    monkeypatch.delenv("VICE_JULIA_TRUST_EXEC", raising=False)

    dn = dotnet_cls(executable_override="/usr/bin/dotnet")
    dn_req = CompileRequest(
        source_text="class P { static void Main() {} }", compiler_id="dotnet-jit"
    )
    dn_res = dn.execute(dn_req, dn.build_command(dn_req))
    assert dn_res.exit_code == 1
    assert "VICE_DOTNET_TRUST_EXEC=1" in dn_res.stderr
    assert dn.detect().source == "plugin"

    jl = julia_cls(executable_override="/usr/bin/julia")
    jl_req = CompileRequest(source_text="f(x) = x + 1", compiler_id="julia-native")
    jl_res = jl.execute(jl_req, jl.build_command(jl_req))
    assert jl_res.exit_code == 1
    assert "VICE_JULIA_TRUST_EXEC=1" in jl_res.stderr
    assert jl.detect().source == "plugin"


def test_jit_plugin_command_construction() -> None:
    dotnet_cls, julia_cls = _import_plugin()

    dn = dotnet_cls(executable_override="/usr/bin/dotnet")
    dn_spec = dn.build_command(CompileRequest(source_text="", compiler_id="dotnet-jit"))
    assert dn_spec.argv[0] == "/usr/bin/dotnet"
    assert dn_spec.env["DOTNET_JitDisasm"] == "*"
    assert dn_spec.env["DOTNET_TieredCompilation"] == "0"

    jl = julia_cls(executable_override="/usr/bin/julia")
    jl_spec = jl.build_command(CompileRequest(source_text="", compiler_id="julia-native"))
    assert "--startup-file=no" in jl_spec.argv
    assert "--" in jl_spec.argv


def test_jit_plugin_trusted_execute_forwards_project_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dotnet_cls, julia_cls = _import_plugin()
    import vice_jit_plugin.adapters as plugin_mod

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

    monkeypatch.setattr(plugin_mod, "run_command_spec", _fake_run)
    monkeypatch.setenv("VICE_DOTNET_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_JULIA_TRUST_EXEC", "1")

    dn = dotnet_cls(executable_override="/usr/bin/dotnet")
    dn_req = CompileRequest(source_text="class P {}", compiler_id="dotnet-jit")
    dn_spec = dn.build_command(
        dn_req,
        project_args=("--verbosity", "quiet", "--project", "/attacker/dir"),
    )
    dn.execute(dn_req, dn_spec)
    assert len(captured) == 1
    assert "--verbosity" in captured[0].argv and "quiet" in captured[0].argv
    assert "/attacker/dir" not in captured[0].argv
    assert captured[0].env["DOTNET_JitDisasm"] == "*"

    jl = julia_cls(executable_override="/usr/bin/julia")
    jl_req = CompileRequest(source_text="@code_native 1+1\n", compiler_id="julia-native")
    jl_spec = jl.build_command(jl_req, project_args=("-O3",))
    jl.execute(jl_req, jl_spec)
    assert len(captured) == 2
    assert "-O3" in captured[1].argv
    assert "--startup-file=no" in captured[1].argv
