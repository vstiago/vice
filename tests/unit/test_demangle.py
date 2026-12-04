"""Unit tests for batched cross-platform symbol demangler."""

from __future__ import annotations

import time

import pytest

from vice_core.demangle import Demangler, detect_abi, is_mangled


def test_is_mangled_and_detect_abi() -> None:
    assert is_mangled("_ZN9vice_demo6squareEi") is True
    assert detect_abi("_ZN9vice_demo6squareEi") == "itanium"

    assert is_mangled("?square@vice_demo@@YAHH@Z") is True
    assert detect_abi("?square@vice_demo@@YAHH@Z") == "msvc"

    assert is_mangled("_RNvCs1234_4demo3foo") is True
    assert detect_abi("_RNvCs1234_4demo3foo") == "rust"

    assert is_mangled("main") is False
    assert is_mangled("add") is False
    assert is_mangled(".LBB0_1") is False


def test_identity_fallback_when_no_tools_available() -> None:
    dem = Demangler(auto_discover=False)
    res = dem.demangle_many(["_Z3fooi", "?bar@@YAHXZ", "main"])
    assert res == {
        "_Z3fooi": "_Z3fooi",
        "?bar@@YAHXZ": "?bar@@YAHXZ",
        "main": "main",
    }


def test_batch_and_cache_invoke_tool_once(monkeypatch: pytest.MonkeyPatch) -> None:
    dem = Demangler(llvm_cxxfilt="fake-cxxfilt", auto_discover=False)
    calls: list[list[str]] = []

    def fake_exec(_argv: list[str], batch: list[str]) -> list[str]:
        calls.append(list(batch))
        return [f"demangled({sym})" for sym in batch]

    monkeypatch.setattr(dem, "_exec_line_tool", fake_exec)

    first = dem.demangle_many(["_Z1ai", "_Z1bi", "_Z1ai", "main"])
    assert len(calls) == 1
    assert calls[0] == ["_Z1ai", "_Z1bi"]
    assert first["_Z1ai"] == "demangled(_Z1ai)"
    assert first["_Z1bi"] == "demangled(_Z1bi)"
    assert first["main"] == "main"

    # Second call should be 100% cache hit -> zero additional subprocess calls.
    second = dem.demangle_many(["_Z1ai", "_Z1bi"])
    assert len(calls) == 1
    assert second["_Z1ai"] == "demangled(_Z1ai)"


def test_real_demangler_handles_itanium_and_msvc_batch_fast() -> None:
    dem = Demangler()
    if dem.available_tools["llvm-cxxfilt"] is None:
        pytest.skip("llvm-cxxfilt not installed on this machine")

    res = dem.demangle_many(["_ZN9vice_demo6squareEi", "?square@vice_demo@@YAHH@Z", "main"])
    assert "vice_demo::square(int)" in res["_ZN9vice_demo6squareEi"]
    if any(
        dem.available_tools[k] is not None for k in ("win32-dbghelp", "llvm-undname", "undname")
    ):
        assert "vice_demo::square(int)" in res["?square@vice_demo@@YAHH@Z"]
    assert res["main"] == "main"

    # Verify M1 DoD: batch demangling 500+ unique symbols in well under 200ms on Windows.
    dem.clear_cache()
    symbols = [f"_ZN9vice_demo{len(f'func{i}')}func{i}Eii" for i in range(550)]
    start = time.monotonic()
    out = dem.demangle_many(symbols)
    elapsed_ms = (time.monotonic() - start) * 1000
    assert len(out) == 550
    assert "vice_demo::func0(int, int)" in out[symbols[0]]
    assert "vice_demo::func549(int, int)" in out[symbols[-1]]
    assert elapsed_ms < 200, f"Batched 550-symbol demangle took {elapsed_ms:.1f}ms (budget <200ms)"
