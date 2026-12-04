"""Compiler adapter package."""

from __future__ import annotations

from vice_core.adapters.base import CompilerAdapter, CompilerDescriptor
from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter
from vice_core.adapters.custom import CustomAdapter

__all__ = [
    "ClangAdapter",
    "CompilerAdapter",
    "CompilerDescriptor",
    "CustomAdapter",
    "GccAdapter",
]
