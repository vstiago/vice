"""Output parsers for assembly, IR, and compiler diagnostics."""

from __future__ import annotations

from vice_core.parsers.diagnostics import parse_diagnostics
from vice_core.parsers.gas import ParsedAssembly, parse_gas_assembly
from vice_core.parsers.llvm_ir import parse_llvm_ir

__all__ = ["ParsedAssembly", "parse_diagnostics", "parse_gas_assembly", "parse_llvm_ir"]
