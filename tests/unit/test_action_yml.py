"""Structural & security checks for composite action.yml (#297)."""

from __future__ import annotations

import re
from pathlib import Path

from vice_core.ci_manifest import STICKY_MARKER

REPO_ROOT = Path(__file__).resolve().parents[2]
ACTION_YML = REPO_ROOT / "action.yml"


def test_action_yml_structure_and_injection_safety() -> None:
    text = ACTION_YML.read_text(encoding="utf-8")
    assert 'using: "composite"' in text
    assert STICKY_MARKER in text
    assert "actions/github-script@f28e40c7f34bde8b3046d885e986cb6290c5673b # v7" in text
    assert "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7" in text
    assert 'c.user.type === "Bot"' in text
    assert "c.body.trimStart().startsWith(marker)" in text
    assert 'case "$EXIT_CODE" in' in text
    assert 'if [[ "$target" == -* ]]; then' in text
    assert "pull_request" in text
    assert "GITHUB_STEP_SUMMARY" in text
    assert "maxLen = 64000" in text

    # Ensure no raw `${{ inputs.* }}` or `${{ github.event.* }}` appear inside `run: |` blocks.
    in_run = False
    run_indent = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if re.match(r"^run:\s*\|", stripped):
            in_run = True
            run_indent = indent
            continue
        if in_run:
            if stripped and indent <= run_indent:
                in_run = False
            elif "${{" in line:
                raise AssertionError(
                    f"action.yml:{lineno} interpolates expression directly inside run: block: {line}"
                )

    for key in (
        "manifest:",
        "base-ref:",
        "python-version:",
        "comment:",
        "fail-on-regression:",
        "github-token:",
        "regressed:",
        "exit-code:",
        "report-path:",
    ):
        assert key in text, f"Missing expected key {key} in action.yml"
