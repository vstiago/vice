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


def test_manifest_rejects_function_malformed_oversized_and_unknown_keys(tmp_path: Path) -> None:
    src = tmp_path / "ok.cpp"
    src.write_text("int x;\n", encoding="utf-8")
    m = tmp_path / ".vice-ci.toml"

    # Explicit rejection of unsupported [[diff]].function.
    m.write_text(
        '[[diff]]\nfile = "ok.cpp"\ncompiler = "clang"\nfunction = "foo"\n', encoding="utf-8"
    )
    with pytest.raises(ci_manifest.CiManifestError, match="not supported"):
        ci_manifest.load_ci_manifest(m, workspace_root=tmp_path)

    # Unknown top-level key.
    m.write_text("mystery = true\n", encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError, match="Unknown top-level key"):
        ci_manifest.load_ci_manifest(m, workspace_root=tmp_path)

    # Malformed TOML.
    m.write_text("[broken", encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError, match="Failed to parse"):
        ci_manifest.load_ci_manifest(m, workspace_root=tmp_path)

    # Oversized manifest (> 1 MiB).
    m.write_text("# " + ("a" * (1024 * 1024 + 32)), encoding="utf-8")
    with pytest.raises(ci_manifest.CiManifestError, match="byte limit"):
        ci_manifest.load_ci_manifest(m, workspace_root=tmp_path)

    # CLI returns exit code 2 on manifest errors.
    rc = cli.main(["ci-check", "--manifest", str(m), "--workspace-root", str(tmp_path)])
    assert rc == 2


def test_run_ci_manifest_diff_isolation_and_markdown_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "mod.py"
    src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    m = tmp_path / ".vice-ci.toml"
    m.write_text(
        'base_ref = "origin/main"\n[[diff]]\nfile = "mod.py"\ncompiler = "python-dis"\n',
        encoding="utf-8",
    )

    captured: dict[str, Any] = {}
    orig_compare = ci_manifest.compare_code_versions

    def spy_compare(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return orig_compare(**kwargs)

    monkeypatch.setattr(
        ci_manifest,
        "read_file_at_git_ref",
        lambda path, ref: ("def add(a, b):\n    return a + b\n", f"git:{ref}"),
    )
    monkeypatch.setattr(ci_manifest, "compare_code_versions", spy_compare)

    res = ci_manifest.run_ci_manifest(m, workspace_root=tmp_path, base_ref_override="HEAD")
    assert res.ok is True and res.base_ref == "HEAD" and res.exit_code == 0
    assert captured["trust_store"] is not None
    assert str(captured["trust_store"].path) == os.devnull
    assert callable(captured["validate_extra_args"])

    # Markdown escaping neutralizes backticks, newlines, and HTML comments.
    err_res = ci_manifest.CiCheckResult(
        ok=False,
        regressed=False,
        base_ref="HEAD",
        errors=("bad`name\n<!-- fake --><script>alert(1)</script>",),
    )
    md = ci_manifest.format_ci_markdown(err_res)
    assert "## vice CI Guard — ERROR" in md
    assert "<!-- fake -->" not in md
    assert "-->" not in md.replace(ci_manifest.STICKY_MARKER, "")
