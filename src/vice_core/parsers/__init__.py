"""Output parsers for assembly, IR, and compiler diagnostics."""

from __future__ import annotations

from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.parsers.javap import parse_javap_bytecode
from vice_core.parsers.llvm_ir import parse_llvm_ir
from vice_core.parsers.llvm_mca import parse_llvm_mca_report
from vice_core.parsers.masm import parse_masm_assembly
from vice_core.parsers.objdump import parse_objdump_disassembly
from vice_core.parsers.plan9 import parse_plan9_assembly
from vice_core.parsers.python_ast import format_python_ast_to_text, parse_python_ast_text
from vice_core.parsers.python_dis import disassemble_python_to_text, parse_python_bytecode
from vice_core.parsers.wasm import parse_wasm_disassembly

__all__ = [
    "ParsedAssembly",
    "disassemble_python_to_text",
    "format_python_ast_to_text",
    "parse_diagnostics",
    "parse_gas_assembly",
    "parse_javap_bytecode",
    "parse_llvm_ir",
    "parse_llvm_mca_report",
    "parse_masm_assembly",
    "parse_objdump_disassembly",
    "parse_plan9_assembly",
    "parse_python_ast_text",
    "parse_python_bytecode",
    "parse_wasm_disassembly",
]
