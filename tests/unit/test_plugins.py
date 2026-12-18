"""Contract tests for the ``vice.compilers`` plugin ecosystem and reference ML plugin scaffold."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import FlagPolicyError, adapter_flag_policy, check_args
from vice_core.parsers._common import ParsedAssembly, finalize_parsed_assembly
from vice_core.plugins import ENTRY_POINT_GROUP, discover_plugin_adapters
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.runner import RunResult
from vice_core.schema import AsmLine, CommandSpec, CompileRequest, CompilerInfo, Diagnostic


class _FakeEntryPoint:
    def __init__(self, name: str, loader: Any) -> None:
        self.name = name
        self._loader = loader

    def load(self) -> Any:
        if isinstance(self._loader, BaseException):
            raise self._loader
        return self._loader


class _DummyPluginAdapter:
    def __init__(self, adapter_id: str = "dummy-plug") -> None:
        self._id = adapter_id

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return f"Dummy ({self._id})"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("dummy",)

    def detect(self) -> CompilerDescriptor:
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable="dummy",
            languages=self.languages,
            available=True,
            version="1.0",
            target="dummy",
            source="plugin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        _ = (req, project_args, cwd_override)
        return CommandSpec(argv=("dummy",), input_mode="stdin", output_mode="stdout")

    def execute(self, req: CompileRequest, spec: CommandSpec, **kwargs: Any) -> RunResult:
        _ = (req, spec, kwargs)
        return RunResult(exit_code=0, stdout="nop\n", stderr="", raw_bytes=4, compile_ms=1)

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        _ = raw_text
        line = AsmLine(
            asm_line=1, text="  nop", kind="instruction", source_file_id=0, source_line=1
        )
        return finalize_parsed_assembly([line], (req.source_path or "<stdin>",))

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = (stderr, req)
        return ()

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        _ = spec
        return CompilerInfo(id=self._id, executable="dummy", version="1.0", target="dummy")


def test_discover_plugin_adapters_contract_and_error_isolation() -> None:
    def fake_eps(*, group: str) -> list[_FakeEntryPoint]:
        assert group == ENTRY_POINT_GROUP
        return [
            _FakeEntryPoint("single", lambda: _DummyPluginAdapter("plug-a")),
            _FakeEntryPoint("multi", lambda: [_DummyPluginAdapter("plug-b"), "not_an_adapter"]),
            _FakeEntryPoint("direct", _DummyPluginAdapter("plug-c")),
            _FakeEntryPoint("broken_load", RuntimeError("boom")),
            _FakeEntryPoint("invalid_obj", lambda: 12345),
        ]

    adapters, errors = discover_plugin_adapters(entry_points_fn=fake_eps)
    assert [a.id for a in adapters] == ["plug-a", "plug-b", "plug-c"]
    assert len(errors) == 3
    err_names = {e.entry_point for e in errors}
    assert err_names == {"multi", "broken_load", "invalid_obj"}
    assert all("entry_point" in e.to_dict() and "error" in e.to_dict() for e in errors)


def test_plugin_adapter_end_to_end_and_default_deny_flag_policy() -> None:
    reg = CompilerRegistry(load_plugins=False)
    plug = _DummyPluginAdapter("custom-plug")
    reg.register(plug)

    # Plugin without flag_policy() rejects untrusted flags by default
    assert adapter_flag_policy(plug) is None
    with pytest.raises(FlagPolicyError):
        check_args(["-O2"], adapter_flag_policy(plug))

    req = CompileRequest(source_text="x = 1", source_path="a.dummy", compiler_id="custom-plug")
    res = compile_source(req, registry=reg)
    assert res.ok is True
    assert len(res.lines) == 1
    assert res.lines[0].text == "  nop"


def test_reference_ml_plugin_scaffold_trust_gate_and_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin_src = Path(__file__).resolve().parents[2] / "examples" / "vice-ml-plugin" / "src"
    monkeypatch.syspath_prepend(str(plugin_src))

    import vice_ml_plugin
    from vice_ml_plugin import adapters as ml_adapters

    created = vice_ml_plugin.create_adapters()
    assert [a.id for a in created] == ["triton", "torch-inductor", "jax-hlo"]

    triton = created[0]
    req = CompileRequest(source_text="# kernel", source_path="/proj/kernel.py", filetype="python")
    spec = triton.build_command(req)
    assert spec.argv[1] == "-I"

    # Without VICE_ML_TRUST_EXEC=1, execution MUST be refused.
    monkeypatch.delenv(ml_adapters.TRUST_ENV_VAR, raising=False)
    blocked = triton.execute(req, spec)
    assert blocked.exit_code != 0
    assert ml_adapters.TRUST_ENV_VAR in blocked.stderr

    # With VICE_ML_TRUST_EXEC=1, mocked subprocess runs and MLIR parser maps output.
    monkeypatch.setenv(ml_adapters.TRUST_ENV_VAR, "1")
    monkeypatch.setattr(
        ml_adapters,
        "run_command_spec",
        lambda *a, **kw: RunResult(
            exit_code=0,
            stdout='module {\n  tt.func @k() {\n    return loc("/proj/kernel.py":1:1)\n  }\n}\n',
            stderr="",
            raw_bytes=70,
            compile_ms=5,
        ),
    )
    ok_run = triton.execute(req, spec)
    assert ok_run.exit_code == 0
    parsed = triton.parse_assembly(ok_run.stdout, req)
    assert parsed.instruction_count >= 1
    assert 1 in parsed.mappings.source_to_asm

    # Safe ML stage flags allowed; dangerous flags blocked.
    check_args(["--ptx", "--stage=ttir"], triton.flag_policy())
    with pytest.raises(FlagPolicyError):
        check_args(["-o", "/tmp/pwn"], triton.flag_policy())

    # Clean up imported example module so sys.modules stays tidy.
    sys.modules.pop("vice_ml_plugin", None)
    sys.modules.pop("vice_ml_plugin.adapters", None)
