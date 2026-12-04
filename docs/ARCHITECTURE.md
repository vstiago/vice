# `vice` Architecture

> **Goal:** A fast, local-first, live Compiler Explorer that works identically in **Vim (8.2+/9+)** and **Neovim (0.10+)** on **Windows** and **Linux**, requires **zero manual Python package installation** (`+python3` not needed), supports **extensible multi-language compilers**, uses a **compiler-agnostic View**, and produces structured outputs for **AI workflows**.

---

## 1. High-Level Layers

`vice` separates into three decoupled layers:

1. **`vice-core` (`src/vice_core/`, Python 3.11+ stdlib-only)**
   - Standalone engine runnable as a one-shot CLI (`vice compile`, `vice list-compilers`) or a persistent async stdio worker (`vice serve`).
   - **Zero third-party runtime dependencies** (uses stdlib `tomllib`, `json`, `subprocess`, `threading`, `dataclasses`) so Vim and Neovim plugins can launch it directly via `PYTHONPATH=<plugin_root>/src <python> -m vice_core serve`.
2. **Thin Abstract Editor View (`plugin/`, `autoload/vice/`, `lua/vice/`)**
   - Shared portable Vimscript core (`autoload/vice/*.vim`) handles multi-pane sessions, debounced updates, bidirectional cursor sync, and `:Vice*` commands.
   - Tiny Vim/Neovim compatibility shim abstracts jobs (`job_start` vs `jobstart`), full-line highlights (`sign_place` by `bufnr` vs `nvim_buf_set_extmark`), and diagnostics (quickfix/popup vs `vim.diagnostic`).
   - Thin `lua/vice/` wrapper provides idiomatic `require('vice').setup({...})` and `:checkhealth vice` for Neovim.
3. **Structured AI & External Consumers**
   - `vice compile --format json` exposes the versioned `CompilationResult` v1 schema for scripts, CI, and AI coding agents.
   - `:ViceContext` exports selected source lines with exact mapped assembly/IR, compiler flags, and diagnostics.
   - Optional `vice[mcp]` server (post-`v0.1.0`, M4).

---

## 2. Core Contracts & Invariants

### 2.1 Zero-Install Engine Discovery
Editor startup resolves the engine in this order:
1. User override (`g:vice_python_cmd`)
2. Global `vice` executable on `PATH`
3. Python 3.11+ interpreter (`py -3` on Windows → `python` → `python3`), **explicitly detecting and skipping the Windows Microsoft Store `python3.exe` alias stub**
4. Launches bundled `src/vice_core` via `PYTHONPATH=<plugin_root>/src`

`:ViceCheckHealth` (Vim) and `:checkhealth vice` (Neovim) report resolved Python, compilers, and demanglers.

### 2.2 Async Transport: Binary NDJSON JSON-RPC 2.0
- Framing is **newline-delimited JSON-RPC 2.0 (`\n`-terminated UTF-8)** over binary `sys.stdin.buffer` / `sys.stdout.buffer` (immune to Windows CRLF/cp1252 translation and `Content-Length` byte-counting bugs).
- `vice serve` runs a dedicated stdin reader thread and per-pane `subprocess.Popen` workers so newer keystrokes immediately cancel superseded compiles (avoiding Windows `asyncio` `ProactorEventLoop` stdin pipe limitations).
- Windows subprocesses set `CREATE_NO_WINDOW`. Hard compile timeouts and output byte/line caps prevent runaway builds from freezing the editor.

### 2.3 Normalized View Model (`CompilationResult`, Schema v1)
Every compiler adapter outputs one editor-agnostic JSON schema:
```json
{
  "schema_version": 1,
  "request_id": 42,
  "buffer_tick": 17,
  "ok": true,
  "error_kind": null,
  "exit_code": 0,
  "truncated": false,
  "compiler": {
    "id": "clang",
    "executable": "clang++",
    "version": "23.1.7",
    "target": "x86_64-pc-windows-msvc",
    "args": ["-O2", "-S", "-g1", "-masm=intel"]
  },
  "files": ["<stdin>", "C:/proj/include/math.h"],
  "lines": [
    {
      "asm_line": 1,
      "text": "add(int, int):",
      "kind": "label",
      "source_file_id": null,
      "source_line": null
    },
    {
      "asm_line": 2,
      "text": "\tlea eax, [rcx + rdx]",
      "kind": "instruction",
      "source_file_id": 0,
      "source_line": 2
    }
  ],
  "mappings": {
    "source_to_asm": { "2": [2, 3] },
    "asm_to_source": { "2": { "file_id": 0, "line": 2 } }
  },
  "diagnostics": [
    {
      "file": "<stdin>",
      "line": 5,
      "col": 12,
      "severity": "warning",
      "message": "unused variable 'x'"
    }
  ],
  "raw_stderr": "",
  "stats": { "compile_ms": 38, "instruction_count": 2 }
}
```

