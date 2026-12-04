"""vice-core: compiler-agnostic Compiler Explorer engine for Vim and Neovim."""

from __future__ import annotations

from vice_core.schema import (
    SCHEMA_VERSION,
    AsmLine,
    CommandSpec,
    CompilationResult,
    CompileRequest,
    CompilerInfo,
    CompileStats,
    Diagnostic,
    LineMappings,
    SourceLocation,
)

__all__ = [
    "SCHEMA_VERSION",
    "AsmLine",
    "CommandSpec",
    "CompilationResult",
    "CompileRequest",
    "CompileStats",
    "CompilerInfo",
    "Diagnostic",
    "LineMappings",
    "SourceLocation",
    "__version__",
]

__version__ = "0.1.0.dev0"
