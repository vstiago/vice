"""Compiler adapter package."""

from __future__ import annotations

from vice_core.adapters.base import CompilerAdapter, CompilerDescriptor
from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter
from vice_core.adapters.custom import CustomAdapter
from vice_core.adapters.llvm_ir import LlvmIrAdapter

__all__ = [
    "ClangAdapter",
    "CompilerAdapter",
    "CompilerDescriptor",
    "CustomAdapter",
    "GccAdapter",
    "LlvmIrAdapter",
]
