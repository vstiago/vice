"""Zero-dependency offline opcode reference (x86-64, ARM64, Python, JVM, WebAssembly)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_OBJDUMP_PREFIX_RE = re.compile(r"^\s*[0-9a-fA-F]+:\s+(?:[0-9a-fA-F]{2}\s+)+")
_PY_DIS_PREFIX_RE = re.compile(r"^\s*(?:>>\s*)?\d+\s+")
_JAVAP_PREFIX_RE = re.compile(r"^\s*\d+:\s+")
_MCA_PREFIX_RE = re.compile(r"^\s*\d+\s+\d+\s+[\d.]+\s+(?:[*\sU]*)\s+")


@dataclass(frozen=True)
class OpcodeInfo:
    """Structured explanation for an assembly or bytecode instruction."""

    mnemonic: str
    arch: str
    category: str
    summary: str
    details: str
    effect: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mnemonic": self.mnemonic,
            "arch": self.arch,
            "category": self.category,
            "summary": self.summary,
            "details": self.details,
            "effect": self.effect,
        }

    def format_lines(self) -> list[str]:
        lines = [
            f"{self.mnemonic}  [{self.arch} / {self.category}]",
            self.summary,
            self.details,
        ]
        if self.effect:
            lines.append(f"Effect: {self.effect}")
        return lines


def _e(
    mnemonic: str,
    arch: str,
    category: str,
    summary: str,
    details: str,
    effect: str = "",
) -> OpcodeInfo:
    return OpcodeInfo(
        mnemonic=mnemonic,
        arch=arch,
        category=category,
        summary=summary,
        details=details,
        effect=effect,
    )


_X86_OPCODES: dict[str, OpcodeInfo] = {
    "mov": _e(
        "mov",
        "x86-64",
        "data-transfer",
        "Copy data from source operand to destination operand.",
        "Copies a register, immediate, or memory value into a register or memory location without altering flags.",
        "dst <- src (flags unchanged)",
    ),
    "movzx": _e(
        "movzx",
        "x86-64",
        "data-transfer",
        "Move with zero-extension.",
        "Copies a narrower unsigned integer (8/16-bit) into a wider register, filling upper bits with zeros.",
        "dst <- zero_extend(src)",
    ),
    "movsx": _e(
        "movsx",
        "x86-64",
        "data-transfer",
        "Move with sign-extension.",
        "Copies a narrower signed integer (8/16-bit) into a wider register, propagating the sign bit.",
        "dst <- sign_extend(src)",
    ),
    "movsxd": _e(
        "movsxd",
        "x86-64",
        "data-transfer",
        "Move doubleword to quadword with sign-extension.",
        "Sign-extends a 32-bit signed integer into a 64-bit register.",
        "dst64 <- sign_extend(src32)",
    ),
    "lea": _e(
        "lea",
        "x86-64",
        "address-arithmetic",
        "Load effective address (often used for fast integer arithmetic).",
        "Computes the memory address expression [base + index*scale + disp] and stores the result in dst without accessing memory.",
        "dst <- &src (flags unchanged)",
    ),
    "add": _e(
        "add",
        "x86-64",
        "arithmetic",
        "Integer addition.",
        "Adds source to destination and stores the sum in destination.",
        "dst <- dst + src; sets OF, SF, ZF, AF, CF, PF",
    ),
    "sub": _e(
        "sub",
        "x86-64",
        "arithmetic",
        "Integer subtraction.",
        "Subtracts source from destination and stores the difference in destination.",
        "dst <- dst - src; sets OF, SF, ZF, AF, CF, PF",
    ),
    "imul": _e(
        "imul",
        "x86-64",
        "arithmetic",
        "Signed integer multiplication.",
        "Multiplies two signed operands (1-, 2-, or 3-operand forms). Widely used by compilers for both signed and unsigned low-half multiplication.",
        "dst <- a * b; sets CF, OF on overflow",
    ),
    "mul": _e(
        "mul",
        "x86-64",
        "arithmetic",
        "Unsigned widening multiplication.",
        "Multiplies AL/AX/EAX/RAX by operand, storing full double-width product in RDX:RAX (or EDX:EAX).",
        "RDX:RAX <- RAX * src",
    ),
    "idiv": _e(
        "idiv",
        "x86-64",
        "arithmetic",
        "Signed integer division.",
        "Divides RDX:RAX (or EDX:EAX) by operand; quotient goes to RAX/EAX and remainder to RDX/EDX.",
        "RAX <- quot, RDX <- rem",
    ),
    "div": _e(
        "div",
        "x86-64",
        "arithmetic",
        "Unsigned integer division.",
        "Divides unsigned RDX:RAX by operand; quotient goes to RAX and remainder to RDX.",
        "RAX <- quot, RDX <- rem",
    ),
    "inc": _e(
        "inc",
        "x86-64",
        "arithmetic",
        "Increment by 1.",
        "Adds 1 to destination.",
        "dst <- dst + 1 (CF unchanged)",
    ),
    "dec": _e(
        "dec",
        "x86-64",
        "arithmetic",
        "Decrement by 1.",
        "Subtracts 1 from destination.",
        "dst <- dst - 1 (CF unchanged)",
    ),
    "neg": _e(
        "neg",
        "x86-64",
        "arithmetic",
        "Two's complement negation.",
        "Replaces operand with 0 - operand.",
        "dst <- -dst",
    ),
    "and": _e(
        "and",
        "x86-64",
        "bitwise",
        "Bitwise AND.",
        "Computes bitwise AND of operands.",
        "dst <- dst & src; clears OF, CF",
    ),
    "or": _e(
        "or",
        "x86-64",
        "bitwise",
        "Bitwise inclusive OR.",
        "Computes bitwise OR of operands.",
        "dst <- dst | src; clears OF, CF",
    ),
    "xor": _e(
        "xor",
        "x86-64",
        "bitwise",
        "Bitwise exclusive OR (also zero-idiom `xor reg, reg`).",
        "`xor eax, eax` is the canonical zero-latency register zeroing idiom on modern x86-64 CPUs.",
        "dst <- dst ^ src; clears OF, CF",
    ),
    "not": _e(
        "not",
        "x86-64",
        "bitwise",
        "Bitwise NOT (one's complement).",
        "Inverts all bits of destination.",
        "dst <- ~dst (flags unchanged)",
    ),
    "shl": _e(
        "shl",
        "x86-64",
        "shift",
        "Shift bits left.",
        "Logical left shift; multiplies by 2^count.",
        "dst <- dst << count",
    ),
    "sal": _e(
        "sal",
        "x86-64",
        "shift",
        "Shift arithmetic left (alias of SHL).",
        "Shifts bits left, filling low bits with 0.",
        "dst <- dst << count",
    ),
    "shr": _e(
        "shr",
        "x86-64",
        "shift",
        "Logical shift right (unsigned).",
        "Shifts bits right, shifting 0 into the high bit.",
        "dst <- dst >>> count",
    ),
    "sar": _e(
        "sar",
        "x86-64",
        "shift",
        "Arithmetic shift right (signed).",
        "Shifts bits right while preserving the sign bit.",
        "dst <- dst >> count",
    ),
    "cmp": _e(
        "cmp",
        "x86-64",
        "compare",
        "Compare two operands via subtraction without storing result.",
        "Computes (op1 - op2) solely to update EFLAGS for a subsequent conditional jump, CMOV, or SETcc.",
        "flags <- op1 - op2",
    ),
    "test": _e(
        "test",
        "x86-64",
        "compare",
        "Logical compare via bitwise AND without storing result.",
        "`test reg, reg` efficiently checks whether a register is zero (ZF=1) or negative (SF=1).",
        "flags <- op1 & op2; clears OF, CF",
    ),
    "jmp": _e(
        "jmp",
        "x86-64",
        "control-flow",
        "Unconditional jump.",
        "Transfers control directly to target label or address.",
        "RIP <- target",
    ),
    "je": _e(
        "je",
        "x86-64",
        "control-flow",
        "Jump if equal (ZF == 1).",
        "Conditional branch taken when prior comparison was equal (alias: JZ).",
        "if ZF==1: RIP <- target",
    ),
    "jz": _e(
        "jz",
        "x86-64",
        "control-flow",
        "Jump if zero (ZF == 1).",
        "Conditional branch taken when zero flag is set (alias: JE).",
        "if ZF==1: RIP <- target",
    ),
    "jne": _e(
        "jne",
        "x86-64",
        "control-flow",
        "Jump if not equal (ZF == 0).",
        "Conditional branch taken when operands differed (alias: JNZ).",
        "if ZF==0: RIP <- target",
    ),
    "jnz": _e(
        "jnz",
        "x86-64",
        "control-flow",
        "Jump if not zero (ZF == 0).",
        "Conditional branch taken when zero flag is clear (alias: JNE).",
        "if ZF==0: RIP <- target",
    ),
    "jg": _e(
        "jg",
        "x86-64",
        "control-flow",
        "Jump if signed greater (ZF==0 and SF==OF).",
        "Signed conditional branch taken when op1 > op2.",
        "if op1 > op2 (signed): RIP <- target",
    ),
    "jge": _e(
        "jge",
        "x86-64",
        "control-flow",
        "Jump if signed greater or equal (SF==OF).",
        "Signed conditional branch taken when op1 >= op2.",
        "if op1 >= op2 (signed): RIP <- target",
    ),
    "jl": _e(
        "jl",
        "x86-64",
        "control-flow",
        "Jump if signed less (SF!=OF).",
        "Signed conditional branch taken when op1 < op2.",
        "if op1 < op2 (signed): RIP <- target",
    ),
    "jle": _e(
        "jle",
        "x86-64",
        "control-flow",
        "Jump if signed less or equal (ZF==1 or SF!=OF).",
        "Signed conditional branch taken when op1 <= op2.",
        "if op1 <= op2 (signed): RIP <- target",
    ),
    "ja": _e(
        "ja",
        "x86-64",
        "control-flow",
        "Jump if unsigned above (CF==0 and ZF==0).",
        "Unsigned conditional branch taken when op1 > op2.",
        "if op1 > op2 (unsigned): RIP <- target",
    ),
    "jae": _e(
        "jae",
        "x86-64",
        "control-flow",
        "Jump if unsigned above or equal (CF==0).",
        "Unsigned conditional branch taken when op1 >= op2.",
        "if op1 >= op2 (unsigned): RIP <- target",
    ),
    "jb": _e(
        "jb",
        "x86-64",
        "control-flow",
        "Jump if unsigned below (CF==1).",
        "Unsigned conditional branch taken when op1 < op2.",
        "if op1 < op2 (unsigned): RIP <- target",
    ),
    "jbe": _e(
        "jbe",
        "x86-64",
        "control-flow",
        "Jump if unsigned below or equal (CF==1 or ZF==1).",
        "Unsigned conditional branch taken when op1 <= op2.",
        "if op1 <= op2 (unsigned): RIP <- target",
    ),
    "cmovg": _e(
        "cmovg",
        "x86-64",
        "branchless",
        "Conditional move if signed greater.",
        "Branchless select: copies src to dst only if signed greater, avoiding branch misprediction.",
        "if op1 > op2: dst <- src",
    ),
    "cmovge": _e(
        "cmovge",
        "x86-64",
        "branchless",
        "Conditional move if signed greater or equal.",
        "Branchless select on SF==OF.",
        "if op1 >= op2: dst <- src",
    ),
    "cmovl": _e(
        "cmovl",
        "x86-64",
        "branchless",
        "Conditional move if signed less.",
        "Branchless select on SF!=OF.",
        "if op1 < op2: dst <- src",
    ),
    "cmovle": _e(
        "cmovle",
        "x86-64",
        "branchless",
        "Conditional move if signed less or equal.",
        "Branchless select on ZF==1 or SF!=OF.",
        "if op1 <= op2: dst <- src",
    ),
    "cmove": _e(
        "cmove",
        "x86-64",
        "branchless",
        "Conditional move if equal (ZF==1).",
        "Branchless select when equal.",
        "if ZF==1: dst <- src",
    ),
    "cmovne": _e(
        "cmovne",
        "x86-64",
        "branchless",
        "Conditional move if not equal (ZF==0).",
        "Branchless select when not equal.",
        "if ZF==0: dst <- src",
    ),
    "push": _e(
        "push",
        "x86-64",
        "stack",
        "Push value onto stack.",
        "Decrements RSP by 8 and writes operand to [RSP].",
        "RSP -= 8; [RSP] <- src",
    ),
    "pop": _e(
        "pop",
        "x86-64",
        "stack",
        "Pop value from stack.",
        "Reads [RSP] into destination and increments RSP by 8.",
        "dst <- [RSP]; RSP += 8",
    ),
    "call": _e(
        "call",
        "x86-64",
        "control-flow",
        "Call subroutine.",
        "Pushes return address onto stack and jumps to target function.",
        "push(next_RIP); RIP <- target",
    ),
    "ret": _e(
        "ret",
        "x86-64",
        "control-flow",
        "Return from subroutine.",
        "Pops return address from stack into RIP.",
        "RIP <- pop()",
    ),
    "nop": _e(
        "nop",
        "x86-64",
        "misc",
        "No operation.",
        "Does nothing; compilers emit multi-byte NOPs to align hot loop targets.",
        "no state change",
    ),
    "cdq": _e(
        "cdq",
        "x86-64",
        "arithmetic",
        "Sign-extend EAX into EDX:EAX.",
        "Prepares signed 64-bit dividend in EDX:EAX before 32-bit `idiv`.",
        "EDX <- sign_bit(EAX)",
    ),
    "cqo": _e(
        "cqo",
        "x86-64",
        "arithmetic",
        "Sign-extend RAX into RDX:RAX.",
        "Prepares signed 128-bit dividend in RDX:RAX before 64-bit `idiv`.",
        "RDX <- sign_bit(RAX)",
    ),
    "pxor": _e(
        "pxor",
        "x86-64",
        "simd",
        "Packed bitwise XOR on XMM register.",
        "Often used as `pxor xmm0, xmm0` to zero an SSE/SIMD vector register.",
        "xmm_dst <- xmm_dst ^ xmm_src",
    ),
    "xorps": _e(
        "xorps",
        "x86-64",
        "simd",
        "Bitwise XOR of packed single-precision floats.",
        "`xorps xmm0, xmm0` zeroes a floating-point XMM register.",
        "xmm_dst <- xmm_dst ^ xmm_src",
    ),
    "movaps": _e(
        "movaps",
        "x86-64",
        "simd",
        "Move aligned packed single-precision floats (128-bit).",
        "Transfers 16 bytes between XMM registers or 16-byte-aligned memory.",
        "dst128 <- src128",
    ),
    "movups": _e(
        "movups",
        "x86-64",
        "simd",
        "Move unaligned packed single-precision floats (128-bit).",
        "Transfers 16 bytes without requiring 16-byte alignment.",
        "dst128 <- src128",
    ),
    "addss": _e(
        "addss",
        "x86-64",
        "simd",
        "Add scalar single-precision float (32-bit).",
        "Adds lowest float lane of src to dst.",
        "dst[0] <- dst[0] + src[0]",
    ),
    "addsd": _e(
        "addsd",
        "x86-64",
        "simd",
        "Add scalar double-precision float (64-bit).",
        "Adds lowest double lane of src to dst.",
        "dst[0] <- dst[0] + src[0]",
    ),
    "mulss": _e(
        "mulss",
        "x86-64",
        "simd",
        "Multiply scalar single-precision float (32-bit).",
        "Multiplies lowest float lane of dst by src.",
        "dst[0] <- dst[0] * src[0]",
    ),
    "mulsd": _e(
        "mulsd",
        "x86-64",
        "simd",
        "Multiply scalar double-precision float (64-bit).",
        "Multiplies lowest double lane of dst by src.",
        "dst[0] <- dst[0] * src[0]",
    ),
    "endbr64": _e(
        "endbr64",
        "x86-64",
        "security",
        "Intel CET indirect branch landing pad.",
        "Marks a valid indirect jump/call target under Control-Flow Enforcement Technology; acts as a NOP on older CPUs.",
        "CET landing pad",
    ),
    "ud2": _e(
        "ud2",
        "x86-64",
        "misc",
        "Undefined instruction trap.",
        "Intentionally raises #UD (invalid opcode); emitted for unreachable code or UB traps.",
        "raise #UD",
    ),
}

_ARM64_OPCODES: dict[str, OpcodeInfo] = {
    "mov": _e(
        "mov",
        "arm64",
        "data-transfer",
        "Move register or immediate into destination register.",
        "Copies operand into Xd/Wd.",
        "Rd <- src",
    ),
    "ldr": _e(
        "ldr",
        "arm64",
        "memory",
        "Load register from memory.",
        "Loads 32/64-bit value from memory address into register.",
        "Rt <- *addr",
    ),
    "ldp": _e(
        "ldp",
        "arm64",
        "memory",
        "Load pair of registers from memory.",
        "Commonly used in function epilogues to restore frame pointer (x29) and link register (x30).",
        "Rt1, Rt2 <- *addr",
    ),
    "str": _e(
        "str",
        "arm64",
        "memory",
        "Store register to memory.",
        "Writes register value to memory address.",
        "*addr <- Rt",
    ),
    "stp": _e(
        "stp",
        "arm64",
        "memory",
        "Store pair of registers to memory.",
        "Commonly used in function prologues (`stp x29, x30, [sp, #-16]!`).",
        "*addr <- Rt1, Rt2",
    ),
    "add": _e(
        "add",
        "arm64",
        "arithmetic",
        "Integer addition (3-operand).",
        "Adds Rn and shifted register/immediate into Rd.",
        "Rd <- Rn + op2",
    ),
    "sub": _e(
        "sub",
        "arm64",
        "arithmetic",
        "Integer subtraction (3-operand).",
        "Subtracts op2 from Rn into Rd.",
        "Rd <- Rn - op2",
    ),
    "mul": _e(
        "mul",
        "arm64",
        "arithmetic",
        "Integer multiplication.",
        "Multiplies Rn and Rm, storing low 32/64 bits into Rd.",
        "Rd <- Rn * Rm",
    ),
    "madd": _e(
        "madd",
        "arm64",
        "arithmetic",
        "Multiply-add (fused integer MAC).",
        "Computes Ra + (Rn * Rm) in a single instruction.",
        "Rd <- Ra + Rn * Rm",
    ),
    "cmp": _e(
        "cmp",
        "arm64",
        "compare",
        "Compare operands (alias of SUBS with XZR).",
        "Updates NZCV condition flags from Rn - op2.",
        "flags <- Rn - op2",
    ),
    "csel": _e(
        "csel",
        "arm64",
        "branchless",
        "Conditional select.",
        "Branchless select: Rd = cond ? Rn : Rm.",
        "Rd <- cond ? Rn : Rm",
    ),
    "b": _e(
        "b",
        "arm64",
        "control-flow",
        "Unconditional PC-relative branch.",
        "Jumps to label.",
        "PC <- target",
    ),
    "bl": _e(
        "bl",
        "arm64",
        "control-flow",
        "Branch with link (function call).",
        "Stores return address in link register X30 and jumps to target.",
        "X30 <- next_PC; PC <- target",
    ),
    "ret": _e(
        "ret",
        "arm64",
        "control-flow",
        "Return from subroutine.",
        "Jumps to address in link register X30 (or specified register).",
        "PC <- X30",
    ),
    "cbz": _e(
        "cbz",
        "arm64",
        "control-flow",
        "Compare and branch if zero.",
        "Branches to label if Rt == 0 without modifying condition flags.",
        "if Rt == 0: PC <- target",
    ),
    "cbnz": _e(
        "cbnz",
        "arm64",
        "control-flow",
        "Compare and branch if non-zero.",
        "Branches to label if Rt != 0 without modifying condition flags.",
        "if Rt != 0: PC <- target",
    ),
    "adrp": _e(
        "adrp",
        "arm64",
        "address-arithmetic",
        "Compute 4KB page address of PC-relative symbol.",
        "Paired with `add` or `ldr` to address globals/constants within +/-4 GB.",
        "Rd <- page(symbol)",
    ),
}

_PYTHON_OPCODES: dict[str, OpcodeInfo] = {
    "RESUME": _e(
        "RESUME",
        "python-dis",
        "frame",
        "Frame entry / generator resume checkpoint.",
        "No-op placeholder where CPython checks eval-breaker interrupts and tracing hooks.",
        "check interrupts",
    ),
    "LOAD_FAST": _e(
        "LOAD_FAST",
        "python-dis",
        "locals",
        "Push local variable onto evaluation stack.",
        "O(1) array lookup into the frame's fast-locals table.",
        "stack.push(locals[i])",
    ),
    "LOAD_FAST_LOAD_FAST": _e(
        "LOAD_FAST_LOAD_FAST",
        "python-dis",
        "locals",
        "Superinstruction pushing two local variables.",
        "CPython 3.12+ fused opcode pushing locals[i] then locals[j] in one dispatch.",
        "stack.push(locals[i], locals[j])",
    ),
    "STORE_FAST": _e(
        "STORE_FAST",
        "python-dis",
        "locals",
        "Pop TOS into local variable.",
        "Stores top of stack into frame fast-locals slot.",
        "locals[i] <- stack.pop()",
    ),
    "LOAD_CONST": _e(
        "LOAD_CONST",
        "python-dis",
        "constants",
        "Push constant from co_consts onto stack.",
        "Loads literals, nested code objects, or None.",
        "stack.push(co_consts[i])",
    ),
    "LOAD_GLOBAL": _e(
        "LOAD_GLOBAL",
        "python-dis",
        "globals",
        "Push global or builtin name onto stack.",
        "Looks up name in globals/builtins (inline-cached in 3.11+).",
        "stack.push(globals[name])",
    ),
    "LOAD_NAME": _e(
        "LOAD_NAME",
        "python-dis",
        "names",
        "Push module/class-scope name onto stack.",
        "Searches locals -> globals -> builtins.",
        "stack.push(lookup(name))",
    ),
    "STORE_NAME": _e(
        "STORE_NAME",
        "python-dis",
        "names",
        "Bind TOS to name in current namespace.",
        "Used at module and class body scope.",
        "ns[name] <- stack.pop()",
    ),
    "BINARY_OP": _e(
        "BINARY_OP",
        "python-dis",
        "arithmetic",
        "Execute binary operator (+, -, *, //, %, etc.).",
        "Pops rhs and lhs, applies operator arg, pushes result (adaptive-specialized in 3.11+).",
        "rhs, lhs = pop2(); push(lhs op rhs)",
    ),
    "COMPARE_OP": _e(
        "COMPARE_OP",
        "python-dis",
        "compare",
        "Compare two stack values (<, <=, ==, !=, >, >=).",
        "Pops two operands and pushes boolean comparison result.",
        "push(lhs cmp rhs)",
    ),
    "POP_JUMP_IF_FALSE": _e(
        "POP_JUMP_IF_FALSE",
        "python-dis",
        "control-flow",
        "Pop TOS and jump if falsy.",
        "Drives `if`/`while` branches.",
        "if not pop(): ip <- target",
    ),
    "POP_JUMP_IF_TRUE": _e(
        "POP_JUMP_IF_TRUE",
        "python-dis",
        "control-flow",
        "Pop TOS and jump if truthy.",
        "Used for `assert` fast-paths and short-circuit `or`.",
        "if pop(): ip <- target",
    ),
    "JUMP_BACKWARD": _e(
        "JUMP_BACKWARD",
        "python-dis",
        "control-flow",
        "Jump backwards to loop header.",
        "Also checks CPython eval-breaker (signals / GIL switch).",
        "ip <- target",
    ),
    "FOR_ITER": _e(
        "FOR_ITER",
        "python-dis",
        "iteration",
        "Advance iterator on TOS or exit loop.",
        "Calls next(iter); pushes next item or jumps past loop on StopIteration.",
        "push(next(TOS)) or jump",
    ),
    "GET_ITER": _e(
        "GET_ITER",
        "python-dis",
        "iteration",
        "Convert TOS into an iterator.",
        "Equivalent to `iter(TOS)` at loop entry.",
        "TOS <- iter(TOS)",
    ),
    "CALL": _e(
        "CALL",
        "python-dis",
        "call",
        "Invoke callable with positional/keyword arguments.",
        "Pops callable and arguments, pushes return value.",
        "push(func(*args))",
    ),
    "MAKE_FUNCTION": _e(
        "MAKE_FUNCTION",
        "python-dis",
        "function",
        "Construct a new function object from a code object.",
        "Pops code object (and optional defaults/closure) and pushes function.",
        "push(function(code))",
    ),
    "RETURN_VALUE": _e(
        "RETURN_VALUE",
        "python-dis",
        "control-flow",
        "Return TOS to caller.",
        "Exits current Python frame returning top of stack.",
        "return stack.pop()",
    ),
    "RETURN_CONST": _e(
        "RETURN_CONST",
        "python-dis",
        "control-flow",
        "Return constant directly from co_consts.",
        "CPython 3.12+ fused `LOAD_CONST` + `RETURN_VALUE`.",
        "return co_consts[i]",
    ),
    "LOAD_ASSERTION_ERROR": _e(
        "LOAD_ASSERTION_ERROR",
        "python-dis",
        "exceptions",
        "Push builtin AssertionError exception type.",
        "Emitted for `assert` statements; completely stripped under `-O1`/`-O2`.",
        "stack.push(AssertionError)",
    ),
    "RAISE_VARARGS": _e(
        "RAISE_VARARGS",
        "python-dis",
        "exceptions",
        "Raise an exception.",
        "Pops 0, 1, or 2 operands and initiates exception unwinding.",
        "raise exc",
    ),
    "POP_TOP": _e(
        "POP_TOP",
        "python-dis",
        "stack",
        "Discard top-of-stack value.",
        "Drops unused expression result.",
        "stack.pop()",
    ),
}

_JVM_OPCODES: dict[str, OpcodeInfo] = {
    "aload": _e(
        "aload",
        "jvm",
        "locals",
        "Push object reference from local variable slot.",
        "Loads reference from local variable index onto operand stack.",
        "stack.push(locals[idx])",
    ),
    "iload": _e(
        "iload",
        "jvm",
        "locals",
        "Push 32-bit int from local variable slot.",
        "Loads int from local slot onto operand stack (`iload_0`..`iload_3` are compact 1-byte forms).",
        "stack.push(int locals[idx])",
    ),
    "istore": _e(
        "istore",
        "jvm",
        "locals",
        "Pop 32-bit int into local variable slot.",
        "Stores top of operand stack into local int slot (`istore_0`..`istore_3` are 1-byte forms).",
        "locals[idx] <- stack.pop()",
    ),
    "iconst": _e(
        "iconst",
        "jvm",
        "constants",
        "Push small int constant (-1..5) onto stack.",
        "Single-byte constant load (`iconst_0`..`iconst_5`, `iconst_m1`).",
        "stack.push(const)",
    ),
    "bipush": _e(
        "bipush",
        "jvm",
        "constants",
        "Push sign-extended byte constant onto stack.",
        "Pushes 8-bit signed integer literal (-128..127).",
        "stack.push((int) byte)",
    ),
    "ldc": _e(
        "ldc",
        "jvm",
        "constants",
        "Push item from runtime constant pool.",
        "Loads String, int, float, or Class literal from constant pool.",
        "stack.push(cp[idx])",
    ),
    "iadd": _e(
        "iadd",
        "jvm",
        "arithmetic",
        "Add two 32-bit ints on stack.",
        "Pops two ints, pushes their wrapping 32-bit sum.",
        "push(a + b)",
    ),
    "isub": _e(
        "isub",
        "jvm",
        "arithmetic",
        "Subtract two 32-bit ints on stack.",
        "Pops v2 and v1, pushes v1 - v2.",
        "push(a - b)",
    ),
    "imul": _e(
        "imul",
        "jvm",
        "arithmetic",
        "Multiply two 32-bit ints on stack.",
        "Pops two ints, pushes their 32-bit product.",
        "push(a * b)",
    ),
    "idiv": _e(
        "idiv",
        "jvm",
        "arithmetic",
        "Divide two 32-bit ints on stack.",
        "Pops divisor and dividend, pushes integer quotient (throws ArithmeticException on /0).",
        "push(a / b)",
    ),
    "iinc": _e(
        "iinc",
        "jvm",
        "arithmetic",
        "Increment local int variable in-place.",
        "Adds signed byte constant directly to local variable without touching operand stack.",
        "locals[idx] += const",
    ),
    "if_icmpge": _e(
        "if_icmpge",
        "jvm",
        "control-flow",
        "Branch if int1 >= int2.",
        "Pops two ints and branches to target bytecode offset if v1 >= v2.",
        "if a >= b: pc <- target",
    ),
    "if_icmplt": _e(
        "if_icmplt",
        "jvm",
        "control-flow",
        "Branch if int1 < int2.",
        "Pops two ints and branches if v1 < v2.",
        "if a < b: pc <- target",
    ),
    "if_icmpeq": _e(
        "if_icmpeq",
        "jvm",
        "control-flow",
        "Branch if int1 == int2.",
        "Pops two ints and branches if equal.",
        "if a == b: pc <- target",
    ),
    "if_icmpne": _e(
        "if_icmpne",
        "jvm",
        "control-flow",
        "Branch if int1 != int2.",
        "Pops two ints and branches if unequal.",
        "if a != b: pc <- target",
    ),
    "goto": _e(
        "goto",
        "jvm",
        "control-flow",
        "Unconditional bytecode branch.",
        "Jumps to target bytecode offset within method.",
        "pc <- target",
    ),
    "invokespecial": _e(
        "invokespecial",
        "jvm",
        "call",
        "Invoke constructor, private, or superclass method.",
        "Non-virtual dispatch used for `<init>` constructors and `super` calls.",
        "call special method",
    ),
    "invokevirtual": _e(
        "invokevirtual",
        "jvm",
        "call",
        "Invoke virtual instance method.",
        "Dispatches based on runtime class of receiver object.",
        "call virtual method",
    ),
    "invokestatic": _e(
        "invokestatic",
        "jvm",
        "call",
        "Invoke static class method.",
        "Calls static method directly with no `this` receiver.",
        "call static method",
    ),
    "invokedynamic": _e(
        "invokedynamic",
        "jvm",
        "call",
        "Invoke dynamically-linked call site.",
        "Powers Java lambdas, string concatenation, and record methods via bootstrap methods.",
        "bootstrap + call",
    ),
    "return": _e(
        "return",
        "jvm",
        "control-flow",
        "Return void from method.",
        "Exits current JVM method frame.",
        "return void",
    ),
    "ireturn": _e(
        "ireturn",
        "jvm",
        "control-flow",
        "Return 32-bit int from method.",
        "Pops int from operand stack and returns it to caller.",
        "return (int) pop()",
    ),
    "areturn": _e(
        "areturn",
        "jvm",
        "control-flow",
        "Return object reference from method.",
        "Pops reference from operand stack and returns it to caller.",
        "return (ref) pop()",
    ),
}

_WASM_OPCODES: dict[str, OpcodeInfo] = {
    "local.get": _e(
        "local.get",
        "wasm",
        "locals",
        "Push local variable / parameter onto value stack.",
        "Reads function parameter or local slot by index.",
        "stack.push(local[idx])",
    ),
    "local.set": _e(
        "local.set",
        "wasm",
        "locals",
        "Pop value into local variable.",
        "Stores top of value stack into local slot.",
        "local[idx] <- stack.pop()",
    ),
    "local.tee": _e(
        "local.tee",
        "wasm",
        "locals",
        "Store top of stack into local without popping.",
        "Like `local.set` while keeping the value on the stack.",
        "local[idx] <- TOS",
    ),
    "i32.const": _e(
        "i32.const",
        "wasm",
        "constants",
        "Push 32-bit integer constant.",
        "Pushes an immediate i32 onto the WebAssembly stack.",
        "stack.push(imm)",
    ),
    "i32.add": _e(
        "i32.add",
        "wasm",
        "arithmetic",
        "Add two i32 values.",
        "Pops two i32 operands and pushes their wrapping sum.",
        "push(a + b)",
    ),
    "i32.sub": _e(
        "i32.sub",
        "wasm",
        "arithmetic",
        "Subtract two i32 values.",
        "Pops b and a, pushes a - b.",
        "push(a - b)",
    ),
    "i32.mul": _e(
        "i32.mul",
        "wasm",
        "arithmetic",
        "Multiply two i32 values.",
        "Pops two i32 operands and pushes their wrapping product.",
        "push(a * b)",
    ),
    "i32.gt_s": _e(
        "i32.gt_s",
        "wasm",
        "compare",
        "Signed 32-bit greater-than comparison.",
        "Pushes 1 if a > b (signed), else 0.",
        "push(a > b ? 1 : 0)",
    ),
    "i32.lt_s": _e(
        "i32.lt_s",
        "wasm",
        "compare",
        "Signed 32-bit less-than comparison.",
        "Pushes 1 if a < b (signed), else 0.",
        "push(a < b ? 1 : 0)",
    ),
    "select": _e(
        "select",
        "wasm",
        "branchless",
        "Ternary select from stack.",
        "Pops condition c, val2, val1; pushes val1 if c != 0 else val2.",
        "push(c ? v1 : v2)",
    ),
    "call": _e(
        "call",
        "wasm",
        "control-flow",
        "Call WebAssembly function by index or name.",
        "Pops arguments and pushes return value(s).",
        "push(fn(*args))",
    ),
    "return": _e(
        "return",
        "wasm",
        "control-flow",
        "Return from current WebAssembly function.",
        "Unwinds structured blocks and returns top value(s).",
        "return TOS",
    ),
    "end": _e(
        "end",
        "wasm",
        "control-flow",
        "End of function, block, loop, or if.",
        "Closes the innermost structured WebAssembly control block.",
        "close block",
    ),
}

_ATT_EXACT_ALIASES: dict[str, str] = {
    "movzbl": "movzx",
    "movzwl": "movzx",
    "movzbq": "movzx",
    "movzwq": "movzx",
    "movsbl": "movsx",
    "movswl": "movsx",
    "movslq": "movsxd",
    "cltd": "cdq",
    "cqto": "cqo",
    "retq": "ret",
    "callq": "call",
    "jmpq": "jmp",
    "nopw": "nop",
    "nopl": "nop",
}


def extract_mnemonic_from_line(line_text: str) -> str | None:
    """Extract the instruction mnemonic from an assembly, objdump, Python, JVM, or WAT line."""
    text = line_text.strip()
    if not text or text.endswith(":") or text.startswith((";", "#", "//")):
        return None
    text = _OBJDUMP_PREFIX_RE.sub("", text)
    text = _MCA_PREFIX_RE.sub("", text)
    text = _JAVAP_PREFIX_RE.sub("", text)
    text = _PY_DIS_PREFIX_RE.sub("", text)
    text = text.lstrip("(").strip()
    if not text:
        return None
    token = text.split()[0].rstrip(",;:)")
    return token or None


def _lookup_x86(raw: str) -> OpcodeInfo | None:
    key = raw.lower()
    if key in _X86_OPCODES:
        return _X86_OPCODES[key]
    alias = _ATT_EXACT_ALIASES.get(key)
    if alias and alias in _X86_OPCODES:
        return _X86_OPCODES[alias]
    # Strip AT&T operand-size suffix (b/w/l/q) when stem is a known x86 opcode.
    if len(key) >= 3 and key[-1] in ("b", "w", "l", "q"):
        stem = key[:-1]
        if stem in _X86_OPCODES:
            return _X86_OPCODES[stem]
    return None


def _lookup_jvm(raw: str) -> OpcodeInfo | None:
    key = raw.lower()
    if key in _JVM_OPCODES:
        return _JVM_OPCODES[key]
    # Handle compact forms like iload_0, aload_0, istore_2, iconst_0, iconst_m1
    if "_" in key:
        base = key.split("_", 1)[0]
        if base in _JVM_OPCODES:
            return _JVM_OPCODES[base]
    return None


def _lookup_arm64(raw: str) -> OpcodeInfo | None:
    key = raw.lower()
    if key in _ARM64_OPCODES:
        return _ARM64_OPCODES[key]
    if key.startswith("b."):
        return _e(
            key,
            "arm64",
            "control-flow",
            f"Conditional PC-relative branch ({key[2:].upper()}).",
            "Branches to target label when NZCV flags satisfy the condition code.",
            f"if {key[2:].upper()}: PC <- target",
        )
    return None


def explain_opcode(
    mnemonic_or_line: str,
    *,
    arch: str = "auto",
    compiler_id: str | None = None,
    target: str | None = None,
) -> OpcodeInfo | None:
    """Look up an offline explanation for an instruction mnemonic or full assembly line."""
    token = mnemonic_or_line.strip()
    if " " in token or "\t" in token or ":" in token:
        extracted = extract_mnemonic_from_line(token)
        if not extracted:
            return None
        token = extracted

    effective_arch = arch.strip().lower()
    if effective_arch == "auto" and target:
        tgt = target.strip().lower()
        if tgt.startswith(("aarch64", "arm64")):
            effective_arch = "arm64"
        elif tgt.startswith("wasm"):
            effective_arch = "wasm"
        elif tgt.startswith("cpython"):
            effective_arch = "python"
        elif tgt == "jvm":
            effective_arch = "jvm"
    if effective_arch == "auto" and compiler_id:
        cid = compiler_id.strip().lower()
        if cid in ("python-dis", "python", "py", "dis"):
            effective_arch = "python"
        elif cid in ("java", "javac", "javap", "jvm"):
            effective_arch = "jvm"
        elif cid in ("wasm", "wat"):
            effective_arch = "wasm"
        elif "arm64" in cid or "aarch64" in cid:
            effective_arch = "arm64"

    if effective_arch == "python":
        return _PYTHON_OPCODES.get(token.upper())
    if effective_arch == "jvm":
        return _lookup_jvm(token)
    if effective_arch == "wasm":
        return _WASM_OPCODES.get(token.lower())
    if effective_arch == "arm64":
        return _lookup_arm64(token)
    if effective_arch in ("x86", "x86-64", "x86_64"):
        return _lookup_x86(token)

    # Auto cross-ISA order: Python UPPER_CASE -> WASM dotted -> x86 -> JVM -> ARM64
    if token.isupper() and token in _PYTHON_OPCODES:
        return _PYTHON_OPCODES[token]
    if "." in token and token.lower() in _WASM_OPCODES:
        return _WASM_OPCODES[token.lower()]
    return (
        _lookup_x86(token)
        or _lookup_jvm(token)
        or _lookup_arm64(token)
        or _PYTHON_OPCODES.get(token.upper())
        or _WASM_OPCODES.get(token.lower())
    )
