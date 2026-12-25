"""Unit tests for .vice-ci.toml manifest validation, security boundaries & CLI (#298)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from vice_core import binary_size, ci_manifest, cli
from vice_core.config import SecurityBoundaryError
from vice_core.parsers.binary_size import SectionSize


def test_load_valid_manifest(tmp_path: Path) -> None:
    src = tmp_path / "hot.cpp"
    src.write_text("int f(int x) { return x + 1; }\n", encoding="utf-8")
    base = tmp_path / "base.elf"
    cand = tmp_path / "cand.elf"
    base.write_bytes(b"\x7fELF")
    cand.write_bytes(b"\x7fELF")

    manifest_file = tmp_path / ".vice-ci.toml"
    manifest_file.write_text(
        """
base_ref = "origin/main"

[[diff]]
file = "hot.cpp"
compiler = "clang"
args = ["-O2"]
fail_on_regression_pct = 5

[[size]]
base = "base.elf"
candidate = "cand.elf"
alloc_only = true
fail_on_growth_pct = 2.5
""",
        encoding="utf-8",
    )

    m = ci_manifest.load_ci_manifest(manifest_file, workspace_root=tmp_path)
    assert m.base_ref == "origin/main"
    assert len(m.diff_targets) == 1
    assert m.diff_targets[0].args == ("-O2",)
    assert m.diff_targets[0].fail_on_regression_pct == 5.0
    assert len(m.size_targets) == 1
    assert m.size_targets[0].alloc_only is True


def test_manifest_rejects_security_violations(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.cpp"
    outside.write_text("int x;\n", encoding="utf-8")
    src = ws / "ok.cpp"
    src.write_text("int x;\n", encoding="utf-8")

    # Forbidden custom compiler key.
    m = ws / ".vice-ci.toml"
    m.write_text('command = "/bin/evil"\n', encoding="utf-8")
    with pytest.raises(SecurityBoundaryError):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Non-built-in compiler id.
    m.write_text('[[diff]]\nfile = "ok.cpp"\ncompiler = "custom-evil"\n', encoding="utf-8")
    with pytest.raises(SecurityBoundaryError):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Disallowed FlagPolicy flag.
    m.write_text(
        '[[diff]]\nfile = "ok.cpp"\ncompiler = "clang"\nargs = ["-fplugin=/tmp/evil.so"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ci_manifest.CiManifestError, match="Disallowed"):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Path escape outside workspace.
    m.write_text('[[diff]]\nfile = "../outside.cpp"\ncompiler = "clang"\n', encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError, match="escapes"):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Invalid git ref.
    m.write_text('base_ref = "--exec=sh"\n', encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Non-finite or negative threshold.
    m.write_text(
        '[[diff]]\nfile = "ok.cpp"\ncompiler = "clang"\nfail_on_regression_pct = nan\n',
        encoding="utf-8",
    )
    with pytest.raises(ci_manifest.CiManifestError, match="finite"):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)

    # Symlink rejection.
    sym = ws / "sym.cpp"
    try:
        os.symlink(src, sym)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")
    m.write_text('[[diff]]\nfile = "sym.cpp"\ncompiler = "clang"\n', encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError, match="Symlinked"):
        ci_manifest.load_ci_manifest(m, workspace_root=ws)


def test_ci_check_cli_size_markdown_and_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base.elf"
    cand = tmp_path / "cand.elf"
    base.write_bytes(b"\x7fELF")
    cand.write_bytes(b"\x7fELF")
    manifest = tmp_path / ".vice-ci.toml"
    manifest.write_text(
        '[[size]]\nbase = "base.elf"\ncandidate = "cand.elf"\nfail_on_growth_pct = 10\n',
        encoding="utf-8",
    )

    def fake_analyze(path: str | Path, **kwargs: Any) -> binary_size.SizeReport:
        name = Path(path).name
        sz = 1200 if name == "cand.elf" else 1000
        return binary_size.SizeReport(
            ok=True,
            path=str(path),
            total_section_bytes=sz,
            sections=(SectionSize(".text", sz),),
        )

    monkeypatch.setattr(ci_manifest, "analyze_binary_size", fake_analyze)

    out_md = tmp_path / "report.md"
    rc = cli.main(
        [
            "ci-check",
            "--manifest",
            str(manifest),
            "--workspace-root",
            str(tmp_path),
            "--format",
            "markdown",
            "--output",
            str(out_md),
        ]
    )
    assert rc == 1
    md = out_md.read_text(encoding="utf-8")
    assert ci_manifest.STICKY_MARKER in md
    assert "REGRESSION DETECTED" in md

    out_json = tmp_path / "report.json"
    rc_j = cli.main(
        [
            "ci-check",
            "--manifest",
            str(manifest),
            "--workspace-root",
            str(tmp_path),
            "--format",
            "json",
            "--output",
            str(out_json),
        ]
    )
    assert rc_j == 1
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["ok"] is True and payload["regressed"] is True
    assert payload["size_results"][0]["result"]["delta_bytes"] == 200