Key schema invariants:
- `request_id` + `buffer_tick` (`b:changedtick`) allow the View to drop stale async responses.
- `files[]` deduplicates source paths (`0` is the primary buffer).
- `source_file_id` and `source_line` are `null` when unmapped (never magic `0`).
- `kind` is one of `"label" | "instruction" | "directive" | "data" | "comment"`.
- `error_kind` is `null` when `ok: true`, or `"compile_error" | "compiler_not_found" | "timeout" | "internal_error"`.

### 2.4 Compilation, Cross-Platform Parsing & Batched Demangling
- **Stdin compilation**: Prefer piping unsaved buffers via `stdin` (`-x <lang> - -o -`) with `-iquote <source_dir>` and `cwd` set to `compile_commands.json`'s `directory` (or `<source_dir>`). This preserves relative `#include "..."` resolution, avoids temp-file leaks and Windows file-locking bugs, and makes primary-file vs header isolation straightforward. When a compiler requires a file path, write inside a `TemporaryDirectory` and close the handle before spawning.
- **DWARF v4/v5 AND Windows COFF/CodeView**:
  - GAS parser supports DWARF4 (`.file 1 "path"` + 3-field `.loc`), DWARF5 (`.file 0 "dir" "file"`), and Windows Clang CodeView (`.cv_file` + 4-field `.cv_loc`, quoted MSVC labels like `"?add@@YAHHH@Z":`, SEH directives `.seh_*`, `.pdata`/`.xdata`).
  - Gate `-masm=intel` to x86/x86-64 targets only (never pass on ARM64).
  - Select driver (`gcc`/`g++`, `clang`/`clang++`) from filetype + extension (supporting unnamed buffers and `.h`/`.hpp` headers).
- **Batched Demangling**: Collect all unique mangled symbols per compile and demangle in one batched subprocess call with an in-memory cache (`llvm-cxxfilt` → `c++filt` → `undname` → identity), keyed by ABI (`itanium | msvc | rust | auto`).
- **Adapter separation**: `CompilerAdapter` separates `build_command(req) -> CommandSpec` from pure `parse_assembly(raw_text, req)` and `parse_diagnostics(stderr, req)` so adapters are deterministically unit-testable on golden fixtures.

### 2.5 Security & Workspace Trust Model
- **Hard trust boundary**: Custom compiler definitions (executables and command templates) are **only** loaded from user-owned config (`~/.config/vice/compilers.toml` on Linux, `%APPDATA%\vice\compilers.toml` on Windows)—**never** from project `.vice.toml`.
- **Workspace trust allow-list**: Project `.vice.toml` flags and `compile_commands.json` require explicit user trust (prompt-and-remember `:ViceTrust`, stored in user state dir keyed by canonical repo path + config hash).
- **Execution safety**: Always execute `argv` lists (`shell=False`), never use POSIX `shlex.split(..., posix=True)` on Windows paths, and strip build-only flags (`-c`, `-o`, `-MF/-MD/-MMD/-MT/-MQ/-MP`, `-flto`, `-Werror`, `-g0`, `-save-temps`) from `compile_commands.json` (cached by `(path, mtime)`).

### 2.6 Editor View UX
- Assembly panes use scratch `buftype=nofile` buffers (`vice://...`), never backing temp files.
- Full-line highlights use `nvim_buf_set_extmark` in Neovim and `sign_place()` keyed by `bufnr` in Vim, with `highlight default` light/dark palettes refreshed on `ColorScheme`.
- Non-invasive `<Plug>(Vice...)` mappings only (no hardcoded leader mappings).
- Live editing (~400ms debounce): on transient syntax errors, keep the last valid assembly dimmed with a stale indicator while surfacing diagnostics.
