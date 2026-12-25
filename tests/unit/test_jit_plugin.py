"""Contract tests for the trust-gated examples/vice-jit-plugin scaffold (#303)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from vice_core.schema import CompileRequest

PLUGIN_SRC = Path(__file__).resolve().parents[2] / "examples" / "vice-jit-plugin" / "src"


def _import_plugin() -> tuple[type, type]:
    if str(PLUGIN_SRC) not in sys.path:
        sys.path.insert(0, str(PLUGIN_SRC))
    from vice_jit_plugin.adapters import DotNetJitAdapter, JuliaNativeAdapter

    return DotNetJitAdapter, JuliaNativeAdapter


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
