# `vice` Architecture & Design Decisions (ADRs)

> Why `vice` is built the way it is—documenting the core architectural trade-offs, security boundaries, cross-platform constraints, and lessons learned from v0.0 through v0.3.

---

## System Architecture Overview

```mermaid
flowchart LR
    subgraph Editor["Editor Frontend (Vim 8.2+/9+ & Neovim 0.10+)"]
        Plugin["plugin/vice.vim + lua/vice/"]
        Core["autoload/vice/core.vim\n(sessions, debounce, snapshots)"]
        View["autoload/vice/view.vim + passes.vim\n(scroll-safe render, reg/SSA hl, diff cues)"]
        Compat["autoload/vice/compat.vim\n(extmarks vs bufnr signs, popups, diag)"]
        RpcClient["autoload/vice/rpc.vim\n(jobstart / job_start NDJSON)"]
        Plugin --> Core --> View --> Compat
        Core --> RpcClient
        View --> RpcClient
    end

    subgraph Engine["vice-core (Python 3.11+ Stdlib Only)"]
        Transport["rpc.py (vice serve) / cli.py / mcp_server.py"]
        Registry["CompilerRegistry\n(language-first auto + plugins + compilers.toml)"]
        Trust["WorkspaceTrustStore\n(TOCTOU-free SHA-256 + .rsp containment)"]
        Runner["runner.py\n(shell=False, CREATE_NO_WINDOW, cancel/timeout)"]
        Adapters["28 Built-in Adapters\n(clang, gcc, cuda-ptx, cuda-sass, amdgpu, spirv,\nmlir, llvm-ir, llvm-mca, wasm, rustc, msvc, go,\nzig, swift, ocaml, haskell, haskell-core, nim, odin,\nnode-v8, luajit, objdump, preprocess, python-dis,\npython-ast, java, sqlite)"]
        Parsers["Pure Parsers + CFG + Semantic Diff + Opt Pipeline\n(DWARF4/5, CodeView, PTX/SASS, MLIR, LLVM IR, bytecode)"]
        Data["Lazy data/opcodes.json (326 opcodes / 9 ISAs)\n+ Batched Demangler (dbghelp / llvm-cxxfilt)"]

        Transport --> Registry
        Registry --> Trust
        Registry --> Adapters
        Adapters --> Runner
        Adapters --> Parsers
        Parsers --> Data
    end

    RpcClient <== "Binary UTF-8 NDJSON\nJSON-RPC 2.0 over stdio" ==> Transport
```

---

## ADR-001: Zero Runtime Third-Party Python Dependencies

- **Status:** Accepted (Non-Negotiable)
- **Context:** Classic Vim and Neovim plugin managers (`lazy.nvim`, `vim-plug`, native `pack/*/start/`) simply `git clone` a repository. Requiring users to create a virtualenv or `pip install` third-party libraries (like `pydantic`, `pytoml`, or `mcp`) causes immediate install friction, breaks across Python upgrades, and creates OS-specific packaging bugs.
- **Decision:** `src/vice_core/` MUST depend exclusively on the **Python 3.11+ standard library** (`tomllib`, `json`, `subprocess`, `threading`, `dataclasses`, `ast`, `dis`, `difflib`, `sqlite3`, `ctypes`, `importlib.metadata`, `importlib.resources`). `pyproject.toml` keeps `dependencies = []`; `pytest`, `ruff`, and `mypy` live strictly under `[project.optional-dependencies].dev`.
- **Consequences:**
  - `vice` launches directly from a fresh `git clone` via `PYTHONPATH=<plugin_root>/src python -m vice_core serve`—zero `pip install` needed.
  - Even `vice mcp` and `vice diff` work out-of-the-box in minimal CI containers (`pip install --no-deps`).
  - Verified on every push by the `Build & Verify Wheel/Sdist` CI job installing the built wheel into a fresh venv with `--no-deps`.

---

