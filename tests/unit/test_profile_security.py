"""Security tests for read-only workspace-confined profile ingestion (#283)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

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
    with pytest.raises(ProfileSecurityError, match="byte limit") as exc_info:
        load_profile_file(big, workspace_root=ws, max_bytes=100)
    assert str(exc_info.value).count(str(big)) == 1


def test_load_perf_data_uses_script_only_never_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    ws = tmp_path / "ws"
    ws.mkdir()
    perf_data = ws / "perf.data"
    perf_data.write_bytes(b"PERFILE2")

    calls: list[list[str]] = []
    real_popen = subprocess.Popen

    def fake_popen(argv: list[str], **kwargs: Any) -> Any:
        assert kwargs.get("shell") is False
        calls.append(argv)
        return real_popen(
            [sys.executable, "-c", "print('401000 compute+0x0 100')"],
            **kwargs,
        )

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    parsed = load_profile_file(perf_data, workspace_root=ws, perf_override="/usr/bin/perf")
    assert parsed.format == "perf_script"
    assert parsed.total_samples == 100.0
    assert len(calls) == 1
    assert calls[0][:4] == ["/usr/bin/perf", "script", "-i", str(perf_data.resolve())]
    assert "record" not in calls[0]


def test_load_perf_data_streaming_overflow_kills_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    ws = tmp_path / "ws"
    ws.mkdir()
    perf_data = ws / "perf.data"
    perf_data.write_bytes(b"PERFILE2")

    real_popen = subprocess.Popen

    def fake_popen(argv: list[str], **kwargs: Any) -> Any:
        # Emit way more than max_subprocess_bytes in a tight loop.
        return real_popen(
            [
                sys.executable,
                "-c",
                "import sys; chunk = b'401000 fn+0x0 1\\n' * 4096\n"
                "while True:\n"
                "  try: sys.stdout.buffer.write(chunk); sys.stdout.buffer.flush()\n"
                "  except BrokenPipeError: break",
            ],
            **kwargs,
        )

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    with pytest.raises(ProfileSecurityError, match="byte limit"):
        load_profile_file(
            perf_data,
            workspace_root=ws,
            perf_override="/usr/bin/perf",
            max_subprocess_bytes=1024,
            timeout_ms=5000,
        )
