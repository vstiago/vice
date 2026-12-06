"""Compiler adapter package."""

from __future__ import annotations

from vice_core.adapters.base import CompilerAdapter, CompilerDescriptor
from vice_core.adapters.c_cpp import ClangAdapter, GccAdapter
from vice_core.adapters.custom import CustomAdapter
from vice_core.adapters.go import GoAdapter
from vice_core.adapters.java import JavaAdapter
from vice_core.adapters.llvm_ir import LlvmIrAdapter
from vice_core.adapters.llvm_mca import LlvmMcaAdapter
from vice_core.adapters.msvc import MsvcAdapter
from vice_core.adapters.objdump import ObjdumpAdapter
from vice_core.adapters.python_ast import PythonAstAdapter
from vice_core.adapters.python_dis import PythonDisAdapter
from vice_core.adapters.rust import RustcAdapter
from vice_core.adapters.wasm import WasmAdapter
from vice_core.adapters.zig import ZigAdapter

__all__ = [
    "ClangAdapter",
    "CompilerAdapter",
    "CompilerDescriptor",
    "CustomAdapter",
    "GccAdapter",
    "GoAdapter",
    "JavaAdapter",
    "LlvmIrAdapter",
    "LlvmMcaAdapter",
    "MsvcAdapter",
    "ObjdumpAdapter",
    "PythonAstAdapter",
    "PythonDisAdapter",
    "RustcAdapter",
    "WasmAdapter",
    "ZigAdapter",
]
