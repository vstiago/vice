"""Baseline smoke tests for vice_core package and Python 3.11+ runtime assumptions."""

from __future__ import annotations

import sys
import tomllib

import vice_core


def test_version_exposed() -> None:
    assert isinstance(vice_core.__version__, str)
    assert vice_core.__version__ != ""


def test_python_runtime_and_stdlib_tomllib() -> None:
    assert sys.version_info >= (3, 11)
    parsed = tomllib.loads('[compiler]\nid = "clang"\n')
    assert parsed["compiler"]["id"] == "clang"


def _pyproject() -> dict[str, object]:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    with (root / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


def test_pyproject_single_sources_version_and_stays_dependency_free() -> None:
    data = _pyproject()
    project = data["project"]
    assert isinstance(project, dict)
    # Version comes only from vice_core.__version__ (no duplicated literal).
    assert "version" not in project
    assert project["dynamic"] == ["version"]
    tool = data["tool"]
    assert isinstance(tool, dict)
    assert tool["setuptools"]["dynamic"]["version"] == {"attr": "vice_core.__version__"}
    # Non-negotiable: stdlib-only runtime.
    assert project["dependencies"] == []
    # PEP 639 SPDX license metadata.
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]


def test_pyproject_package_data_ships_opcode_reference() -> None:
    tool = _pyproject()["tool"]
    assert isinstance(tool, dict)
    package_data = tool["setuptools"]["package-data"]
    # Exactly one package-data form, covering py.typed and data/opcodes.json.
    assert package_data == {"vice_core": ["py.typed", "data/*.json"]}
