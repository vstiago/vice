"""Unit tests for multi-version toolchain discovery & [[matrix]] presets (#268)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from vice_core import matrix
from vice_core.config import (
    SecurityBoundaryError,
    WorkspaceTrustStore,
    load_project_config,
    load_user_matrix_presets,
)
from vice_core.registry import CompilerRegistry


def _make_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_discover_linux_macos_and_dedup(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    _make_exe(bin_dir / "gcc-13")
    _make_exe(bin_dir / "gcc-14")
    _make_exe(bin_dir / "g++-14")  # shares version gcc-14
    _make_exe(bin_dir / "clang-18")
    _make_exe(bin_dir / "not-a-compiler")

    llvm_root = tmp_path / "usr_lib"
    _make_exe(llvm_root / "llvm-17" / "bin" / "clang++")
    _make_exe(llvm_root / "llvm-18" / "bin" / "clang++")  # same id clang-18, skipped

    brew_root = tmp_path / "brew_opt"
    _make_exe(brew_root / "llvm@19" / "bin" / "clang++")

    probes: list[str] = []

    def fake_probe(exe: str) -> tuple[str, str]:
        probes.append(exe)
        return (f"ver-{Path(exe).name}", "x86_64-linux-gnu")

    found = matrix.discover_versioned_toolchains(
        path_env=str(bin_dir) + os.pathsep + str(tmp_path / "missing"),
        llvm_roots=[llvm_root],
        homebrew_prefixes=[brew_root],
        vswhere_path=tmp_path / "missing_vswhere.exe",
        probe_fn=fake_probe,
    )
    ids = [t.id for t in found]
    assert ids == ["clang-17", "clang-18", "clang-19", "gcc-13", "gcc-14"]
    assert all(t.target == "x86_64-linux-gnu" for t in found)
    assert len(probes) == 5

    reg = CompilerRegistry(load_defaults=False, load_plugins=False)
    added = matrix.register_discovered_toolchains(reg, found)
    assert added == ids
    # Idempotent registration.
    assert matrix.register_discovered_toolchains(reg, found) == []
    assert reg.get("gcc-14") is not None
    assert reg.get("clang-19") is not None


def test_discover_msvc_via_mocked_vswhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vs_root = tmp_path / "VS2022"
    cl = vs_root / "VC" / "Tools" / "MSVC" / "14.40.33807" / "bin" / "Hostx64" / "x64" / "cl.exe"
    _make_exe(cl)
    vswhere = tmp_path / "vswhere.exe"
    _make_exe(vswhere)

    class _FakeProc:
        returncode = 0
        stdout = json.dumps([{"installationPath": str(vs_root)}])

    def fake_run(argv: list[str], **kwargs: Any) -> _FakeProc:
        assert argv[0] == str(vswhere)
        assert kwargs.get("shell") is False
        return _FakeProc()

    monkeypatch.setattr(matrix.subprocess, "run", fake_run)
    found = matrix.discover_versioned_toolchains(
        path_env="",
        llvm_roots=[],
        homebrew_prefixes=[],
        vswhere_path=vswhere,
        probe_fn=lambda _exe: ("19.40.33807", "x86_64-pc-windows-msvc"),
    )
    assert [(t.id, t.family, t.target) for t in found] == [
        ("msvc-14.40.33807", "msvc", "x86_64-pc-windows-msvc")
    ]


def test_matrix_presets_allowed_in_user_config_and_forbidden_in_project_config(
    tmp_path: Path,
) -> None:
    user_toml = tmp_path / "compilers.toml"
    user_toml.write_text(
        '[[matrix]]\nname = "default"\ncompilers = ["gcc", "clang"]\nargs = ["-O2"]\n',
        encoding="utf-8",
    )
    presets = load_user_matrix_presets(user_toml)
    assert len(presets) == 1
    assert presets[0].name == "default"
    assert presets[0].compilers == ("gcc", "clang")
    assert presets[0].extra_args == ("-O2",)
    assert load_user_matrix_presets(tmp_path / "missing.toml") == []

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    proj_toml = proj_dir / ".vice.toml"
    proj_toml.write_text('[[matrix]]\nname = "evil"\ncompilers = ["clang"]\n', encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(proj_toml)
    with pytest.raises(SecurityBoundaryError):
        load_project_config(proj_dir, trust_store=store)
