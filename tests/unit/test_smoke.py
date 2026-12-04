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
