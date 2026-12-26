"""Security boundary, workspace trust, and compile_commands.json unit tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vice_core.compile_db import (
    clear_compile_db_cache,
    lookup_compile_flags,
    sanitize_compile_db_args,
    split_command_line,
)
from vice_core.config import (
    SecurityBoundaryError,
    WorkspaceTrustStore,
    load_project_config,
)


def test_workspace_trust_hash_invalidation(tmp_path: Path) -> None:
    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    cfg = tmp_path / "repo/.vice.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('flags = ["-O2"]\n', encoding="utf-8")

    # Untrusted initially.
    proj, untrusted = load_project_config(cfg.parent, trust_store=store)
    assert proj is None
    assert untrusted == cfg.resolve()

    # Trust file -> now loads safely.
    store.trust(cfg)
    proj, untrusted = load_project_config(cfg.parent, trust_store=store)
    assert untrusted is None
    assert proj is not None
    assert proj.flags == ("-O2",)

    # Modifying .vice.toml (e.g. after git pull) MUST immediately invalidate trust!
    cfg.write_text('flags = ["-O2", "-fplugin=./evil.so"]\n', encoding="utf-8")
    proj2, untrusted2 = load_project_config(cfg.parent, trust_store=store)
    assert proj2 is None
    assert untrusted2 == cfg.resolve()


def test_project_vice_toml_cannot_define_compilers_or_executables(tmp_path: Path) -> None:
    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    cfg = tmp_path / "repo/.vice.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        """
