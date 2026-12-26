"""Unit tests for untrusted-adapter policy enforcement and Nim read bounds."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from vice_core import ci_manifest
from vice_core.adapters import nim_odin as no_mod
from vice_core.adapters.base import is_safe_for_untrusted
from vice_core.adapters.haskell import HaskellAsmAdapter, HaskellCoreAdapter
from vice_core.adapters.nim_odin import NimAdapter
from vice_core.adapters.python_dis import PythonDisAdapter
from vice_core.adapters.sqlite_vdbe import SqliteVdbeAdapter
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore
from vice_core.mcp_server import ERR_INVALID_PARAMS, McpServer
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.runner import RunResult
from vice_core.schema import CommandSpec, CompileRequest


def _make_fake_registry() -> CompilerRegistry:
    reg = CompilerRegistry(
        user_config_path=Path(os.devnull),
        load_defaults=False,
        load_plugins=False,
    )
    reg.register(NimAdapter(adapter_id="nim", executable_override="/usr/bin/nim"))
    reg.register(HaskellAsmAdapter(adapter_id="haskell", executable_override="/usr/bin/ghc"))
    reg.register(HaskellCoreAdapter(adapter_id="haskell-core", executable_override="/usr/bin/ghc"))
    reg.register(PythonDisAdapter(adapter_id="python-dis"))
    reg.register(SqliteVdbeAdapter(adapter_id="sqlite"))
    return reg


def _mcp_call(server: McpServer, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    out = io.BytesIO()
    server.handle_line((json.dumps(msg) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


def test_is_safe_for_untrusted_defaults_and_flags() -> None:
    assert is_safe_for_untrusted(NimAdapter()) is False
    assert is_safe_for_untrusted(HaskellAsmAdapter()) is False
    assert is_safe_for_untrusted(HaskellCoreAdapter()) is False
    assert is_safe_for_untrusted(PythonDisAdapter()) is True
    assert is_safe_for_untrusted(SqliteVdbeAdapter()) is True

    class _DefaultAdapter:
        pass

    class _UnsafeStub:
        safe_for_untrusted = False

    class _NonBoolStub:
        def __init__(self, val: object) -> None:
            self.safe_for_untrusted = val

    assert is_safe_for_untrusted(_DefaultAdapter()) is True
    assert is_safe_for_untrusted(_UnsafeStub()) is False
    for non_bool in ("false", 1, object(), lambda: False):
        assert is_safe_for_untrusted(_NonBoolStub(non_bool)) is False


@pytest.mark.parametrize(
    "compiler_id",
    ["nim", "haskell", "haskell-core", "nimc", "ghc", "hs", "ghc-core", "haskell-simpl"],
)
def test_mcp_rejects_unsafe_adapters_explicit(tmp_path: Path, compiler_id: str) -> None:
    reg = CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)
    server = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    resp = _mcp_call(server, "compile_code", {"source_text": "", "compiler_id": compiler_id})
    assert resp["error"]["code"] == ERR_INVALID_PARAMS
    assert "disabled in untrusted MCP contexts" in resp["error"]["message"]
    assert "run via CLI or editor directly" in resp["error"]["message"]


def test_mcp_list_compilers_exposes_safe_for_untrusted(tmp_path: Path) -> None:
    reg = _make_fake_registry()
    server = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    resp = _mcp_call(server, "list_compilers", {})
    by_id = {c["id"]: c for c in resp["result"]["structuredContent"]["compilers"]}
    assert by_id["nim"]["safe_for_untrusted"] is False
    assert by_id["haskell"]["safe_for_untrusted"] is False
    assert by_id["haskell-core"]["safe_for_untrusted"] is False
    assert by_id["python-dis"]["safe_for_untrusted"] is True
    assert by_id["sqlite"]["safe_for_untrusted"] is True


@pytest.mark.parametrize("default_compiler", ["nim", "haskell"])
def test_mcp_rejects_trusted_project_default_compiler(
    tmp_path: Path, default_compiler: str
) -> None:
    cfg = tmp_path / ".vice.toml"
    cfg.write_text(f'default_compiler = "{default_compiler}"\n', encoding="utf-8")
    src = tmp_path / "main.txt"
    src.write_text("x\n", encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(cfg)

    server = McpServer(registry=_make_fake_registry(), trust_store=store, workspace_root=tmp_path)
    resp = _mcp_call(
        server,
        "compile_code",
        {"source_text": "x\n", "source_path": str(src), "compiler_id": "auto"},
    )
    assert resp["error"]["code"] == ERR_INVALID_PARAMS
    assert f"Adapter {default_compiler!r} is disabled" in resp["error"]["message"]


@pytest.mark.parametrize(
    ("source_path", "filetype", "expected_id"),
    [
        ("sample.nim", None, "nim"),
        (None, "nim", "nim"),
        ("Main.hs", None, "haskell"),
        (None, "haskell", "haskell"),
    ],
)
def test_mcp_rejects_unsafe_adapters_via_auto_and_all_tools(
    tmp_path: Path,
    source_path: str | None,
    filetype: str | None,
    expected_id: str,
) -> None:
    reg = _make_fake_registry()
    server = McpServer(
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        workspace_root=tmp_path,
    )

    base_args: dict[str, Any] = {"source_text": "", "compiler_id": "auto"}
    if source_path is not None:
        base_args["source_path"] = source_path
    if filetype is not None:
        base_args["filetype"] = filetype

    for tool, args in (
        ("compile_code", base_args),
        (
            "compare_compilers",
            {
                "source_text": "",
                "source_path": source_path,
                "filetype": filetype,
                "left_compiler": "auto",
                "left_args": [],
                "right_compiler": "python-dis",
                "right_args": [],
            },
        ),
        (
            "compare_compilers",
            {
                "source_text": "",
                "source_path": source_path,
                "filetype": filetype,
                "left_compiler": "python-dis",
                "left_args": [],
                "right_compiler": "auto",
                "right_args": [],
            },
        ),
        (
            "compare_implementations",
            {
                "code_a": "",
                "code_b": "",
                "filetype": filetype or ("nim" if expected_id == "nim" else "haskell"),
                "compiler_id": "auto",
            },
        ),
        (
            "analyze_performance",
            {
                "source_text": "",
                "source_path": source_path,
                "filetype": filetype or ("nim" if expected_id == "nim" else "haskell"),
                "compiler_id": "auto",
                "extra_args": [],
            },
        ),
    ):
        resp = _mcp_call(server, tool, args)
        assert resp["error"]["code"] == ERR_INVALID_PARAMS, (tool, resp)
        assert f"Adapter {expected_id!r} is disabled" in resp["error"]["message"]


def test_mcp_allows_safe_adapters(tmp_path: Path) -> None:
    reg = _make_fake_registry()
    server = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))

    py_resp = _mcp_call(
        server,
        "compile_code",
        {"source_text": "def f(x):\n    return x + 1\n", "compiler_id": "python-dis"},
    )
    assert py_resp["result"]["isError"] is False
    assert py_resp["result"]["structuredContent"]["ok"] is True

    sql_resp = _mcp_call(
        server,
        "compile_code",
        {"source_text": "SELECT 1;\n", "compiler_id": "sqlite"},
    )
    assert sql_resp["result"]["isError"] is False
    assert sql_resp["result"]["structuredContent"]["ok"] is True


@pytest.mark.parametrize("compiler_id", ["nim", "haskell", "haskell-core"])
def test_ci_manifest_rejects_unsafe_adapters_explicit(tmp_path: Path, compiler_id: str) -> None:
    src = tmp_path / "mod.txt"
    src.write_text("x\n", encoding="utf-8")
    manifest = tmp_path / ".vice-ci.toml"
    manifest.write_text(
        f'[[diff]]\nfile = "mod.txt"\ncompiler = "{compiler_id}"\n',
        encoding="utf-8",
    )
    with pytest.raises(SecurityBoundaryError, match="disabled in untrusted CI contexts"):
        ci_manifest.load_ci_manifest(manifest, workspace_root=tmp_path)


@pytest.mark.parametrize(("filename", "expected_id"), [("a.nim", "nim"), ("Main.hs", "haskell")])
def test_ci_manifest_rejects_unsafe_adapters_via_auto(
    tmp_path: Path,
    filename: str,
    expected_id: str,
) -> None:
    src = tmp_path / filename
    src.write_text("x\n", encoding="utf-8")
    manifest = tmp_path / ".vice-ci.toml"
    manifest.write_text(f'[[diff]]\nfile = "{filename}"\ncompiler = "auto"\n', encoding="utf-8")
    with pytest.raises(SecurityBoundaryError, match=f"Adapter {expected_id!r} is disabled"):
        ci_manifest.load_ci_manifest(
            manifest, workspace_root=tmp_path, registry=_make_fake_registry()
        )


def test_ci_manifest_allows_safe_adapter_and_forwards_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "mod.py"
    src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    manifest = tmp_path / ".vice-ci.toml"
    manifest.write_text('[[diff]]\nfile = "mod.py"\ncompiler = "python-dis"\n', encoding="utf-8")

    captured: dict[str, Any] = {}
    orig_compare = ci_manifest.compare_code_versions

    def _spy(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return orig_compare(**kwargs)

    monkeypatch.setattr(
        ci_manifest,
        "read_file_at_git_ref",
        lambda path, ref: ("def add(a, b):\n    return a + b\n", f"git:{ref}"),
    )
    monkeypatch.setattr(ci_manifest, "compare_code_versions", _spy)

    res = ci_manifest.run_ci_manifest(
        manifest, workspace_root=tmp_path, registry=_make_fake_registry()
    )
    assert res.ok is True
    assert callable(captured["validate_adapter"])
    for unsafe_adapter in (NimAdapter(), HaskellAsmAdapter()):
        with pytest.raises(SecurityBoundaryError, match="run via CLI or editor directly"):
            captured["validate_adapter"](unsafe_adapter)


def test_compare_implementations_include_mca_forwards_validate_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vice_core import codegen_diff as cd_mod

    seen_validators: list[object] = []
    orig_compile = cd_mod.compile_source

    def _spy(req: CompileRequest, **kwargs: Any) -> Any:
        seen_validators.append(kwargs.get("validate_adapter"))
        if req.compiler_id == "llvm-mca":
            from vice_core.schema import CompilationResult, CompilerInfo

            return CompilationResult.failure(
                compiler=CompilerInfo(id="llvm-mca", executable=""),
                error_kind="compiler_not_found",
                exit_code=127,
                raw_stderr="missing",
            )
        return orig_compile(req, **kwargs)

    monkeypatch.setattr(cd_mod, "compile_source", _spy)
    server = McpServer(
        registry=_make_fake_registry(),
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    resp = _mcp_call(
        server,
        "compare_implementations",
        {
            "code_a": "def f(x):\n    return x + 1\n",
            "code_b": "def f(x):\n    return x + 2\n",
            "compiler_id": "python-dis",
            "include_mca": True,
        },
    )
    assert resp["result"]["isError"] is False
    # 2 main compiles + 2 llvm-mca compiles, all carrying validate_adapter.
    assert len(seen_validators) == 4
    assert all(callable(v) for v in seen_validators)


def test_nim_skips_configs_bounds_reads_and_forwards_callback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_specs: list[CommandSpec] = []
    captured_callbacks: list[object] = []
    payload = ("nop\n" * 60 + "é").encode("utf-8")

    def _fake_run(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        max_output_bytes: int,
        cancel_event: object = None,
        on_process_start: object = None,
    ) -> RunResult:
        captured_specs.append(spec)
        captured_callbacks.append(on_process_start)
        cache_arg = next(a for a in spec.argv if a.startswith("--nimcache:"))
        cache_dir = Path(cache_arg.split(":", 1)[1])
        (cache_dir / "@ma.nim.c.s").write_bytes(payload)
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(no_mod, "run_command_spec", _fake_run)
    nim = NimAdapter(executable_override="/usr/bin/nim")
    req = CompileRequest(
        source_text="proc f() = discard\n",
        source_path="a.nim",
        extra_args=("--mm:orc",),
        max_output_bytes=len(payload) - 1,
    )
    spec = nim.build_command(req, project_args=("-d:danger",))
    for flag in ("--skipParentCfg", "--skipProjCfg", "--skipUserCfg", "-d:danger", "--mm:orc"):
        assert flag in spec.argv

    def _sentinel(_proc: object) -> None:
        return None

    res = nim.execute(req, spec, on_process_start=_sentinel)
    for flag in ("--skipParentCfg", "--skipProjCfg", "--skipUserCfg", "-d:danger", "--mm:orc"):
        assert flag in captured_specs[0].argv
    assert captured_callbacks[0] is _sentinel
    assert res.truncated is True
    assert res.raw_bytes == len(payload) - 1
    assert res.total_bytes == len(payload)
    assert len(res.stdout.encode("utf-8")) <= len(payload) + 4

    # Symlinked cache output must be ignored.
    secret = tmp_path / "secret.s"
    secret.write_text("SECRET_CONTENT\n", encoding="utf-8")

    def _fake_symlink(
        spec: CommandSpec,
        source_text: str,
        *,
        timeout_ms: int,
        max_output_bytes: int,
        cancel_event: object = None,
        on_process_start: object = None,
    ) -> RunResult:
        cache_arg = next(a for a in spec.argv if a.startswith("--nimcache:"))
        cache_dir = Path(cache_arg.split(":", 1)[1])
        try:
            os.symlink(secret, cache_dir / "@ma.nim.c.s")
        except OSError:
            pytest.skip("symlinks unavailable on this platform")
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(no_mod, "run_command_spec", _fake_symlink)
    res_sym = nim.execute(req, spec)
    assert res_sym.stdout == ""

    # Cancelled/timed_out results must not read cached output files.
    for state in ({"cancelled": True}, {"timed_out": True}):

        def _fake_aborted(
            spec: CommandSpec,
            source_text: str,
            *,
            timeout_ms: int,
            max_output_bytes: int,
            cancel_event: object = None,
            on_process_start: object = None,
            _state: dict[str, bool] = state,
        ) -> RunResult:
            cache_arg = next(a for a in spec.argv if a.startswith("--nimcache:"))
            cache_dir = Path(cache_arg.split(":", 1)[1])
            (cache_dir / "@ma.nim.c.s").write_text("SHOULD_NOT_BE_READ\n", encoding="utf-8")
            return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0, **_state)

        monkeypatch.setattr(no_mod, "run_command_spec", _fake_aborted)
        res_aborted = nim.execute(req, spec)
        assert res_aborted.stdout == ""


@pytest.mark.parametrize("compiler_id", ["nim", "haskell", "haskell-core"])
def test_direct_compile_source_still_allows_unsafe_adapters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compiler_id: str,
) -> None:
    reg = _make_fake_registry()
    adapter = reg.get(compiler_id)
    assert adapter is not None

    def _fake_execute(
        self: Any,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: object = None,
        on_process_start: object = None,
    ) -> RunResult:
        return RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

    monkeypatch.setattr(type(adapter), "execute", _fake_execute)
    res = compile_source(
        CompileRequest(source_text="", compiler_id=compiler_id),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    assert res.ok is True
    assert res.compiler.id == compiler_id
