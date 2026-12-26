"""Compiler adapter package with lazy re-exports (PEP 562)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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

_EXPORTS: dict[str, str] = {
    "ClangAdapter": "vice_core.adapters.c_cpp",
    "CompilerAdapter": "vice_core.adapters.base",
    "CompilerDescriptor": "vice_core.adapters.base",
    "CustomAdapter": "vice_core.adapters.custom",
    "GccAdapter": "vice_core.adapters.c_cpp",
    "GoAdapter": "vice_core.adapters.go",
    "JavaAdapter": "vice_core.adapters.java",
    "LlvmIrAdapter": "vice_core.adapters.llvm_ir",
    "LlvmMcaAdapter": "vice_core.adapters.llvm_mca",
    "MsvcAdapter": "vice_core.adapters.msvc",
    "ObjdumpAdapter": "vice_core.adapters.objdump",
    "PythonAstAdapter": "vice_core.adapters.python_ast",
    "PythonDisAdapter": "vice_core.adapters.python_dis",
    "RustcAdapter": "vice_core.adapters.rust",
    "WasmAdapter": "vice_core.adapters.wasm",
    "ZigAdapter": "vice_core.adapters.zig",
}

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


def __getattr__(name: str) -> Any:
    mod_name = _EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(mod_name), name)
    globals()[name] = value
    return value
