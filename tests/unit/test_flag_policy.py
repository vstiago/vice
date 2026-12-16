"""Tests for the per-adapter compiler flag allowlists (vice_core.flag_policy)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from vice_core.config import CustomCompilerConfig, WorkspaceTrustStore, load_user_compilers
from vice_core.flag_policy import (
    FlagPolicyError,
    adapter_flag_policy,
    check_args,
    is_allowed,
    is_project_relative_path,
    normalize_flag,
    policy_from_user_allowlist,
)
from vice_core.mcp_server import McpServer
from vice_core.registry import CompilerRegistry


@pytest.fixture(scope="module")
def registry(tmp_path_factory: pytest.TempPathFactory) -> CompilerRegistry:
    cfg = tmp_path_factory.mktemp("cfg") / "missing.toml"
    return CompilerRegistry(user_config_path=cfg, load_plugins=False)


def _policy(registry: CompilerRegistry, compiler_id: str) -> Any:
    adapter = registry.get(compiler_id)
    assert adapter is not None, compiler_id
    policy = adapter_flag_policy(adapter)
    assert policy is not None, f"{compiler_id} must declare a flag policy"
    return policy


GNU_IDS = ("gcc", "clang", "llvm-ir", "llvm-mca", "preprocess", "objdump", "wasm")

# (adapter ids, argv) pairs that must be rejected. Output redirection, plugin/DLL
# loading, indirect flag files, wrappers and side-channel file writes.
REJECTED: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (GNU_IDS, ("-o", "out.s")),
    (GNU_IDS, ("-ofoo",)),
    (GNU_IDS, ("-objfoo",)),
    (GNU_IDS, ("--output=x",)),
    (GNU_IDS, ("--output", "x")),
    (GNU_IDS, ("-wrapper", "/bin/sh,-c,true")),
    (GNU_IDS, ("-fplugin=./x.so",)),
    (GNU_IDS, ("-fpass-plugin=x.so",)),
    (GNU_IDS, ("--specs=/tmp/s",)),
    (GNU_IDS, ("-specs=/tmp/s",)),
    (GNU_IDS, ("-B/tmp/x",)),
    (GNU_IDS, ("-B", "/tmp/x")),
    (GNU_IDS, ("-MD", "-MF", "deps.d")),
    (GNU_IDS, ("-MF", "deps.d")),
    (GNU_IDS, ("-save-temps",)),
    (GNU_IDS, ("-save-temps=cwd",)),
    (GNU_IDS, ("-save-temps=obj",)),
    (GNU_IDS, ("-dumpdir", "x")),
    (GNU_IDS, ("-aux-info", "x")),
    (GNU_IDS, ("-fdump-tree-all",)),
    (GNU_IDS, ("-fdump-rtl-all",)),
    (GNU_IDS, ("--config=x.cfg",)),
    (GNU_IDS, ("--config", "x.cfg")),
    (GNU_IDS, ("-Xclang", "-load")),
    (GNU_IDS, ("-mllvm", "-x")),
    (GNU_IDS, ("-ftime-trace=x",)),
    (GNU_IDS, ("-ftime-trace",)),
    (GNU_IDS, ("-foptimization-record-file=x",)),
    (GNU_IDS, ("-fcrash-diagnostics-dir=x",)),
    (GNU_IDS, ("-serialize-diagnostics", "x")),
    (GNU_IDS, ("-Wl,-x",)),
    (GNU_IDS, ("-Wa,-x",)),
    (GNU_IDS, ("-Wp,-MD,x",)),
    (GNU_IDS, ("-Xlinker", "x")),
    (GNU_IDS, ("-include", "/etc/passwd")),
    (GNU_IDS, ("-I/etc",)),
    (GNU_IDS, ("-I", "../outside")),
    (GNU_IDS, ("-isystem", "C:\\x")),
    (GNU_IDS, ("@args.rsp",)),
    (GNU_IDS, ("-O2\n-o",)),
    (GNU_IDS, ("-fprofile-generate=x",)),
    (GNU_IDS, ("-fprofile-use=x",)),
    (("msvc",), ("/Fofoo.obj",)),
    (("msvc",), ("-Fofoo.obj",)),
    (("msvc",), ("-Fa", "x")),
    (("msvc",), ("-Fe", "x")),
    (("msvc",), ("-Fdx.pdb",)),
    (("msvc",), ("/Fix",)),
    (("msvc",), ("/Fpx",)),
    (("msvc",), ("/FRx",)),
    (("msvc",), ("/Frx",)),
    (("msvc",), ("/Fmx",)),
    (("msvc",), ("/doc",)),
    (("msvc",), ("/sourceDependencies", "x")),
    (("msvc",), ("/analyze:plugin", "x.dll")),
    (("msvc",), ("/analyze:pluginx.dll",)),
    (("msvc",), ("/B1", "x.dll")),
    (("msvc",), ("/B1x.dll",)),
    (("msvc",), ("/I", "C:\\Windows")),
    (("msvc",), ("@x.rsp",)),
    (("java",), ("-J-javaagent:x.jar",)),
    (("java",), ("-Xplugin:x",)),
    (("java",), ("-processor", "x")),
    (("java",), ("-processorpath", "x")),
    (("java",), ("--processor-path", "x")),
    (("java",), ("--processor-module-path", "x")),
    (("java",), ("-proc:full",)),
    (("java",), ("-cp", "evil.jar")),
    (("java",), ("-classpath", "evil.jar")),
    (("java",), ("--class-path", "evil.jar")),
    (("java",), ("-Xstdout", "x")),
    (("java",), ("-s", "x")),
    (("java",), ("-h", "x")),
    (("java",), ("-d", "x")),
    (("rustc",), ("--emit=asm=x",)),
    (("rustc",), ("--emit", "llvm-ir=x")),
    (("rustc",), ("--extern", "m=/tmp/libx.so")),
    (("rustc",), ("-C", "linker=/bin/sh")),
    (("rustc",), ("-Clinker=/bin/sh",)),
    (("rustc",), ("--codegen", "linker=x")),
    (("rustc",), ("-L", "/tmp")),
    (("rustc",), ("-o", "x")),
    (("rustc",), ("--out-dir", "x")),
    (("rustc",), ("--target", "/tmp/x.json")),
    (("rustc",), ("-Z", "x")),
    (("zig",), ("-femit-llvm-ir=x",)),
    (("zig",), ("-femit-h=x",)),
    (("zig",), ("-femit-docs=x",)),
    (("zig",), ("-femit-llvm-bc=x",)),
    (("zig",), ("-femit-bin=x",)),
    (("zig",), ("-femit-asm=x",)),
    (("go",), ("-cpuprofile", "x")),
    (("go",), ("-memprofile", "x")),
    (("go",), ("-trace", "x")),
    (("go",), ("-asmhdr", "x")),
    (("go",), ("-linkobj", "x")),
    (("go",), ("-blockprofile", "x")),
    (("go",), ("-mutexprofile", "x")),
    (("go",), ("-o", "x")),
    (("python-dis", "python-ast", "sqlite"), ("-o", "x")),
    (("python-dis", "python-ast", "sqlite"), ("--anything",)),
]

ACCEPTED: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (GNU_IDS, ("-O0",)),
    (GNU_IDS, ("-O2", "-g", "-std=c++20", "-march=native", "-mtune=generic")),
    (GNU_IDS, ("-Os", "-Oz", "-Ofast", "-g0", "-gdwarf-5")),
    (GNU_IDS, ("-DNDEBUG", "-D", "FOO=1", "-UBAR", "-DX(a)=a")),
    (GNU_IDS, ("-Iinclude", "-I", "src/inc", "-isystem", "third_party")),
    (GNU_IDS, ("-Wall", "-Wextra", "-Werror=return-type", "-Wno-unused", "-w")),
    (GNU_IDS, ("-fno-exceptions", "-fno-rtti", "-funroll-loops", "-fPIC", "-ffast-math")),
    (GNU_IDS, ("-fsanitize=address", "-fvisibility=hidden", "-flto=thin")),
    (GNU_IDS, ("-mavx2", "-mno-sse4.2", "-m64", "-mfma", "-mno-red-zone")),
    (GNU_IDS, ("--target=aarch64-linux-gnu", "-target", "x86_64-pc-windows-msvc")),
    (GNU_IDS, ("-x", "c++", "-pedantic", "-pthread")),
    (("clang", "llvm-mca"), ("-Rpass=.*", "-Rpass-missed=inline")),
    (("llvm-mca",), ("-mcpu=skylake", "-timeline", "-iterations=100")),
    (("preprocess",), ("-dM", "-P")),
    (("msvc",), ("/O2", "/Ox", "-O2", "/std:c++20", "/EHsc", "/W4", "/permissive-")),
    (("msvc",), ("/DNDEBUG", "-DFOO=1", "/I", "include", "/arch:AVX2", "/GS-", "/Zc:__cplusplus")),
    (("java",), ("-g", "-g:none", "--release", "21", "--release=17", "-Xlint:all")),
    (("java",), ("-parameters", "-proc:none", "-encoding", "UTF-8", "-nowarn")),
    (("rustc",), ("-O", "-C", "opt-level=3", "-Copt-level=2", "-C", "target-cpu=native")),
    (("rustc",), ("--edition=2021", "--edition", "2024", "--target", "aarch64-unknown-linux-gnu")),
    (("rustc",), ("-C", "panic=abort", "-A", "dead_code", "--cfg", "feature")),
    (("go",), ("-N", "-l", "-B", "-lang=go1.22")),
    (("zig",), ("-O", "ReleaseFast", "-OReleaseSmall", "-target", "x86_64-linux", "-fstrip")),
    (("python-dis", "python-ast", "sqlite"), ("-O2",)),
]


def _expand(
    cases: list[tuple[tuple[str, ...], tuple[str, ...]]],
) -> list[Any]:
    return [
        pytest.param(cid, args, id=f"{cid}:{' '.join(args)!r}")
        for ids, args in cases
        for cid in ids
    ]


@pytest.mark.parametrize(("compiler_id", "args"), _expand(REJECTED))
def test_dangerous_flags_are_rejected(
    registry: CompilerRegistry, compiler_id: str, args: tuple[str, ...]
) -> None:
    policy = _policy(registry, compiler_id)
    with pytest.raises(FlagPolicyError):
        check_args(args, policy, source="MCP request")


@pytest.mark.parametrize(("compiler_id", "args"), _expand(ACCEPTED))
def test_common_safe_flags_are_accepted(
    registry: CompilerRegistry, compiler_id: str, args: tuple[str, ...]
) -> None:
    check_args(args, _policy(registry, compiler_id))


def test_every_builtin_adapter_declares_a_policy(registry: CompilerRegistry) -> None:
    for desc in registry.list_compilers():
        adapter = registry.get(desc.id)
        assert adapter is not None
        assert adapter_flag_policy(adapter) is not None, desc.id


def test_normalization_and_path_helpers() -> None:
    assert normalize_flag("--target=x", "gnu") == "-target=x"
    assert normalize_flag("-O2", "gnu") == "-O2"
    assert normalize_flag("-Fo", "msvc") == "/Fo"
    assert normalize_flag("--x", "raw") == "--x"
    assert is_project_relative_path("include/x")
    for bad in ("/abs", "\\\\unc\\share", "C:\\x", "c:x", "a/../../b", "..", "~/x", "-Ix", ""):
        assert not is_project_relative_path(bad), bad


def test_no_policy_rejects_any_flag_but_allows_empty() -> None:
    check_args((), None)
    assert not is_allowed(("-O2",), None)


def test_user_allowlist_policy_exact_and_prefix() -> None:
    policy = policy_from_user_allowlist("mycc", ["-O2", "--opt=*"])
    assert is_allowed(("-O2", "--opt=fast"), policy)
    assert not is_allowed(("-O3",), policy)
    assert not is_allowed(("@x.rsp",), policy)


# ---------------------------------------------------------------------------
# Custom compilers (compilers.toml opt-in)
# ---------------------------------------------------------------------------


def test_custom_compiler_requires_mcp_allowed_args_opt_in(tmp_path: Path) -> None:
    cfg = tmp_path / "compilers.toml"
    cfg.write_text(
        "[compilers.plain]\n"
        'executable = "cc"\n'
        "[compilers.optin]\n"
        'executable = "cc"\n'
        'mcp_allowed_args = ["-O2", "-march=*"]\n',
        encoding="utf-8",
    )
    loaded = {c.id: c for c in load_user_compilers(cfg)}
    assert loaded["plain"].mcp_allowed_args is None
    assert loaded["optin"].mcp_allowed_args == ("-O2", "-march=*")

    reg = CompilerRegistry(user_config_path=cfg, load_plugins=False)
    plain = reg.get("plain")
    optin = reg.get("optin")
    assert plain is not None and optin is not None
    assert adapter_flag_policy(plain) is None
    assert not is_allowed(("-O2",), adapter_flag_policy(plain))
    assert is_allowed(("-O2", "-march=native"), adapter_flag_policy(optin))
    assert not is_allowed(("-o", "x"), adapter_flag_policy(optin))


def test_custom_compiler_mcp_allowed_args_must_be_string_list(tmp_path: Path) -> None:
    cfg = tmp_path / "compilers.toml"
    cfg.write_text(
        '[compilers.bad]\nexecutable = "cc"\nmcp_allowed_args = "-O2"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="mcp_allowed_args"):
        load_user_compilers(cfg)
    assert CustomCompilerConfig(id="x", name="x", executable="cc").mcp_allowed_args is None


# ---------------------------------------------------------------------------
# MCP end-to-end (offline: rejection happens before any compiler runs)
# ---------------------------------------------------------------------------


def _mcp_call(srv: McpServer, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    out = io.BytesIO()
    msg = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    srv.handle_line((json.dumps(msg) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


_SRC = "int f(int x) { return x * 2; }\n"


def _tool_calls(bad: list[str]) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("compile_code", {"source_text": _SRC, "compiler_id": "gcc", "extra_args": bad}),
        ("compile_code", {"source_text": _SRC, "filetype": "c", "extra_args": bad}),
        (
            "compare_compilers",
            {"source_text": _SRC, "left_compiler": "gcc", "left_args": bad},
        ),
        (
            "compare_compilers",
            {"source_text": _SRC, "right_compiler": "gcc", "left_args": ["-O0"], "right_args": bad},
        ),
        (
            "compare_implementations",
            {"code_a": _SRC, "code_b": _SRC, "compiler_id": "gcc", "extra_args": bad},
        ),
        (
            "analyze_performance",
            {"source_text": _SRC, "compiler_id": "gcc", "extra_args": bad},
        ),
    ]


@pytest.mark.parametrize(
    "bad",
    [["-wrapper", "/bin/sh,-c,true"], ["-fpass-plugin=x.so"], ["--specs=x"], ["-objfoo"]],
)
def test_mcp_rejects_disallowed_flags_through_every_tool(tmp_path: Path, bad: list[str]) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))
    for name, arguments in _tool_calls(bad):
        resp = _mcp_call(srv, name, arguments)
        if "result" in resp:
            # Only acceptable when no compiler at all is available for auto routing.
            assert resp["result"]["isError"] is True, (name, resp)
            assert "compiler_not_found" in json.dumps(resp["result"]), (name, resp)
            continue
        assert resp["error"]["code"] == -32602, (name, resp)
        assert "Disallowed compiler flag" in resp["error"]["message"]


def test_mcp_rejects_flags_for_custom_compiler_without_opt_in(tmp_path: Path) -> None:
    cfg = tmp_path / "compilers.toml"
    cfg.write_text('[compilers.mine]\nexecutable = "definitely-missing-cc"\n', encoding="utf-8")
    reg = CompilerRegistry(user_config_path=cfg, load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))
    resp = _mcp_call(
        srv, "compile_code", {"source_text": _SRC, "compiler_id": "mine", "extra_args": ["-O2"]}
    )
    assert resp["error"]["code"] == -32602
    # Without extra args the (missing) compiler is simply attempted.
    ok = _mcp_call(srv, "compile_code", {"source_text": _SRC, "compiler_id": "mine"})
    assert "result" in ok


def test_mcp_source_path_must_stay_inside_workspace_root(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    srv = McpServer(
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        workspace_root=root,
    )
    for outside in (str(tmp_path / "other" / "x.py"), "../x.py", "sub/../../x.py"):
        resp = _mcp_call(
            srv,
            "compile_code",
            {"source_text": "x = 1\n", "compiler_id": "python-dis", "source_path": outside},
        )
        assert resp["error"]["code"] == -32602, outside
        assert "workspace root" in resp["error"]["message"]

    inside = _mcp_call(
        srv,
        "compile_code",
        {"source_text": "x = 1\n", "compiler_id": "python-dis", "source_path": "pkg/x.py"},
    )
    assert inside["result"]["isError"] is False
