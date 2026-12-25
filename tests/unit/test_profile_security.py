"""Security tests for read-only workspace-confined profile ingestion (#283)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from vice_core import profile
from vice_core.profile import ProfileSecurityError, load_profile_file


def test_load_profile_rejects_escape_symlink_and_oversized(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.csv"
    secret.write_text("symbol,offset,samples\nfn,0x0,10\n", encoding="utf-8")

    # 1. Path traversal outside workspace root.
    with pytest.raises(ProfileSecurityError, match="escapes workspace root"):
        load_profile_file(ws / ".." / "outside" / "secret.csv", workspace_root=ws)

    # 2. Direct symlink inside workspace pointing outside.
    sym = ws / "link.csv"
    try:
        sym.symlink_to(secret)
    except OSError:
        pytest.skip("symlinks not permitted in this environment")
    with pytest.raises(ProfileSecurityError, match="Symlink"):
        load_profile_file(sym, workspace_root=ws)

    # 3. Oversized text file.
    big = ws / "big.csv"
    big.write_text("symbol,offset,samples\n" + ("fn,0x0,1\n" * 50), encoding="utf-8")
    with pytest.raises(ProfileSecurityError, match="byte limit"):
        load_profile_file(big, workspace_root=ws, max_bytes=100)


def test_load_perf_data_uses_script_only_never_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    perf_data = ws / "perf.data"
    perf_data.write_bytes(b"PERFILE2")

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert kwargs.get("shell") is False
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"401000 compute+0x0 100\n", stderr=b"")

    monkeypatch.setattr(profile.subprocess, "run", fake_run)
    parsed = load_profile_file(perf_data, workspace_root=ws, perf_override="/usr/bin/perf")
    assert parsed.format == "perf_script"
    assert parsed.total_samples == 100.0
    assert len(calls) == 1
    assert calls[0][:4] == ["/usr/bin/perf", "script", "-i", str(perf_data.resolve())]
    assert "record" not in calls[0]
