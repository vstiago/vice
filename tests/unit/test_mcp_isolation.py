"""Unit tests for McpServer default isolation, symlink refusal & mode gates (#341)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from vice_core import cli
from vice_core import mcp_server as mcp_mod
from vice_core.flag_policy import GNU_CC_POLICY, FlagPolicyError
from vice_core.mcp_server import ERR_INVALID_PARAMS, McpServer, clear_trust_exec_env
from vice_core.registry import CompilerRegistry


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


def test_mcp_default_isolation_plugins_trust_and_workspace_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_load_plugins: list[bool] = []
    orig_reg = mcp_mod.CompilerRegistry

    def _spy_reg(*args: Any, **kwargs: Any) -> CompilerRegistry:
        seen_load_plugins.append(bool(kwargs.get("load_plugins", True)))
        return orig_reg(user_config_path=Path(os.devnull), load_plugins=False)

    monkeypatch.setattr(mcp_mod, "CompilerRegistry", _spy_reg)

    srv_default = McpServer()
    assert seen_load_plugins == [False]
    assert str(srv_default._trust_store.path) == os.devnull
    assert srv_default._workspace_root == Path.cwd().resolve()

    srv_plugins = McpServer(allow_plugins=True)
    assert seen_load_plugins == [False, True]
    assert str(srv_plugins._trust_store.path) == os.devnull


def test_cli_mcp_allow_plugins_and_clears_trust_exec_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VICE_ML_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_DOTNET_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_JULIA_TRUST_EXEC", "1")
    monkeypatch.setenv("VICE_KEEP_ME", "yes")

    captured: dict[str, Any] = {}

    class _FakeMcpServer:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        def serve_stdio(self) -> int:
            return 0

    monkeypatch.setattr(cli, "McpServer", _FakeMcpServer)

    rc_default = cli.main(["mcp", "--workspace-root", str(tmp_path)])
    assert rc_default == 0
    assert captured["allow_plugins"] is False
    assert captured["workspace_root"] == str(tmp_path)
    assert "VICE_ML_TRUST_EXEC" not in os.environ
    assert "VICE_DOTNET_TRUST_EXEC" not in os.environ
    assert "VICE_JULIA_TRUST_EXEC" not in os.environ
    assert os.environ["VICE_KEEP_ME"] == "yes"

    captured.clear()
    rc_allow = cli.main(["mcp", "--workspace-root", str(tmp_path), "--allow-plugins"])
    assert rc_allow == 0
    assert captured["allow_plugins"] is True


def test_clear_trust_exec_env_returns_removed_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VICE_CUSTOM_TRUST_EXEC", "1")
    monkeypatch.setenv("vice_lower_trust_exec", "1")
    monkeypatch.setenv("VICE_UNRELATED", "ok")
    removed = clear_trust_exec_env()
    assert "VICE_CUSTOM_TRUST_EXEC" in removed
    assert "vice_lower_trust_exec" in removed
    assert "VICE_CUSTOM_TRUST_EXEC" not in os.environ
    assert "vice_lower_trust_exec" not in os.environ
    assert os.environ["VICE_UNRELATED"] == "ok"

    monkeypatch.setenv("VICE_ML_TRUST_EXEC", "1")
    srv = McpServer()
    monkeypatch.setattr(srv, "serve", lambda inp, out: 0)
    assert srv.serve_stdio() == 0
    assert "VICE_ML_TRUST_EXEC" not in os.environ


def test_mcp_inspect_binary_confinement_without_symlinks(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    inside_dir = ws / "subdir"
    inside_dir.mkdir()
    srv = McpServer(workspace_root=ws)

    resp_dir = _mcp_call(srv, "inspect_binary", {"path": str(inside_dir)})
    assert resp_dir["error"]["code"] == ERR_INVALID_PARAMS
    assert "regular file" in resp_dir["error"]["message"].lower()

    resp_esc = _mcp_call(srv, "inspect_binary", {"path": "../missing.o"})
    assert resp_esc["error"]["code"] == ERR_INVALID_PARAMS
    assert "outside" in resp_esc["error"]["message"].lower()


def test_mcp_inspect_binary_and_profile_hotspots_refuse_symlinks(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    real_bin = tmp_path / "real.o"
    real_bin.write_bytes(b"\x7fELF")
    sym_bin = ws / "link.o"
    try:
        os.symlink(real_bin, sym_bin)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    prof = ws / "sample.csv"
    prof.write_text("symbol,samples\nfoo,10\n", encoding="utf-8")

    srv = McpServer(workspace_root=ws)

    resp_sym = _mcp_call(srv, "inspect_binary", {"path": str(sym_bin)})
    assert resp_sym["error"]["code"] == ERR_INVALID_PARAMS
    assert "symlink" in resp_sym["error"]["message"].lower()

    resp_prof = _mcp_call(
        srv,
        "profile_hotspots",
        {"path": "sample.csv", "binary_path": str(sym_bin), "format": "csv"},
    )
    assert resp_prof["error"]["code"] == ERR_INVALID_PARAMS
    assert "symlink" in resp_prof["error"]["message"].lower()


def test_mcp_inspect_binary_allows_regular_file_under_symlinked_workspace_root(
    tmp_path: Path,
) -> None:
    real_ws = tmp_path / "real_ws"
    real_ws.mkdir()
    foo = real_ws / "foo.o"
    foo.write_bytes(b"\x7fELF")
    link_ws = tmp_path / "link_ws"
    try:
        os.symlink(real_ws, link_ws)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    srv = McpServer(workspace_root=link_ws)
    # Regular file reached through symlinked workspace root resolves inside root.
    assert srv._confine_regular_file(str(link_ws / "foo.o"), field_name="path") == str(
        foo.resolve()
    )
    resp_esc = _mcp_call(srv, "inspect_binary", {"path": "../missing.o"})
    assert resp_esc["error"]["code"] == ERR_INVALID_PARAMS
    assert "outside" in resp_esc["error"]["message"].lower()


@pytest.mark.parametrize("compiler_id", ["preprocess", "pp", "cpp-e"])
def test_mcp_disables_preprocess_and_reports_in_list_compilers(
    tmp_path: Path, compiler_id: str
) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, workspace_root=tmp_path)

    resp = _mcp_call(
        srv, "compile_code", {"source_text": "int x = 1;\n", "compiler_id": compiler_id}
    )
    assert resp["error"]["code"] == ERR_INVALID_PARAMS
    assert "Adapter 'preprocess' is disabled" in resp["error"]["message"]

    listed = _mcp_call(srv, "list_compilers", {})
    by_id = {c["id"]: c for c in listed["result"]["structuredContent"]["compilers"]}
    assert by_id["preprocess"]["safe_for_untrusted"] is False


@pytest.mark.parametrize(
    "bad_args",
    [
        ("-x", "assembler"),
        ("-x", "assembler-with-cpp"),
        ("-xassembler",),
        ("-xassembler-with-cpp",),
        ("-x=assembler",),
        ("--x=assembler",),
        ("--x", "assembler"),
        ("-x", "ASSEMBLER"),
    ],
)
def test_mcp_rejects_assembler_input_modes(tmp_path: Path, bad_args: tuple[str, ...]) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, workspace_root=tmp_path)

    resp = _mcp_call(
        srv,
        "compile_code",
        {"source_text": "", "compiler_id": "gcc", "extra_args": list(bad_args)},
    )
    assert resp["error"]["code"] == ERR_INVALID_PARAMS
    assert "Disallowed compiler flag" in resp["error"]["message"]

    with pytest.raises(FlagPolicyError):
        mcp_mod._validate_mcp_extra_args(bad_args, GNU_CC_POLICY)

    # Normal C/C++ language modes remain allowed.
    mcp_mod._validate_mcp_extra_args(("-x", "c++"), GNU_CC_POLICY)
    mcp_mod._validate_mcp_extra_args(("-xc",), GNU_CC_POLICY)