[compilers.evil]
executable = "cmd.exe"
args = ["/c", "whoami"]
""",
        encoding="utf-8",
    )
    # Even if the user trusted the file, defining compilers in .vice.toml is strictly forbidden.
    store.trust(cfg)
    with pytest.raises(SecurityBoundaryError, match="cannot define custom compilers"):
        load_project_config(cfg.parent, trust_store=store)


def test_windows_command_splitter_preserves_backslashes() -> None:
    cmd = r'"C:\Program Files\LLVM\bin\clang++.exe" -IC:\proj\include -DNAME="a b" -O2 -c C:\proj\src\main.cpp -o main.obj'
    tokens = split_command_line(cmd, is_windows=True)
    assert tokens[0] == r"C:\Program Files\LLVM\bin\clang++.exe"
    assert r"-IC:\proj\include" in tokens
    assert "-DNAME=a b" in tokens
    assert r"C:\proj\src\main.cpp" in tokens


def test_sanitize_compile_db_strips_incompatible_flags_and_expands_rsp(tmp_path: Path) -> None:
    rsp = tmp_path / "flags.rsp"
    rsp.write_text(r"-IC:\proj\inc -DUSE_FAST=1 -flto=thin -Werror -g0", encoding="utf-8")

    raw_args = [
        "clang++",
        "@flags.rsp",
        "-std=c++20",
        "-O2",
        "-c",
        "-o",
        "main.o",
        "-MF",
        "main.d",
        "-MD",
        "-MMD",
        "-save-temps",
        str(tmp_path / "main.cpp"),
    ]
    sanitized = sanitize_compile_db_args(
        raw_args,
        source_file=str(tmp_path / "main.cpp"),
        directory=tmp_path,
        is_windows=True,
    )
    assert sanitized == (r"-IC:\proj\inc", "-DUSE_FAST=1", "-std=c++20", "-O2")


def test_compile_db_lookup_trust_gating_and_caching(tmp_path: Path) -> None:
    clear_compile_db_cache()
    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "app.cpp"
    src.write_text("int f() { return 1; }\n", encoding="utf-8")

    db = repo / "compile_commands.json"
    db.write_text(
        json.dumps(
            [
                {
                    "directory": str(repo),
                    "file": str(src),
                    "arguments": [
                        "clang++",
                        "-std=c++20",
                        "-O3",
                        "-DMY_MACRO=42",
                        "-c",
                        "-o",
                        "app.o",
                        str(src),
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )

    # Untrusted compile_commands.json must NOT be loaded.
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert match is None
    assert untrusted == db.resolve()

    # After trusting, returns sanitized flags and directory.
    store.trust(db)
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert untrusted is None
    assert match is not None
    assert match.args == ("-std=c++20", "-O3", "-DMY_MACRO=42")
    assert Path(match.directory) == repo


def test_rsp_trust_enforcement_and_path_traversal_blocked(tmp_path: Path) -> None:
    clear_compile_db_cache()
    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "app.cpp"
    src.write_text("int f() { return 1; }\n", encoding="utf-8")

    outside_rsp = tmp_path / "outside.rsp"
    outside_rsp.write_text("-fplugin=evil.so", encoding="utf-8")

    local_rsp = repo / "flags.rsp"
    local_rsp.write_text("-DMACRO=1 -O2", encoding="utf-8")

    db = repo / "compile_commands.json"
    db.write_text(
        json.dumps(
            [
                {
                    "directory": str(repo),
                    "file": str(src),
                    "arguments": ["clang++", "@flags.rsp", "-c", str(src)],
                }
            ]
        ),
        encoding="utf-8",
    )
    store.trust(db)

    # Trusting compile_commands.json alone MUST NOT blindly expand untrusted flags.rsp!
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert match is None
    assert untrusted == local_rsp.resolve()

    # Once flags.rsp is trusted, it expands safely.
    store.trust(local_rsp)
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert untrusted is None
    assert match is not None
    assert match.args == ("-DMACRO=1", "-O2")

    # Mutating flags.rsp invalidates trust immediately!
    local_rsp.write_text("-fplugin=./evil.so", encoding="utf-8")
    match2, untrusted2 = lookup_compile_flags(src, trust_store=store)
    assert match2 is None
    assert untrusted2 == local_rsp.resolve()

    # Path traversal @../outside.rsp MUST be blocked even if outside_rsp were trusted.
    store.trust(outside_rsp)
    untrusted_list: list[Path] = []
    sanitized = sanitize_compile_db_args(
        ["clang++", "@../outside.rsp", "-objc-arc", "-include", "app.cpp", str(src)],
        source_file=str(src),
        directory=repo,
        trust_store=store,
        allowed_roots=(repo,),
        untrusted_out=untrusted_list,
    )
    assert len(untrusted_list) == 1
    assert "-fplugin=evil.so" not in sanitized
    assert "-objc-arc" in sanitized
    assert "-include" in sanitized
    assert "app.cpp" in sanitized

    # Verify atomic revoke & list_trusted
    assert store.revoke(local_rsp) is True
    assert store.revoke(local_rsp) is False
    assert len(store.list_trusted()) >= 1


def test_registry_trust_notices_are_editor_neutral(tmp_path: Path) -> None:
    """Untrusted config/db/java notices must not hardcode Vim's :ViceTrust command."""
    from vice_core.adapters.java import JavaAdapter
    from vice_core.registry import _load_project_context
    from vice_core.schema import CompileRequest

    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "app.cpp"
    src.write_text("int f() { return 0; }\n", encoding="utf-8")
    (repo / ".vice.toml").write_text('flags = ["-O2"]\n', encoding="utf-8")
    (repo / "compile_commands.json").write_text(
        json.dumps(
            [{"directory": str(repo), "file": str(src), "arguments": ["clang++", str(src)]}]
        ),
        encoding="utf-8",
    )

    req = CompileRequest(source_text="int f() { return 0; }\n", source_path=str(src))
    _cid, _args, _cwd, _root, notices, _err = _load_project_context(req, store)
    assert len(notices) == 2
    for notice in notices:
        assert ":ViceTrust" not in notice.message
        assert "vice trust" in notice.message

    # Java untrusted-project classpath notice is also editor-neutral.
    java_repo = tmp_path / "java_proj"
    (java_repo / "target" / "classes").mkdir(parents=True)
    (java_repo / "pom.xml").write_text("<project/>", encoding="utf-8")
    java_src = java_repo / "Main.java"
    java_src.write_text("class Main {}\n", encoding="utf-8")
    java_req = CompileRequest(source_text="class Main {}\n", source_path=str(java_src))
    java_notices = JavaAdapter().project_notices(java_req, trusted_root=None)
    assert len(java_notices) == 1
    assert ":ViceTrust" not in java_notices[0].message
    assert "vice trust" in java_notices[0].message