## ADR-002: Binary NDJSON JSON-RPC 2.0 Over Stdio (Replacing Embedded `+python3`)

- **Status:** Accepted
- **Context:** The original 2021 prototype (`v0.0-legacy`) ran synchronous `py3` blocks inside Vim's embedded `+python3` interpreter. That froze the editor during compilation, failed completely on Neovim (which has no `+python3`) and standard Windows Vim builds, and made cancellation impossible.
- **Decision:** Run `vice-core` as a persistent asynchronous background process (`vice serve`) communicating via **newline-delimited UTF-8 JSON-RPC 2.0 (`\n`-terminated NDJSON)** over binary `sys.stdin.buffer` / `sys.stdout.buffer`.
- **Why NDJSON instead of LSP `Content-Length` framing?**
  - Vim's `job_start(..., {'mode': 'nl'})` natively delivers complete lines without byte-offset framing bugs on UTF-8 multibyte characters or Windows CRLF (`\r\n`) translation.
  - Neovim's `jobstart()` chunks stdout arbitrarily, so `autoload/vice/rpc.vim` uses a tiny partial-line accumulator (`s:nvim_partial`) that reconstructs exact `\n`-delimited lines.
- **Why threaded `stdin` reader + per-pane worker threads instead of `asyncio`?**
  - On Windows, Python's `ProactorEventLoop` cannot cleanly attach async pipe readers to `sys.stdin.buffer`. A dedicated blocking `inp.readline()` loop dispatching per-pane `subprocess.Popen` worker threads works identically on Windows and Linux and lets newer keystrokes immediately cancel superseded compiles (`cancel` + `request_id` / `buffer_tick` staleness checks).
- **Hardening:** Both `rpc.py` and `mcp_server.py` enforce a 16 MiB line-length cap, and `rpc.vim` ignores late `on_exit` events from replaced workers and applies crash backoff after rapid repeated exits.

---

## ADR-003: Shared Portable Vimscript Core + Thin Compat Shim + Lua Facade

- **Status:** Accepted
- **Context:** Writing the plugin purely in Lua would abandon classic Vim (8.2+/9+); duplicating business logic in both Vimscript and Lua would guarantee feature drift and double the maintenance burden.
- **Decision:** Split the frontend into three layers:
  1. **Shared portable Vimscript core (`autoload/vice/*.vim`)**: All session management, debouncing, `:ViceCompare`, `:ViceSnapshot`, `:VicePasses`, `:ViceContext`, register/SSA scanning, and RPC orchestration live once in portable Vimscript.
  2. **Thin compatibility shim (`autoload/vice/compat.vim`)**: Abstracts only the editor-specific APIs:
     - Highlights: `nvim_buf_set_extmark` (Neovim) vs `sign_place(..., a:bufnr)` keyed by `bufnr`—never `file={name}`—on Vim.
     - Register/SSA spans: `nvim_buf_set_extmark` (`vice_reg_hl`) vs per-window chunked `matchaddpos` on Vim.
     - Inline metrics: extmark `virt_text` vs Vim `prop_add`.
     - Hover UI: `nvim_open_win` floating window vs Vim `popup_atcursor` (with `echom` fallback in headless terminals).
     - Diagnostics: `vim.diagnostic.set` vs window-local `setloclist`.
  3. **Idiomatic Neovim Lua facade (`lua/vice/init.lua`, `lua/vice/health.lua`)**: Provides `require("vice").setup({ ... })`, Visual+Normal `<Plug>` keymap wiring, and `:checkhealth vice`.
- **Verification:** Every frontend feature is verified live in **both** headless Neovim and headless classic Vim (`tests/editor/test_editor_headless.py`) in CI.

---

## ADR-004: Strict Security & Workspace Trust Boundary

