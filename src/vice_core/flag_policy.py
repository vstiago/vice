"""Declarative per-adapter compiler flag allowlists (default = reject).

Untrusted callers (MCP agents today, possibly other sources later) may only pass
compiler flags that an adapter's :class:`FlagPolicy` explicitly allows. Anything
not matched by the allowlist is rejected, so newly discovered dangerous driver
flags are blocked by default instead of needing a denylist entry.

Matching works on a *normalized* spelling of each token:

- ``gnu`` style (GCC/Clang/rustc/javac/Go/Zig): ``--flag`` is treated as ``-flag``.
- ``msvc`` style (``cl.exe``): ``-Flag`` is treated as ``/Flag``.
- ``raw`` style (user-declared custom compilers): no normalization.

Flags that take a value (:class:`ValueFlag`) are recognized both in separate
(``-D NAME``) and joined (``-DNAME``, ``--target=x``) spellings and validate the value.
The original (non-normalized) tokens are what get passed to the compiler.

Stdlib-only (AGENTS.md rule 1).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

FlagStyle = Literal["gnu", "msvc", "raw"]
ValueValidator = Callable[[str], bool]

#: Conservative token for flag values: no path separators, spaces, quotes, ``=`` or leading ``-``.
SAFE_VALUE_RE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.,+-]*")


class FlagPolicyError(ValueError):
    """Raised when an argument is not permitted by a :class:`FlagPolicy`."""


def regex_value(pattern: str) -> ValueValidator:
    """Return a validator that fully matches ``pattern`` against a flag value."""
    compiled = re.compile(pattern)
    return lambda value: compiled.fullmatch(value) is not None


def is_safe_value(value: str) -> bool:
    """Return True for short alphanumeric values without path or shell characters."""
    return len(value) <= 256 and SAFE_VALUE_RE.fullmatch(value) is not None


_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_SEP_RE = re.compile(r"[\\/]+")


def is_project_relative_path(value: str) -> bool:
    """Accept relative paths that cannot escape the working directory.

    Rejects absolute POSIX/Windows paths, drive letters, UNC paths, ``..`` segments,
    and spellings with special driver meaning (leading ``-``, ``=``, ``$``, ``~``, ``@``).
    """
    if not value or len(value) > 1024:
        return False
    if any(ch in value for ch in ("\x00", "\n", "\r")):
        return False
    if value.startswith(("-", "=", "$", "~", "@", "/", "\\")) or _DRIVE_RE.match(value):
        return False
    return ".." not in _SEP_RE.split(value)


_MACRO_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\([A-Za-z0-9_, .]*\))?(=[^\x00\r\n]{0,1024})?")


def is_macro_definition(value: str) -> bool:
    """Accept ``NAME``, ``NAME=value`` and ``NAME(args)=value`` macro definitions."""
    return _MACRO_RE.fullmatch(value) is not None


def is_macro_name(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is not None


@dataclass(frozen=True)
class ValueFlag:
    """A flag taking one value, accepted in separate and/or joined spellings.

    ``flag`` uses the normalized spelling for the policy's style. ``joiners`` lists
    the accepted joined forms: ``""`` for ``-DNAME`` and ``"="`` for ``--target=x``.
    """

    flag: str
    value: ValueValidator
    joiners: tuple[str, ...] = ("",)
    separate: bool = True


@dataclass(frozen=True)
class FlagPolicy:
    """Allowlist of compiler flags an untrusted caller may pass to one adapter."""

    name: str
    style: FlagStyle = "gnu"
    exact: frozenset[str] = frozenset()
    patterns: tuple[re.Pattern[str], ...] = ()
    value_flags: tuple[ValueFlag, ...] = ()
    prefixes: tuple[str, ...] = field(default=())

    def merged(self, other: FlagPolicy, *, name: str | None = None) -> FlagPolicy:
        """Return a policy that allows everything allowed by ``self`` or ``other``."""
        if other.style != self.style:
            raise ValueError("Cannot merge flag policies with different styles")
        return FlagPolicy(
            name=name or f"{self.name}+{other.name}",
            style=self.style,
            exact=self.exact | other.exact,
            patterns=(*self.patterns, *other.patterns),
            value_flags=(*self.value_flags, *other.value_flags),
            prefixes=(*self.prefixes, *other.prefixes),
        )


def normalize_flag(token: str, style: FlagStyle) -> str:
    """Return the canonical spelling of ``token`` used for allowlist matching."""
    if style == "gnu":
        if token.startswith("--") and len(token) > 2 and token[2] != "-":
            return token[1:]
        return token
    if style == "msvc":
        if token.startswith("-") and len(token) > 1 and token[1] != "-":
            return "/" + token[1:]
        return token
    return token


def _has_control_chars(token: str) -> bool:
    return any(ch in token for ch in ("\x00", "\n", "\r"))


def check_args(args: Sequence[str], policy: FlagPolicy | None, *, source: str = "request") -> None:
    """Raise :class:`FlagPolicyError` unless every token in ``args`` is allowlisted.

    ``policy=None`` means the adapter declares no allowlist: any argument is rejected.
    """
    if not args:
        return
    if policy is None:
        raise FlagPolicyError(
            f"Compiler flags are not allowed in this {source} for this compiler: {args[0]!r}"
        )
    idx = 0
    count = len(args)
    while idx < count:
        tok = args[idx]
        if not isinstance(tok, str) or not tok or _has_control_chars(tok) or tok.startswith("@"):
            raise FlagPolicyError(f"Disallowed compiler flag in {source}: {tok!r}")
        consumed = _match_token(policy, tok, args[idx + 1] if idx + 1 < count else None)
        if consumed == 0:
            raise FlagPolicyError(
                f"Disallowed compiler flag in {source}: {tok!r} "
                f"(not in the {policy.name} allowlist)"
            )
        idx += consumed


def _match_token(policy: FlagPolicy, tok: str, nxt: str | None) -> int:
    norm = normalize_flag(tok, policy.style)
    if norm in policy.exact:
        return 1
    if any(pat.fullmatch(norm) for pat in policy.patterns):
        return 1
    if any(norm.startswith(p) for p in policy.prefixes):
        return 1
    for vf in policy.value_flags:
        if norm == vf.flag:
            if not vf.separate or nxt is None or _has_control_chars(nxt):
                continue
            if vf.value(nxt):
                return 2
            continue
        for joiner in vf.joiners:
            head = vf.flag + joiner
            if len(norm) > len(head) and norm.startswith(head) and vf.value(norm[len(head) :]):
                return 1
    return 0


def is_allowed(args: Sequence[str], policy: FlagPolicy | None) -> bool:
    try:
        check_args(args, policy)
    except FlagPolicyError:
        return False
    return True


def adapter_flag_policy(adapter: object) -> FlagPolicy | None:
    """Return the optional ``flag_policy()`` declared by an adapter (``None`` = reject)."""
    from vice_core.adapters.base import FlagPolicyAdapter

    if not isinstance(adapter, FlagPolicyAdapter) or not callable(adapter.flag_policy):
        return None
    policy = adapter.flag_policy()
    return policy if isinstance(policy, FlagPolicy) else None


def policy_from_user_allowlist(name: str, entries: Iterable[str]) -> FlagPolicy:
    """Build a raw-style policy from a user-owned ``mcp_allowed_args`` list.

    Entries match tokens exactly; an entry ending in ``*`` matches by prefix.
    """
    exact: set[str] = set()
    prefixes: list[str] = []
    for entry in entries:
        if entry.endswith("*"):
            if len(entry) > 1:
                prefixes.append(entry[:-1])
        else:
            exact.add(entry)
    return FlagPolicy(name=name, style="raw", exact=frozenset(exact), prefixes=tuple(prefixes))


# ---------------------------------------------------------------------------
# Built-in policies
# ---------------------------------------------------------------------------


def _re(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p) for p in patterns)


# -f<name> / -fno-<name> toggles that only affect code generation or diagnostics.
_GNU_F_TOGGLES: tuple[str, ...] = (
    "addrsig",
    "aligned-allocation",
    "aligned-new",
    "approx-func",
    "asm",
    "associative-math",
    "asynchronous-unwind-tables",
    "builtin",
    "caret-diagnostics",
    "char8_t",
    "color-diagnostics",
    "common",
    "concepts",
    "coroutines",
    "cx-limited-range",
    "cxx-exceptions",
    "data-sections",
    "delayed-template-parsing",
    "devirtualize",
    "devirtualize-speculatively",
    "diagnostics-show-option",
    "discard-value-names",
    "early-inlining",
    "elide-constructors",
    "emulated-tls",
    "exceptions",
    "fast-math",
    "finite-math-only",
    "freestanding",
    "function-sections",
    "gcse",
    "gnu-keywords",
    "honor-infinities",
    "honor-nans",
    "hosted",
    "ident",
    "inline",
    "inline-functions",
    "inline-functions-called-once",
    "inline-small-functions",
    "ipa-cp",
    "ipa-icf",
    "ipa-pta",
    "ipa-sra",
    "jump-tables",
    "keep-inline-functions",
    "keep-static-consts",
    "loop-interchange",
    "math-errno",
    "merge-all-constants",
    "merge-constants",
    "ms-compatibility",
    "ms-extensions",
    "omit-frame-pointer",
    "openmp",
    "openmp-simd",
    "optimize-sibling-calls",
    "pack-struct",
    "peel-loops",
    "permissive",
    "pic",
    "PIC",
    "pie",
    "PIE",
    "plt",
    "prefetch-loop-arrays",
    "reciprocal-math",
    "rounding-math",
    "rtti",
    "sanitize-recover",
    "sanitize-trap",
    "schedule-insns",
    "schedule-insns2",
    "semantic-interposition",
    "short-enums",
    "show-column",
    "signed-char",
    "signed-zeros",
    "single-precision-constant",
    "sized-deallocation",
    "slp-vectorize",
    "split-stack",
    "stack-check",
    "stack-clash-protection",
    "stack-protector",
    "stack-protector-all",
    "stack-protector-strong",
    "standalone-debug",
    "strict-aliasing",
    "strict-enums",
    "strict-float-cast-overflow",
    "strict-overflow",
    "strict-vtable-pointers",
    "threadsafe-statics",
    "tracer",
    "trapping-math",
    "trapv",
    "tree-loop-vectorize",
    "tree-pre",
    "tree-slp-vectorize",
    "tree-vectorize",
    "unroll-all-loops",
    "unroll-loops",
    "unsafe-math-optimizations",
    "unsigned-char",
    "unwind-tables",
    "use-cxa-atexit",
    "use-init-array",
    "vectorize",
    "verbose-asm",
    "wrapv",
    "zero-initialized-in-bss",
)

_GNU_F_VALUED: dict[str, str] = {
    "abi-version": r"\d{1,3}",
    "align-functions": r"\d{1,5}",
    "align-jumps": r"\d{1,5}",
    "align-labels": r"\d{1,5}",
    "align-loops": r"\d{1,5}",
    "cf-protection": r"full|branch|return|none|check",
    "constexpr-depth": r"\d{1,9}",
    "constexpr-steps": r"\d{1,12}",
    "diagnostics-color": r"always|never|auto",
    "excess-precision": r"fast|standard|16",
    "fp-contract": r"fast|on|off|fast-honor-pragmas",
    "fp-model": r"fast|precise|strict|except",
    "inline-limit": r"\d{1,9}",
    "lto": r"thin|full",
    "ms-compatibility-version": r"[0-9.]{1,16}",
    "no-sanitize": r"[a-z0-9][a-z0-9,-]{0,255}",
    "sanitize": r"[a-z0-9][a-z0-9,-]{0,255}",
    "sanitize-recover": r"[a-z0-9][a-z0-9,-]{0,255}",
    "sanitize-trap": r"[a-z0-9][a-z0-9,-]{0,255}",
    "strict-flex-arrays": r"[0-3]",
    "template-depth": r"\d{1,9}",
    "tls-model": r"global-dynamic|local-dynamic|initial-exec|local-exec",
    "trivial-auto-var-init": r"uninitialized|zero|pattern",
    "visibility": r"default|hidden|protected|internal",
    "zero-call-used-regs": r"[a-z][a-z-]{0,31}",
}

_GNU_M_DASHED: tuple[str, ...] = (
    "fix-cortex-a53-835769",
    "general-regs-only",
    "hard-float",
    "implicit-it",
    "indirect-branch-register",
    "long-calls",
    "omit-leaf-frame-pointer",
    "outline-atomics",
    "red-zone",
    "retpoline",
    "save-restore",
    "soft-float",
    "speculative-load-hardening",
    "strict-align",
    "thumb-interwork",
    "unaligned-access",
)

_GNU_M_VALUED: tuple[str, ...] = (
    "abi",
    "arch",
    "asm",
    "branch-protection",
    "cmodel",
    "code-model",
    "cpu",
    "float-abi",
    "fpmath",
    "fpu",
    "function-return",
    "indirect-branch",
    "prefer-vector-width",
    "stack-alignment",
    "stack-protector-guard",
    "stack-protector-guard-offset",
    "stack-protector-guard-reg",
    "sve-vector-bits",
    "tls-dialect",
    "tune",
)


def _alt(names: Iterable[str]) -> str:
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))


_LANG_RE = r"c|c\+\+|c-header|c\+\+-header|objective-c|objective-c\+\+|cuda|assembler|assembler-with-cpp|none"

GNU_CC_POLICY = FlagPolicy(
    name="gcc/clang",
    style="gnu",
    exact=frozenset(
        {
            "-ansi",
            "-pedantic",
            "-pedantic-errors",
            "-pthread",
            "-w",
            "-dA",
            "-dp",
            "-dP",
        }
    ),
    patterns=_re(
        r"-O([0-3sgz]|fast)?",
        r"-std=[A-Za-z0-9+:]{1,32}",
        r"-stdlib=(libc\+\+|libstdc\+\+|platform)",
        r"-g(0|1|2|3|gdb[0-3]?|dwarf(-[2-5])?|line-tables-only|line-directives-only|codeview"
        r"|column-info|no-column-info|btf|pubnames|no-pubnames)?",
        # Warnings: no commas, so -Wl,/-Wa,/-Wp, pass-through is impossible.
        r"-W(no-)?[A-Za-z0-9][A-Za-z0-9_+.=-]{0,127}",
        r"-f(no-)?(" + _alt(_GNU_F_TOGGLES) + r")",
        r"-f(?:" + "|".join(f"{re.escape(k)}=(?:{v})" for k, v in _GNU_F_VALUED.items()) + r")",
        r"-fopt-info(-[a-z]+){0,6}",
        # -m ISA toggles (-mavx2, -mno-sse4.2, -m64) and dashed toggles; -mllvm excluded below.
        r"-m(no-)?(?!llvm$)[a-z0-9][a-z0-9.]{0,31}",
        r"-m(no-)?(" + _alt(_GNU_M_DASHED) + r")",
        r"-m(" + _alt(_GNU_M_VALUED) + r")=[A-Za-z0-9_.][A-Za-z0-9_.,+-]{0,127}",
        r"-R(pass|pass-missed|pass-analysis)=[^\x00\r\n]{1,128}",
        # Optimization-remark controls that never name an output file. Record
        # *paths* (-foptimization-record-file=, -fsave-optimization-record,
        # -fopt-info-*=<file>) stay rejected: vice owns the temp record file.
        r"-foptimization-record-passes=[A-Za-z0-9_.*|-]{1,128}",
        r"-fdiagnostics-show-hotness",
        r"-fdiagnostics-hotness-threshold=(auto|\d{1,9})",
    ),
    value_flags=(
        ValueFlag("-D", is_macro_definition),
        ValueFlag("-U", is_macro_name),
        ValueFlag("-I", is_project_relative_path),
        ValueFlag("-isystem", is_project_relative_path),
        ValueFlag("-iquote", is_project_relative_path),
        ValueFlag("-idirafter", is_project_relative_path),
        ValueFlag("-target", regex_value(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"), joiners=("=",)),
        ValueFlag("-x", regex_value(_LANG_RE)),
    ),
)

# Extra preprocessor-only output controls for the `preprocess` view (`-E`).
PREPROCESS_POLICY = GNU_CC_POLICY.merged(
    FlagPolicy(
        name="preprocess",
        exact=frozenset({"-dM", "-dD", "-dI", "-dN", "-dU", "-P", "-C", "-CC"}),
    ),
    name="preprocess (gcc/clang -E)",
)

_MCA_TOGGLES: tuple[str, ...] = (
    "-timeline",
    "-bottleneck-analysis",
    "-dispatch-stats",
    "-register-file-stats",
    "-scheduler-stats",
    "-retire-stats",
    "-instruction-info",
    "-instruction-tables",
    "-resource-pressure",
    "-all-views",
    "-all-stats",
)

LLVM_MCA_POLICY = GNU_CC_POLICY.merged(
    FlagPolicy(
        name="llvm-mca",
        exact=frozenset(_MCA_TOGGLES),
        value_flags=(
            ValueFlag("-mcpu", is_safe_value, joiners=("=",)),
            ValueFlag("-mtriple", is_safe_value, joiners=("=",)),
            ValueFlag("-iterations", regex_value(r"\d{1,9}"), joiners=("=",)),
            ValueFlag("-output-asm-variant", regex_value(r"[01]"), joiners=("=",), separate=False),
            ValueFlag(
                "-skip-unsupported-instructions", is_safe_value, joiners=("=",), separate=False
            ),
            ValueFlag("-timeline-max-iterations", regex_value(r"\d{1,9}"), ("=",), False),
            ValueFlag("-timeline-max-cycles", regex_value(r"\d{1,9}"), ("=",), False),
        ),
    ),
    name="clang + llvm-mca",
)

MSVC_POLICY = FlagPolicy(
    name="msvc",
    style="msvc",
    exact=frozenset(
        {
            "/bigobj",
            "/fsanitize=address",
            "/J",
            "/TC",
            "/TP",
            "/utf-8",
            "/w",
            "/Wall",
            "/Z7",
            "/Zs",
            "/external:anglebrackets",
        }
    ),
    patterns=_re(
        r"/O(1|2|d|x|s|t|g|i-?|y-?|b[0-3])",
        r"/std:[a-z0-9+]{1,16}",
        r"/W[0-4]",
        r"/WX-?",
        r"/w[de1234o]\d{4}",
        r"/external:W[0-4]",
        r"/arch:[A-Za-z0-9_.]{1,16}",
        r"/EH[ascr-]{1,4}",
        r"/(GR|GS|Gy|Gw|GL|sdl|Qpar|permissive|guard:cf)-?",
        r"/G[drzv]",
        r"/Zc:[A-Za-z0-9_]{1,32}-?",
        r"/Zp\d{0,2}",
        r"/fp:(fast|precise|strict|except-?|contract)",
        r"/M[DT]d?",
        r"/Q(vec|par)-report:[12]",
        r"/Qspectre(-load|-load-cf)?",
        r"/favor:(blend|AMD64|INTEL64|ATOM)",
        r"/volatile:(iso|ms)",
        r"/openmp(:llvm|:experimental)?",
        r"/RTC[1csu]{1,3}",
        r"/diagnostics:(caret|column|classic)",
        r"/(source|execution)-charset:[A-Za-z0-9_.-]{1,32}",
    ),
    value_flags=(
        ValueFlag("/D", is_macro_definition),
        ValueFlag("/U", is_macro_name),
        ValueFlag("/I", is_project_relative_path),
    ),
)

JAVAC_POLICY = FlagPolicy(
    name="javac",
    style="gnu",
    exact=frozenset(
        {
            "-deprecation",
            "-enable-preview",
            "-nowarn",
            "-parameters",
            "-proc:none",
            "-Werror",
        }
    ),
    patterns=_re(
        r"-g(:none|:(lines|vars|source)(,(lines|vars|source)){0,2})?",
        r"-Xlint(:[a-z,-]{1,256})?",
        r"-Xdiags:(compact|verbose)",
    ),
    value_flags=(
        ValueFlag("-release", regex_value(r"\d{1,2}"), joiners=("=",)),
        ValueFlag("-source", regex_value(r"\d{1,2}|1\.\d"), joiners=("=",)),
        ValueFlag("-target", regex_value(r"\d{1,2}|1\.\d"), joiners=("=",)),
        ValueFlag("-encoding", regex_value(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,31}"), joiners=("=",)),
        ValueFlag("-Xmaxerrs", regex_value(r"\d{1,6}"), joiners=()),
        ValueFlag("-Xmaxwarns", regex_value(r"\d{1,6}"), joiners=()),
    ),
)

_RUST_CODEGEN_KEYS: tuple[str, ...] = (
    "code-model",
    "codegen-units",
    "debug-assertions",
    "debuginfo",
    "dwarf-version",
    "embed-bitcode",
    "force-frame-pointers",
    "force-unwind-tables",
    "inline-threshold",
    "lto",
    "no-redzone",
    "no-vectorize-loops",
    "no-vectorize-slp",
    "opt-level",
    "overflow-checks",
    "panic",
    "relocation-model",
    "relro-level",
    "remark",
    "soft-float",
    "strip",
    "symbol-mangling-version",
    "target-cpu",
    "target-feature",
)
_RUST_CODEGEN_RE = r"(" + _alt(_RUST_CODEGEN_KEYS) + r")(=[A-Za-z0-9_.,+-]{0,256})?"
_RUST_LINT_RE = r"[a-z0-9_][a-z0-9_:-]{0,127}"


def _is_rust_target(value: str) -> bool:
    # Paths/JSON specs would load a target definition file; only plain triples allowed.
    return re.fullmatch(
        r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", value
    ) is not None and not value.lower().endswith(".json")


RUSTC_POLICY = FlagPolicy(
    name="rustc",
    style="gnu",
    exact=frozenset({"-O", "-g"}),
    value_flags=(
        ValueFlag("-C", regex_value(_RUST_CODEGEN_RE)),
        ValueFlag("-codegen", regex_value(_RUST_CODEGEN_RE), joiners=("=",)),
        ValueFlag("-edition", regex_value(r"20(15|18|21|24)"), joiners=("=",)),
        ValueFlag("-target", _is_rust_target, joiners=("=",)),
        ValueFlag("-cfg", regex_value(r'[A-Za-z_][A-Za-z0-9_]*(="[A-Za-z0-9_.+-]*")?'), ("=",)),
        ValueFlag("-cap-lints", regex_value(r"allow|warn|deny|forbid"), joiners=("=",)),
        ValueFlag("-A", regex_value(_RUST_LINT_RE)),
        ValueFlag("-W", regex_value(_RUST_LINT_RE)),
        ValueFlag("-D", regex_value(_RUST_LINT_RE)),
        ValueFlag("-F", regex_value(_RUST_LINT_RE)),
        ValueFlag("-allow", regex_value(_RUST_LINT_RE), joiners=("=",)),
        ValueFlag("-warn", regex_value(_RUST_LINT_RE), joiners=("=",)),
        ValueFlag("-deny", regex_value(_RUST_LINT_RE), joiners=("=",)),
        ValueFlag("-forbid", regex_value(_RUST_LINT_RE), joiners=("=",)),
    ),
)

GO_POLICY = FlagPolicy(
    name="go tool compile",
    style="gnu",
    patterns=_re(
        r"-(N|l|B|m|C|e|w|race|smallframes|dwarf|std|shared|dynlink)(=(true|false|[0-9]))?",
        r"-lang=go\d{1,2}\.\d{1,3}",
        r"-spectre=(all|index|ret)(,(all|index|ret)){0,2}",
    ),
)

ZIG_POLICY = FlagPolicy(
    name="zig",
    style="gnu",
    exact=frozenset({"-lc"}),
    patterns=_re(
        r"-f(no-)?(strip|single-threaded|PIC|PIE|omit-frame-pointer|sanitize-c|valgrind"
        r"|stack-check|stack-protector|lto|unwind-tables|error-tracing|formatted-panics"
        r"|builtin|red-zone)",
    ),
    value_flags=(
        ValueFlag("-O", regex_value(r"Debug|ReleaseSafe|ReleaseFast|ReleaseSmall")),
        ValueFlag("-target", regex_value(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"), joiners=()),
        ValueFlag("-mcpu", is_safe_value, joiners=("=",)),
        ValueFlag("-D", is_macro_definition),
    ),
)

_CUDA_ARCH_RE = r"(sm|compute|lto)_[0-9]{2,3}[a-z]?"
_CUDA_GENCODE_RE = r"arch=compute_[0-9]{2,3}[a-z]?,code=(sm|compute)_[0-9]{2,3}[a-z]?"

CUDA_POLICY = FlagPolicy(
    name="cuda",
    style="gnu",
    exact=frozenset(
        {
            "-g",
            "-G",
            "-lineinfo",
            "-use_fast_math",
            "-rdc=true",
            "-rdc=false",
            "-expt-relaxed-constexpr",
            "-expt-extended-lambda",
            "-extended-lambda",
            "-default-stream=per-thread",
            "-default-stream=legacy",
        }
    ),
    patterns=_re(
        r"-O[0-3s]?",
        r"-std=(c|c\+\+|gnu\+\+)[0-9a-z]{2,4}",
        r"-(ftz|prec-div|prec-sqrt|fmad)=(true|false)",
        r"-cuda-gpu-arch=sm_[0-9]{2,3}[a-z]?",
    ),
    value_flags=(
        ValueFlag("-arch", regex_value(_CUDA_ARCH_RE), joiners=("=",)),
        ValueFlag("-gpu-architecture", regex_value(_CUDA_ARCH_RE), joiners=("=",)),
        ValueFlag("-gencode", regex_value(_CUDA_GENCODE_RE), joiners=("=",)),
        ValueFlag("-maxrregcount", regex_value(r"[0-9]{1,3}"), joiners=("=",)),
        ValueFlag("-D", is_macro_definition),
        ValueFlag("-U", is_macro_name),
        ValueFlag("-I", is_project_relative_path),
    ),
)

#: Safe MLIR pass pipeline expression (dialect/pass names, parens, commas, key=val options).
_MLIR_PIPELINE_RE = r"[A-Za-z0-9_.][A-Za-z0-9_.,()=:+/-]{0,511}"

#: ``mlir-opt`` allowlist: read-only canonicalization/lowering/transformation passes only.
#: Rejects ``-o``/``--output``, ``--load-pass-plugin``, ``--load-dialect-plugin``,
#: ``--mlir-print-ir-tree-dir``, ``@rsp``, and arbitrary filesystem flags.
MLIR_POLICY = FlagPolicy(
    name="mlir-opt",
    style="gnu",
    exact=frozenset(
        {
            "-canonicalize",
            "-cse",
            "-sccp",
            "-inliner",
            "-symbol-dce",
            "-loop-invariant-code-motion",
            "-licm",
            "-one-shot-bufferize",
            "-allow-unregistered-dialect",
            "-verify-each",
            "-split-input-file",
            "-mlir-print-op-generic",
            "-mlir-print-local-scope",
            "-reconcile-unrealized-casts",
            "-lower-affine",
            "-test-lower-to-llvm",
        }
    ),
    patterns=_re(
        r"-(convert|lower|linalg|affine|scf|gpu|tosa|arith|memref|vector|tensor|bufferization|func|llvm|nvvm|nvgpu|rocdl|spirv|math|cf|sparse-tensor)-[a-z0-9-]+(=[A-Za-z0-9_.,+-]+)?",
    ),
    value_flags=(ValueFlag("-pass-pipeline", regex_value(_MLIR_PIPELINE_RE), joiners=("=",)),),
)

#: For in-process adapters that ignore flags (or only read an optimization level).
OPT_LEVEL_ONLY_POLICY = FlagPolicy(
    name="optimization level",
    style="gnu",
    patterns=_re(r"-O([0-3sgz]|O|fast)?", r"-optimize=[0-2]"),
)

NODE_V8_POLICY = FlagPolicy(
    name="node-v8",
    style="gnu",
    exact=frozenset({"-no-lazy", "-print-bytecode"}),
    value_flags=(
        ValueFlag(
            "-print-bytecode-filter",
            regex_value(r"[A-Za-z0-9_.*$<>][A-Za-z0-9_.*$<>-]{0,127}"),
            joiners=("=",),
            separate=False,
        ),
    ),
)

LUAJIT_POLICY = FlagPolicy(
    name="luajit",
    style="gnu",
    patterns=_re(r"-O[0-3]?", r"-j(?:on|off)"),
)

_AMDGPU_ARCH_RE = r"gfx[0-9]{2,4}[a-z0-9]?(?::[a-z0-9+-]+)*"

AMDGPU_POLICY = FlagPolicy(
    name="amdgpu",
    style="gnu",
    exact=frozenset(
        {
            "-g",
            "-ffast-math",
            "-fno-fast-math",
            "-mwavefrontsize64",
            "-mno-wavefrontsize64",
        }
    ),
    patterns=_re(
        r"-O[0-3s]?",
        r"-std=(c|c\+\+|gnu\+\+)[0-9a-z]{2,4}",
        rf"-offload-arch={_AMDGPU_ARCH_RE}",
        rf"-mcpu={_AMDGPU_ARCH_RE}",
    ),
    value_flags=(
        ValueFlag("-offload-arch", regex_value(_AMDGPU_ARCH_RE), joiners=("=",)),
        ValueFlag("-mcpu", regex_value(_AMDGPU_ARCH_RE), joiners=("=",)),
        ValueFlag("-D", is_macro_definition),
        ValueFlag("-U", is_macro_name),
        ValueFlag("-I", is_project_relative_path),
    ),
)

SPIRV_POLICY = FlagPolicy(
    name="spirv",
    style="gnu",
    exact=frozenset({"-V", "-g", "-Zi", "-Od", "-O", "-spirv"}),
    patterns=_re(
        r"-O[0-3]?",
        r"-target-env=(vulkan1\.[0-3]|opengl|spv1\.[0-6])",
        r"-S(comp|vert|frag|geom|tesc|tese)",
    ),
    value_flags=(
        ValueFlag("-S", regex_value(r"comp|vert|frag|geom|tesc|tese"), joiners=()),
        ValueFlag("-T", regex_value(r"[a-z]{2}_[0-9]_[0-9]"), joiners=()),
        ValueFlag("-E", regex_value(r"[A-Za-z_][A-Za-z0-9_]{0,63}"), joiners=()),
        ValueFlag(
            "-target-env",
            regex_value(r"vulkan1\.[0-3]|opengl|spv1\.[0-6]"),
            joiners=("=",),
        ),
        ValueFlag("-D", is_macro_definition),
        ValueFlag("-U", is_macro_name),
        ValueFlag("-I", is_project_relative_path),
    ),
)

SWIFT_POLICY = FlagPolicy(
    name="swift",
    style="gnu",
    exact=frozenset(
        {
            "-g",
            "-O",
            "-Onone",
            "-Osize",
            "-Ounchecked",
            "-whole-module-optimization",
            "-enable-library-evolution",
            "-parse-as-library",
        }
    ),
    patterns=_re(r"-O(?:none|size|unchecked)?"),
    value_flags=(
        ValueFlag("-swift-version", regex_value(r"[456](?:\.[0-9]+)?"), joiners=()),
        ValueFlag("-target", regex_value(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"), joiners=()),
        ValueFlag("-D", is_macro_name),
    ),
)

OCAML_POLICY = FlagPolicy(
    name="ocaml",
    style="gnu",
    exact=frozenset(
        {
            "-g",
            "-O2",
            "-O3",
            "-Oclassic",
            "-unbox-closures",
            "-nodynlink",
            "-compact",
            "-noassert",
        }
    ),
    value_flags=(
        ValueFlag("-inline", regex_value(r"[0-9]{1,5}"), joiners=()),
        ValueFlag("-inline-max-depth", regex_value(r"[0-9]{1,3}"), joiners=()),
    ),
)

HASKELL_POLICY = FlagPolicy(
    name="haskell",
    style="gnu",
    exact=frozenset(
        {
            "-O",
            "-O0",
            "-O1",
            "-O2",
            "-g",
            "-g1",
            "-g2",
            "-dsuppress-all",
            "-dsuppress-uniques",
            "-dsuppress-idinfo",
            "-dsuppress-coercions",
            "-dsuppress-type-applications",
            "-dsuppress-module-prefixes",
            "-fllvm",
            "-fasm",
            "-fno-full-laziness",
            "-funbox-strict-fields",
            "-Wall",
            "-XBangPatterns",
            "-XDataKinds",
            "-XDeriveGeneric",
            "-XDerivingStrategies",
            "-XExistentialQuantification",
            "-XFlexibleContexts",
            "-XFlexibleInstances",
            "-XFunctionalDependencies",
            "-XGADTs",
            "-XGeneralizedNewtypeDeriving",
            "-XKindSignatures",
            "-XLambdaCase",
            "-XMagicHash",
            "-XMultiParamTypeClasses",
            "-XNumericUnderscores",
            "-XOverloadedStrings",
            "-XPatternGuards",
            "-XRankNTypes",
            "-XRecordWildCards",
            "-XScopedTypeVariables",
            "-XStandaloneDeriving",
            "-XStrict",
            "-XStrictData",
            "-XTupleSections",
            "-XTypeApplications",
            "-XTypeFamilies",
            "-XUnboxedSums",
            "-XUnboxedTuples",
            "-XViewPatterns",
        }
    ),
)

NIM_POLICY = FlagPolicy(
    name="nim",
    style="gnu",
    exact=frozenset(
        {
            "-d:release",
            "-d:danger",
            "-d:debug",
            "-opt:speed",
            "-opt:size",
            "-opt:none",
            "-lineDir:on",
            "-mm:orc",
            "-mm:arc",
            "-mm:refc",
            "-threads:on",
            "-threads:off",
            "-checks:off",
        }
    ),
)

ODIN_POLICY = FlagPolicy(
    name="odin",
    style="gnu",
    exact=frozenset(
        {
            "-o:none",
            "-o:minimal",
            "-o:size",
            "-o:speed",
            "-o:aggressive",
            "-debug",
            "-no-bounds-check",
            "-no-type-assert",
        }
    ),
    patterns=_re(
        r"-microarch:[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}",
        r"-target:[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}",
    ),
)


# ---------------------------------------------------------------------------
# Project-flag denylists
# ---------------------------------------------------------------------------
#
# Flags from TRUSTED project sources (``.vice.toml``, ``compile_commands.json`` and
# its response files) are not allowlisted: real builds use far too many flags. The
# few spellings that load code into the compiler, run helper programs or redirect
# outputs are still removed (compile DB) or rejected (javac), as defence in depth.
# Matching uses the same normalized spelling as the allowlists above.


@dataclass(frozen=True)
class DeniedFlag:
    """A dangerous flag in normalized spelling.

    ``separate`` means the bare flag consumes the next token as its value;
    ``joiners`` lists accepted joined spellings (``""`` for ``-Bdir``, ``"="`` for
    ``--specs=x``, ``":"`` for ``-proc:full``).
    """

    flag: str
    separate: bool = False
    joiners: tuple[str, ...] = ()


#: Clang ``-cc1`` options that load plugins when forwarded through ``-Xclang``.
_CC1_PLUGIN_FLAGS: frozenset[str] = frozenset({"-load", "-plugin", "-add-plugin"})

GNU_CC_PROJECT_DENIED: tuple[DeniedFlag, ...] = (
    DeniedFlag("-output", separate=True, joiners=("=",)),
    DeniedFlag("-wrapper", separate=True),
    DeniedFlag("-prefix", separate=True, joiners=("=",)),
    DeniedFlag("-mllvm", separate=True),
    DeniedFlag("-Wp,", joiners=("",)),
    DeniedFlag("-Xpreprocessor", separate=True),
    DeniedFlag("-Wa,", joiners=("",)),
    DeniedFlag("-Xassembler", separate=True),
    DeniedFlag("-B", separate=True, joiners=("",)),
    DeniedFlag("-specs", separate=True, joiners=("=",)),
    DeniedFlag("-config", separate=True, joiners=("=",)),
    DeniedFlag("-config-system-dir", joiners=("=",)),
    DeniedFlag("-config-user-dir", joiners=("=",)),
    DeniedFlag("-fplugin", joiners=("=",)),
    DeniedFlag("-fplugin-arg-", joiners=("",)),
    DeniedFlag("-fpass-plugin", joiners=("=",)),
    DeniedFlag("-ftime-trace", joiners=("=",)),
    DeniedFlag("-dumpdir", separate=True),
    DeniedFlag("-dumpbase", separate=True),
    # Optimization-record outputs: vice writes records only to its private temp dir.
    DeniedFlag("-foptimization-record-file", joiners=("=",)),
    DeniedFlag("-fsave-optimization-record", joiners=("=",)),
    DeniedFlag("-fopt-info", joiners=("=", "-")),
)

JAVAC_PROJECT_DENIED: tuple[DeniedFlag, ...] = (
    DeniedFlag("-proc", joiners=(":",)),
    DeniedFlag("-processor", separate=True, joiners=("",)),
    DeniedFlag("-Xplugin", joiners=("",)),
    DeniedFlag("-J", joiners=("",)),
    DeniedFlag("@", joiners=("",)),
)


def _match_denied_token(norm: str, denied: Sequence[DeniedFlag]) -> DeniedFlag | None:
    for entry in denied:
        if norm == entry.flag:
            return entry
        for joiner in entry.joiners:
            head = entry.flag + joiner
            if len(norm) > len(head) and norm.startswith(head):
                return entry
    return None


def match_denied_flag(
    args: Sequence[str],
    idx: int,
    denied: Sequence[DeniedFlag],
    *,
    style: FlagStyle = "gnu",
) -> int:
    """Return how many tokens starting at ``args[idx]`` form a denied flag (0 = allowed).

    ``-Xclang <opt>`` pairs are denied when ``<opt>`` is itself denied or loads a
    Clang plugin (the plugin path in a following ``-Xclang <path>`` pair is consumed too).
    """
    tok = args[idx]
    norm = normalize_flag(tok, style)
    nxt = args[idx + 1] if idx + 1 < len(args) else None
    if style == "gnu" and norm == "-Xclang" and nxt is not None:
        inner = normalize_flag(nxt, style)
        if inner in _CC1_PLUGIN_FLAGS:
            if idx + 3 < len(args) and normalize_flag(args[idx + 2], style) == "-Xclang":
                return 4
            return 2
        if inner.startswith("-plugin-arg-") or _match_denied_token(inner, denied) is not None:
            return 2
        return 0
    entry = _match_denied_token(norm, denied)
    if entry is None:
        return 0
    if norm == entry.flag and entry.separate and nxt is not None:
        return 2
    return 1


def find_denied_flag(
    args: Sequence[str], denied: Sequence[DeniedFlag], *, style: FlagStyle = "gnu"
) -> str | None:
    """Return the first token of ``args`` that starts a denied flag, else ``None``."""
    for idx, tok in enumerate(args):
        if match_denied_flag(args, idx, denied, style=style):
            return tok
    return None