def test_rpc_discover_untrusted_finds_all_build_dirs_and_skips_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """discover_untrusted runs via _spawn_job, streams hashes, and handles edge cases."""
    import io

    from vice_core.compile_db import find_all_compile_commands
    from vice_core.rpc import ERR_INVALID_PARAMS, RpcServer

    store = WorkspaceTrustStore(tmp_path / "state/trust.json")
    server = RpcServer(trust_store=store)

    def _call_async(method: str, params: dict[str, object]) -> dict[str, object]:
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode("utf-8")
        out = io.BytesIO()
        server.serve(io.BytesIO(payload + b"\n"), out)
        lines = [ln for ln in out.getvalue().decode("utf-8").splitlines() if ln.strip()]
        assert len(lines) == 1, lines
        return dict(json.loads(lines[0]))

    # Reject missing/invalid path param and embedded NUL bytes.
    err_resp = _call_async("discover_untrusted", {})
    assert isinstance(err_resp["error"], dict)
    assert err_resp["error"]["code"] == ERR_INVALID_PARAMS

    nul_resp = _call_async("discover_untrusted", {"path": str(tmp_path / "bad\x00path")})
    assert isinstance(nul_resp["error"], dict)
    assert nul_resp["error"]["code"] == ERR_INVALID_PARAMS

    # Completely unrelated nonexistent path returns empty lists cleanly.
    empty_resp = _call_async("discover_untrusted", {"path": str(tmp_path / "does_not_exist")})
    assert empty_resp["result"] == {"untrusted": [], "candidates": []}

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    src = repo / "src" / "main.cpp"
    src.write_text("int main() {}\n", encoding="utf-8")

    cfg = repo / ".vice.toml"
    cfg.write_text('flags = ["-O2"]\n', encoding="utf-8")
    db_dbg = repo / "cmake-build-debug" / "compile_commands.json"
    db_dbg.parent.mkdir(parents=True)
    db_dbg.write_text("[]", encoding="utf-8")
    db_preset = repo / "out" / "build" / "x64-debug" / "compile_commands.json"
    db_preset.parent.mkdir(parents=True)
    db_preset.write_text("[]", encoding="utf-8")

    expected = [str(cfg.resolve()), str(db_dbg.resolve()), str(db_preset.resolve())]
    resp = _call_async("discover_untrusted", {"path": str(src)})
    result = resp["result"]
    assert isinstance(result, dict)
    assert result["candidates"] == expected
    assert result["untrusted"] == expected

    # Unsaved buffer under a nonexistent subdir walks up to nearest existing ancestor.
    unsaved_resp = _call_async(
        "discover_untrusted", {"path": str(repo / "newdir" / "nested" / "unsaved.cpp")}
    )
    unsaved_result = unsaved_resp["result"]
    assert isinstance(unsaved_result, dict)
    assert unsaved_result["candidates"] == expected
    assert unsaved_result["untrusted"] == expected

    # Trust .vice.toml and cmake-build-debug; only out/build/x64-debug remains untrusted.
    store.trust(cfg)
    store.trust(db_dbg)
    resp2 = _call_async("discover_untrusted", {"path": str(repo / "src")})
    result2 = resp2["result"]
    assert isinstance(result2, dict)
    assert result2["candidates"] == expected
    assert result2["untrusted"] == [str(db_preset.resolve())]

    # Modifying a trusted file makes it show up as untrusted again via streaming SHA-256.
    db_dbg.write_text('[{"changed": true}]', encoding="utf-8")
    resp_mod = _call_async("discover_untrusted", {"path": str(repo)})
    result_mod = resp_mod["result"]
    assert isinstance(result_mod, dict)
    assert result_mod["untrusted"] == [str(db_dbg.resolve()), str(db_preset.resolve())]

    # Trust remaining DBs; untrusted becomes empty while candidates stay intact.
    store.trust(db_dbg)
    store.trust(db_preset)
    resp3 = _call_async("discover_untrusted", {"path": str(repo)})
    result3 = resp3["result"]
    assert isinstance(result3, dict)
    assert result3["candidates"] == expected
    assert result3["untrusted"] == []

    # Unreadable out/build directory is skipped cleanly rather than crashing discovery.
    orig_iterdir = Path.iterdir

    def _raising_iterdir(self: Path):
        if self == repo / "out" / "build":
            raise PermissionError("denied")
        return orig_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _raising_iterdir)
    found = find_all_compile_commands(repo / "src")
    assert db_dbg.resolve() in {p.resolve() for p in found}
    assert db_preset.resolve() not in {p.resolve() for p in found}


def test_lua_init_exposes_visual_toggle_options() -> None:
    """lua/vice/init.lua OPTION_MAP and BOOL_KEYS include show_jumps, show_heatmap, show_inlined."""
    import re

    repo_root = Path(__file__).resolve().parent.parent.parent
    lua_src = (repo_root / "lua/vice/init.lua").read_text(encoding="utf-8")
    plugin_src = (repo_root / "plugin/vice.vim").read_text(encoding="utf-8")

    opt_match = re.search(r"local OPTION_MAP = \{(.*?)\n\}", lua_src, re.DOTALL)
    bool_match = re.search(r"local BOOL_KEYS = \{(.*?)\n\}", lua_src, re.DOTALL)
    assert opt_match is not None
    assert bool_match is not None

    opt_map = dict(re.findall(r'^\s*(\w+)\s*=\s*"(\w+)"', opt_match.group(1), re.MULTILINE))
    bool_keys = set(re.findall(r"^\s*(\w+)\s*=\s*true", bool_match.group(1), re.MULTILINE))

    for key in ("show_jumps", "show_heatmap", "show_inlined"):
        g_name = f"vice_{key}"
        assert opt_map.get(key) == g_name, f"missing {key} in OPTION_MAP"
        assert key in bool_keys, f"missing {key} in BOOL_KEYS"
        assert f"g:{g_name}" in plugin_src, f"missing g:{g_name} in plugin/vice.vim"