- **Status:** Accepted (Non-Negotiable)
- **Context:** Opening an untrusted git repository in Vim/Neovim must never allow that repository to execute arbitrary binaries, inject `-fplugin=` compiler plugins, or overwrite host files.
- **Decision:** Enforce layered defense-in-depth:
  1. **Compiler execution boundary:** Custom compiler executables and command templates are loaded **exclusively** from user-owned `compilers.toml` (`~/.config/vice/compilers.toml` or `%APPDATA%\vice\compilers.toml`), **never** from repository `.vice.toml` (`SecurityBoundaryError`).
  2. **TOCTOU-free workspace trust (`WorkspaceTrustStore`):** Repository `.vice.toml` flags, `compile_commands.json`, and any expanded `@file.rsp` response files are ignored until approved with `:ViceTrust`. Files are read **once** into memory (`read_trusted_bytes`), hashed with SHA-256, checked against atomically written `trust.json`, and parsed from those exact bytes. `.rsp` paths are constrained to the database directory plus the project root (never the DB-controlled `directory` field) and size-capped (`1 MiB`). Symlinked `.vice.toml` / `compile_commands.json` / `.rsp` files are refused, so a repository cannot borrow trust granted to a file elsewhere.
  3. **Safe process execution:** Every subprocess uses `argv` lists with `shell=False` and `CREATE_NO_WINDOW` on Windows. Command splitting never applies POSIX `shlex.split(..., posix=True)` to Windows paths (which would corrupt `-IC:\proj\inc`).
  4. **Sandboxed in-process backends:**
     - `python-dis` and `python-ast` call `compile()` / `ast.parse()` only—never `exec()`/`eval()`—and guard against deeply nested AST `RecursionError`/`MemoryError` DoS.
     - `sqlite` executes exclusively against an ephemeral `:memory:` DB, running `EXPLAIN` / `EXPLAIN QUERY PLAN` without executing DML/queries, and blocks `ATTACH`/`DETACH`/`PRAGMA`/`VACUUM`.
  5. **MCP flag allowlisting:** `vice mcp` checks `extra_args` against a declarative per-adapter `FlagPolicy` allowlist (`flag_policy.py`, default = reject, normalized `--x`/`-x` and MSVC `/X`/`-X` spellings) for the adapter that actually runs; custom compilers need a user-owned `mcp_allowed_args` opt-in; `source_path` is confined to `--workspace-root`; it also validates `mcpu` and `remarks_pattern`, and forbids silent string-to-bool coercion (`"false"` → `True`).

---

## ADR-005: Compiler-Agnostic Schema v1, Pure Parsers & Golden Fixtures

- **Status:** Accepted
- **Context:** `vice` supports 28 built-in backends spanning x86/ARM64/RISC-V assembly, CUDA PTX/SASS, AMDGPU GCN/RDNA, SPIR-V, MLIR, LLVM IR, LLVM-MCA, WebAssembly, Node/V8 Ignition & LuaJIT bytecode, Python bytecode/AST, Java JVM bytecode, SQLite VDBE, Rust, Go, Zig, Swift, OCaml, Haskell (native & Core), Nim, Odin, MSVC, and C preprocessor output.
- **Decision:** Every adapter emits a single frozen, runtime-validated `CompilationResult` (Schema v1, `src/vice_core/schema.py`) containing `files[]`, sequential 1-based `lines[]` (`kind`, `source_file_id`, `source_line`), bidirectional `mappings` (`source_to_asm`, `asm_to_source`), structured `diagnostics[]`, and `stats`.
- **Invariants:**
  - Unmapped lines always use `None` (`null` in JSON)—never magic `0`.
  - Every adapter separates command construction/execution from pure `parse_assembly(raw_text, req)` and `parse_diagnostics(stderr, req)` functions.
  - Pure parsers are tested against offline golden fixtures under `tests/fixtures/` (scanned by `test_no_personal_paths_leaked_in_any_fixture`) so 100% of parser logic is tested on every OS even when optional compilers (like `nvcc`, `mlir-opt`, `javac`, `rustc`, `cl.exe`, or `zig`) aren't installed locally.

