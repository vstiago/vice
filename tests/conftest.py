"""Shared pytest configuration for the vice test suite.

Live tests that need an external compiler, disassembler or editor declare it with
the ``requires_tool`` marker (or the fixture of the same name)::

    @pytest.mark.requires_tool("clang", "llvm-mca")
    def test_live_mca() -> None: ...

    def test_partially_live(requires_tool) -> None:
        clang = requires_tool("clang")  # skips (or fails, see below) when missing

Every test carrying the marker is automatically tagged ``integration``, so
``pytest -m "not integration"`` is a fully offline run.

Missing tools skip by default. CI live-toolchain jobs set
``VICE_REQUIRE_TOOLS=clang,rustc,...`` (comma separated, or ``*`` for all) so a
missing tool FAILS the test instead of silently skipping it.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

# Official LLVM Windows installer location (also preinstalled on GitHub's windows runners).
_WINDOWS_LLVM_BIN = Path(r"C:\Program Files\LLVM\bin")


def find_tool(name: str) -> str | None:
    """Return the absolute path of executable ``name`` or ``None`` when unavailable."""
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32":
        cand = _WINDOWS_LLVM_BIN / f"{name}.exe"
        if cand.is_file():
            return str(cand)
    return None


def _strictly_required() -> set[str]:
    raw = os.environ.get("VICE_REQUIRE_TOOLS", "")
    return {item.strip() for item in raw.replace(";", ",").split(",") if item.strip()}


def ensure_tools(*names: str) -> None:
    """Skip the running test unless every tool in ``names`` is installed.

    Tools listed in ``VICE_REQUIRE_TOOLS`` (or all tools when it contains ``*``)
    fail the test instead, so CI cannot silently lose live coverage.
    """
    missing = [name for name in names if find_tool(name) is None]
    if not missing:
        return
    required = _strictly_required()
    hard = [name for name in missing if "*" in required or name in required]
    if hard:
        pytest.fail(f"required tool(s) missing (VICE_REQUIRE_TOOLS): {', '.join(hard)}")
    pytest.skip(f"{', '.join(missing)} not installed on this machine")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "requires_tool(*names): skip unless every named executable is installed "
        "(fail instead when listed in VICE_REQUIRE_TOOLS); implies `integration`",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # tryfirst: the marker must be added before ``-m`` deselection runs.
    _ = config
    for item in items:
        uses_fixture = "requires_tool" in getattr(item, "fixturenames", ())
        if uses_fixture or item.get_closest_marker("requires_tool") is not None:
            item.add_marker(pytest.mark.integration)


def pytest_runtest_setup(item: pytest.Item) -> None:
    for marker in item.iter_markers("requires_tool"):
        ensure_tools(*marker.args)


@pytest.fixture
def requires_tool() -> Callable[..., str]:
    """Callable fixture: ``requires_tool("clang", ...)`` returns the first tool's path."""

    def _require(name: str, *more: str) -> str:
        ensure_tools(name, *more)
        path = find_tool(name)
        assert path is not None
        return path

    return _require
