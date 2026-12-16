"""Mock-based demangler tests (#172): Mach-O ``__Z``, Rust v0 regex, LRU, dbghelp, tool parsing."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from vice_core import demangle as dm
from vice_core.demangle import Demangler, detect_abi, is_mangled


def _proc(stdout: str, returncode: int = 0) -> Any:
    return SimpleNamespace(stdout=stdout.encode("utf-8"), stderr=b"", returncode=returncode)


# --- prefixes --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "mangled", "abi"),
    [
        ("_RNvCs1234_4demo3foo", True, "rust"),
        ("_RNvCs1234_4demo3foo.llvm.123", True, "rust"),
        ("_RINvNtC3std3mem8align_ofjE", True, "rust"),
        ("_RtlCaptureContext", False, "auto"),
        ("_Reset", False, "auto"),
        ("_RNamespace", False, "auto"),
        ("__ZN3foo3barEv", True, "itanium"),
        ("___Z3foov_block_invoke", True, "itanium"),
        ("?f@@YAXXZ", True, "msvc"),
        ("", False, "auto"),
    ],
)
def test_prefix_detection(symbol: str, mangled: bool, abi: str) -> None:
    assert is_mangled(symbol) is mangled
    assert detect_abi(symbol) == abi


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("__ZN3foo3barEv", "_ZN3foo3barEv"),
        ("_ZN3foo3barEv", "_ZN3foo3barEv"),
        ("___Z3foov_block_invoke", "___Z3foov_block_invoke"),
        ("____Z3foov_block_invoke", "___Z3foov_block_invoke"),
    ],
)
def test_strip_macho_underscore(symbol: str, expected: str) -> None:
    assert dm._strip_macho_underscore(symbol) == expected


def test_macho_symbols_are_sent_without_extra_underscore(monkeypatch: pytest.MonkeyPatch) -> None:
    dem = Demangler(cpp_filt="c++filt", auto_discover=False)
    sent: list[list[str]] = []

    def fake_exec(_argv: list[str], batch: list[str]) -> list[str]:
        sent.append(list(batch))
        return ["foo::bar()" if s == "_ZN3foo3barEv" else s for s in batch]

    monkeypatch.setattr(dem, "_exec_line_tool", fake_exec)
    res = dem.demangle_many(["__ZN3foo3barEv", "__Zbogus"])
    assert sent == [["_ZN3foo3barEv", "_Zbogus"]]
    assert res["__ZN3foo3barEv"] == "foo::bar()"
    # Undemangleable symbols keep their original (Mach-O) spelling.
    assert res["__Zbogus"] == "__Zbogus"


# --- LRU cache -------------------------------------------------------------------------------


def test_cache_is_lru_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dm, "MAX_DEMANGLE_CACHE_ENTRIES", 3)
    dem = Demangler(llvm_cxxfilt="x", auto_discover=False)
    calls: list[list[str]] = []

    def fake_exec(_argv: list[str], batch: list[str]) -> list[str]:
        calls.append(list(batch))
        return [f"d({s})" for s in batch]

    monkeypatch.setattr(dem, "_exec_line_tool", fake_exec)
    dem.demangle_many(["_Z1a", "_Z1b", "_Z1c"])
    dem.demangle_many(["_Z1a"])  # hit: _Z1a becomes most recent
    dem.demangle_many(["_Z1d"])  # evicts _Z1b (least recent), not everything
    assert len(dem._cache) == 3
    assert ("itanium", "_Z1b") not in dem._cache
    assert ("itanium", "_Z1a") in dem._cache
    calls.clear()
    dem.demangle_many(["_Z1a", "_Z1c", "_Z1d"])
    assert calls == []
    dem.clear_cache()
    assert len(dem._cache) == 0


# --- llvm-undname / undname / line tools ----------------------------------------------------


def test_parse_undname_lines_llvm18_echo_format() -> None:
    out = "?f@@YAXXZ\nvoid __cdecl f(void)\n\n?bad\nerror: Invalid mangled name\n\n"
    assert dm._parse_undname_lines(out, ["?f@@YAXXZ", "?bad"]) == ["void __cdecl f(void)", "?bad"]


def test_parse_undname_lines_plain_format_and_mismatch() -> None:
    assert dm._parse_undname_lines("void f(void)\r\n", ["?f@@YAXXZ"]) == ["void f(void)"]
    assert dm._parse_undname_lines("", ["?f@@YAXXZ"]) is None
    assert dm._parse_undname_lines("a\nb\nc\n", ["?f@@YAXXZ"]) is None


def test_llvm_undname_nonzero_exit_still_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        assert argv == ["llvm-undname"] and kwargs["shell"] is False
        return _proc("?f@@YAXXZ\nvoid __cdecl f(void)\n\n?x\nerror: Invalid mangled name\n", 1)

    monkeypatch.setattr(dm.subprocess, "run", fake_run)
    dem = Demangler(llvm_undname="llvm-undname", auto_discover=False)
    assert dem.demangle_many(["?f@@YAXXZ", "?x"]) == {
        "?f@@YAXXZ": "void __cdecl f(void)",
        "?x": "?x",
    }


def test_llvm_undname_oserror_falls_back_to_cxxfilt(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(argv: list[str], **_kw: Any) -> Any:
        if argv[0] == "llvm-undname":
            raise OSError("missing")
        return _proc("void f(void)\n")

    monkeypatch.setattr(dm.subprocess, "run", fake_run)
    dem = Demangler(llvm_undname="llvm-undname", llvm_cxxfilt="llvm-cxxfilt", auto_discover=False)
    assert dem.demangle("?f@@YAXXZ") == "void f(void)"


def test_exec_line_tool_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    dem = Demangler(auto_discover=False)
    monkeypatch.setattr(dm.subprocess, "run", lambda *_a, **_k: _proc("x\n", 1))
    assert dem._exec_line_tool(["t"], ["_Z1a"]) is None
    monkeypatch.setattr(dm.subprocess, "run", lambda *_a, **_k: _proc("x\ny\n"))
    assert dem._exec_line_tool(["t"], ["_Z1a"]) is None
    monkeypatch.setattr(dm.subprocess, "run", lambda *_a, **_k: _proc("\r\n"))
    assert dem._exec_line_tool(["t"], ["_Z1a"]) == ["_Z1a"]

    def boom(*_a: Any, **_k: Any) -> Any:
        raise subprocess.TimeoutExpired("t", 5.0)

    monkeypatch.setattr(dm.subprocess, "run", boom)
    assert dem._exec_line_tool(["t"], ["_Z1a"]) is None


def test_exec_undname_parses_and_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def fake_run(argv: list[str], **_kw: Any) -> Any:
        syms = argv[1:]
        seen.append(len(syms))
        body = "\n".join(f'Undecoration of :- "{s}"\nis :- "u({s})"' for s in syms)
        return _proc(body + "\n")

    monkeypatch.setattr(dm.subprocess, "run", fake_run)
    dem = Demangler(undname="undname", auto_discover=False)
    batch = [f"?f{i}@@YAXXZ" for i in range(70)]
    res = dem.demangle_many(batch)
    assert seen == [64, 6]
    assert res["?f3@@YAXXZ"] == "u(?f3@@YAXXZ)"


def test_exec_undname_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    dem = Demangler(undname="undname", auto_discover=False)
    monkeypatch.setattr(dm.subprocess, "run", lambda *_a, **_k: _proc("", 1))
    assert dem._exec_undname(["?f@@YAXXZ"]) is None
    monkeypatch.setattr(dm.subprocess, "run", lambda *_a, **_k: _proc("nothing\n"))
    assert dem._exec_undname(["?f@@YAXXZ"]) is None

    def boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("gone")

    monkeypatch.setattr(dm.subprocess, "run", boom)
    assert dem._exec_undname(["?f@@YAXXZ"]) is None
    # All MSVC tools failing -> identity.
    assert dem.demangle("?f@@YAXXZ") == "?f@@YAXXZ"


def test_empty_batch_and_available_tools() -> None:
    dem = Demangler(llvm_cxxfilt="a", cpp_filt="b", use_win32_dbghelp=True, auto_discover=False)
    assert dem._run_batch([], "itanium") == []
    tools = dem.available_tools
    assert tools["llvm-cxxfilt"] == "a" and tools["win32-dbghelp"] == "dbghelp.dll"


# --- dbghelp ---------------------------------------------------------------------------------


class _FakeUndecorate:
    """Mimics UnDecorateSymbolName: writes up to ``size - 1`` bytes, returns bytes written."""

    def __init__(self, result: str | None) -> None:
        self.result = result
        self.sizes: list[int] = []

    def __call__(self, _sym: bytes, buf: Any, size: int, _flags: int) -> int:
        self.sizes.append(size)
        if self.result is None:
            return 0
        data = self.result.encode("utf-8")[: size - 1]
        buf.value = data
        return len(data)


@pytest.fixture
def fake_win32(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(fn: _FakeUndecorate | None) -> None:
        monkeypatch.setattr(dm.sys, "platform", "win32")
        monkeypatch.setattr(dm, "_get_dbghelp_undecorate", lambda: fn)

    return install


def test_dbghelp_grows_buffer_on_truncation(fake_win32: Any) -> None:
    long_name = "x" * 10_000
    fn = _FakeUndecorate(long_name)
    fake_win32(fn)
    assert dm._undecorate_msvc_win32(["?f@@YAXXZ"]) == [long_name]
    assert fn.sizes == [4096, 16_384]


def test_dbghelp_caps_at_64k_and_handles_failure(fake_win32: Any) -> None:
    fn = _FakeUndecorate("y" * 100_000)
    fake_win32(fn)
    out = dm._undecorate_msvc_win32(["?f@@YAXXZ"])
    assert out is not None and len(out[0]) == 65_535
    assert fn.sizes == [4096, 16_384, 65_536]

    fake_win32(_FakeUndecorate(None))
    assert dm._undecorate_msvc_win32(["?f@@YAXXZ"]) == ["?f@@YAXXZ"]


def test_dbghelp_short_result_and_unavailable(
    fake_win32: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fn = _FakeUndecorate("void f(void)")
    fake_win32(fn)
    dem = Demangler(use_win32_dbghelp=True, auto_discover=False)
    assert dem.demangle("?f@@YAXXZ") == "void f(void)"
    assert fn.sizes == [4096]

    fake_win32(None)
    assert dm._undecorate_msvc_win32(["?f@@YAXXZ"]) is None
    monkeypatch.setattr(dm.sys, "platform", "linux")
    assert dm._undecorate_msvc_win32(["?f@@YAXXZ"]) is None


def test_get_dbghelp_undecorate_loads_once(monkeypatch: pytest.MonkeyPatch) -> None:
    fn = SimpleNamespace(argtypes=None, restype=None)
    fake_windll = SimpleNamespace(dbghelp=SimpleNamespace(UnDecorateSymbolName=fn))
    monkeypatch.setattr(dm.ctypes, "windll", fake_windll, raising=False)
    monkeypatch.setattr(dm, "_DBGHELP_INIT", False)
    monkeypatch.setattr(dm, "_DBGHELP_FN", None)
    assert dm._get_dbghelp_undecorate() is fn
    assert fn.argtypes is not None
    # Cached: a broken windll is not consulted again.
    monkeypatch.setattr(dm.ctypes, "windll", None, raising=False)
    assert dm._get_dbghelp_undecorate() is fn


def test_get_dbghelp_undecorate_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dm.ctypes, "windll", SimpleNamespace(), raising=False)
    monkeypatch.setattr(dm, "_DBGHELP_INIT", False)
    monkeypatch.setattr(dm, "_DBGHELP_FN", None)
    assert dm._get_dbghelp_undecorate() is None


def test_default_demangler_is_singleton() -> None:
    assert dm.get_default_demangler() is dm.get_default_demangler()