---

## ADR-006: Cross-Platform ABI, Debug Info & Batched Demangling

- **Status:** Accepted
- **Context:** Compiler output varies dramatically across OSes and architectures: Linux emits ELF DWARF v4/v5 (`.file`/`.loc`), Windows Clang emits COFF/CodeView (`.cv_file` + 4-field `.cv_loc`, quoted MSVC labels `"?foo@@YAHH@Z":`, `.seh_*` directives), macOS emits Mach-O (`LBB0_1`), and ARM64 rejects `-masm=intel` and uses `//` comments.
- **Decision:**
  - `parsers/gas.py` natively handles DWARF4, DWARF5, Windows CodeView, Mach-O labels, and ARM64 comments in one unified pure parser.
  - `-masm=intel` is strictly gated to x86/x86-64 targets (`is_x86_target()`).
  - Unsaved buffers are piped via `stdin` (`-x <lang> - -o -`) with `-iquote <source_dir>` and `cwd` set to `compile_commands.json`'s directory, preserving `#include "..."` resolution while avoiding temp-file leaks and Windows file-locking races.
  - **Batched Demangling (`demangle.py`):** Instead of spawning a subprocess per symbol, `vice` collects all unique mangled names per compile and resolves them in one batched call cached behind a thread-safe lock—using in-process Windows `dbghelp.dll` (`UnDecorateSymbolName`) for MSVC symbols and `llvm-cxxfilt` / `c++filt` for Itanium/Rust symbols.

---

## ADR-007: Language-First `auto` Routing, Probe Caching & Lazy Opcode Data

- **Status:** Accepted
- **Context:** Profiling v0.2.0 revealed two startup/compile latency traps: (1) `CompilerRegistry.resolve("auto")` probed every native compiler (including Windows `vswhere.exe` and `javac -dumpmachine`) before checking whether the compiler even supported the current file's language; (2) importing `opcodes.py` eagerly constructed ~1,300 lines of Python dicts on every CLI/RPC invocation even when `explain_opcode()` was never called.
- **Decision:**
  - `CompilerRegistry.resolve("auto")` filters adapters by inferred source language **first**, only calling `detect()` on matching candidates.
  - `process_utils.py` caches compiler version/target probes in a thread-safe process-wide map keyed by `(executable, mtime_ns)` and skips `-dumpmachine` on non-GCC/Clang tools like `javac`.
  - Static ISA reference tables live in packaged `src/vice_core/data/opcodes.json` (**326 instructions across 9 ISAs**: x86-64, ARM64, RISC-V, CUDA PTX, AMDGPU, SPIR-V, Python, JVM, and WebAssembly) and load lazily on the first `explain_opcode()` call via `importlib.resources`.

---

## ADR-008: Thin VS Code Client (No LSP) & Out-of-Core ML Compiler Plugin Boundary

- **Status:** Accepted (v0.5.0)
- **Context:** Supporting VS Code and Python ML compilers (Triton, TorchInductor, JAX) risked bloating `vice-core` with an LSP server layer or executing untrusted user Python code during compilation.
- **Decision:**
  - **VS Code without LSP (`editors/vscode/`):** VS Code's `TextDocumentContentProvider` + `TextEditorDecorationType` talks directly to the existing `vice serve` NDJSON JSON-RPC 2.0 worker over stdio with zero npm runtime dependencies—reusing 100% of the engine without adding an LSP protocol layer.
  - **Out-of-core ML plugins (`examples/vice-ml-plugin/`):** Compilers like Triton, TorchInductor, and JAX require executing user Python code and heavy GPU libraries. They stay strictly outside `vice-core`, distributed as opt-in `vice.compilers` entry-point plugins gated behind explicit execution opt-in (`VICE_ML_TRUST_EXEC=1`), preserving `vice-core`'s zero-dep, never-`exec()` security invariant.
