# `vice` Architecture

> **Goal:** A fast, local-first, live Compiler Explorer that works identically in **Vim (8.2+/9+)** and **Neovim (0.10+)** on **Windows** and **Linux**, requires **zero manual Python package installation** (`+python3` not needed), supports **extensible multi-language compilers**, uses a **compiler-agnostic View**, and produces structured outputs for **AI workflows**.
>
> **See also:** [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) (ADRs & system diagram) · [USE_CASES.md](USE_CASES.md) (practical workflows & examples) · [AGENTS.md](../AGENTS.md) (contributor & AI-agent guide)

---

## 1. High-Level Layers

`vice` separates into three decoupled layers:

1. **`vice-core` (`src/vice_core/`, Python 3.11+ stdlib-only)**
   - Standalone engine runnable as a one-shot CLI (`vice compile`, `vice diff`, `vice ci-check`, `vice cost`, `vice matrix`, `vice passes`, `vice inspect`, `vice profile`, `vice size`, `vice list-compilers`, `vice trust`, `vice explain`), persistent async stdio worker (`vice serve`), or MCP v3 stdio server (`vice mcp`).
   - **Zero third-party runtime dependencies** (uses stdlib `tomllib`, `json`, `subprocess`, `threading`, `dataclasses`, `ast`, `dis`, `difflib`, `sqlite3`, `ctypes`, `importlib.metadata`, `importlib.resources`) so Vim, Neovim, VS Code, and Emacs can launch it directly via `PYTHONPATH=<plugin_root>/src <python> -m vice_core serve`.
   - Static offline opcode tables live in packaged `src/vice_core/data/opcodes.json` (**326 opcodes across 9 ISAs**: x86-64, ARM64, RISC-V, CUDA PTX, AMDGPU, SPIR-V, Python, JVM, WebAssembly) and load lazily on first `explain_opcode()` call.
   - Includes **28 built-in adapters** (`clang`, `gcc`, `cuda-ptx`, `cuda-sass`, `amdgpu`, `spirv`, `mlir`, `llvm-ir`, `llvm-mca`, `objdump`, `preprocess`, `wasm`, `rustc`, `msvc`, `zig`, `go`, `swift`, `ocaml`, `haskell`, `haskell-core`, `nim`, `odin`, `node-v8`, `luajit`, `python-dis`, `python-ast`, `java`, `sqlite`), CFG jump-arrow layout (`cfg.py`), per-source-line cost attribution (`source_cost.py`), versioned toolchain discovery & parallel compiler matrix runner (`matrix.py`), LLVM/MLIR optimization pass pipeline capture (`parsers/opt_pipeline.py`, `opt_pipeline.py`), Git baseline & DWARF/PDB-mapped binary inspection (`git_source.py`, `parsers/debug_lines.py`, `binary_inspect.py`), read-only profile overlays (`parsers/profile.py`, `profile.py`), binary size attribution & regression diffing (`parsers/binary_size.py`, `binary_size.py`), CI manifest & regression guard (`ci_manifest.py`, `codegen_diff.py`, `action.yml`), declarative user `compilers.toml` (including `[[matrix]]` presets), and `vice.compilers` entry-point plugins.
2. **Thin Abstract Editor Views (`plugin/`, `autoload/vice/`, `lua/vice/`, `editors/vscode/`, `editors/emacs/`)**
   - Shared portable Vimscript core (`autoload/vice/*.vim`) handles multi-pane sessions, debounced updates, bidirectional cursor sync, label-normalized semantic diff cues, live & Git refactor snapshots (`:ViceSnapshot` / `:ViceSnapshot git [ref]`), Unicode CFG jump arrows (`:ViceToggleJumps`), `llvm-mca` latency heatmaps (`:ViceMcaHeatmap`), source-side cost heatmaps (`:ViceSourceHeat`), parallel compiler matrix summary panes (`:ViceMatrix` via `autoload/vice/matrix.vim`), inlined callsite annotations & `gD` navigation (`:ViceShowInlined`), DWARF/PDB source-mapped binary inspection (`:ViceInspectBin`), read-only profile overlays (`:ViceProfile` via `autoload/vice/profile.vim`), foldable binary size attribution trees (`:ViceSize` via `autoload/vice/size.vim`), debugger PC mirror highlighting (`autoload/vice/debug.vim`, optional `lua/vice/dap.lua`, classic Vim `:Termdebug` hook), register-family & LLVM SSA def-use cursor highlighting (`:ViceToggleRegHighlight`), interactive LLVM/MLIR optimization pass exploration (`:VicePasses`), live macro expansion (`:VicePreprocess`), offline opcode hover (`K`/`:ViceExplain`), jump-to-label (`gd`/`<CR>`), function folding, inline instruction-count metrics, inline optimization remarks with quickfix & `]r`/`[r` navigation (`:ViceRemarks`), and `:Vice*` commands.
   - Tiny Vim/Neovim compatibility shim abstracts jobs (`job_start` vs `jobstart`), full-line highlights (`sign_place` by `bufnr` vs `nvim_buf_set_extmark`), inline virtual text (`prop_add` vs extmark `virt_text`), hover (`popup_atcursor` vs `nvim_open_win`), and diagnostics (`setloclist` vs `vim.diagnostic`).
   - Thin `lua/vice/` wrapper provides idiomatic `require('vice').setup({...})`, optional zero-dep `lua/vice/dap.lua` PC listener, and `:checkhealth vice` for Neovim; thin zero-dependency VS Code (`editors/vscode/`) and Emacs (`editors/emacs/vice.el`) clients talk directly to `vice serve` over NDJSON JSON-RPC 2.0 (no LSP overhead).
3. **Structured AI & External Consumers**
   - `vice compile --format json` exposes the versioned `CompilationResult` v1 schema for scripts, CI, and AI coding agents; `vice diff` (two files or `--git <ref>`) and `vice ci-check` / `action.yml` provide CI codegen regression gating with Markdown/JSON reports; `vice cost` reports per-source-line instruction/byte/MCA cost; `vice matrix` benchmarks multiple compilers/versions in parallel; `vice inspect` lists and source-maps disassembled symbols in compiled binaries; `vice profile` overlays read-only `perf script`/`perf annotate`/CSV hotspots; `vice size [--diff] --fail-on-growth` gates binary size growth in CI; `scripts/bench_serve.py` tracks engine latency budgets against `benchmarks/serve_baseline.json`.
   - `:ViceContext` exports selected source lines with exact mapped assembly/IR, compiler flags, and diagnostics.
   - Built-in zero-dependency `vice mcp` **v3** stdio server (**9 tools**: `compile_code`, `compare_compilers`, `compare_implementations`, `analyze_performance`, `explain_opcode`, `list_compilers`, `inspect_binary`, `profile_hotspots`, `binary_size`) with strict per-adapter `FlagPolicy` allowlisting and workspace-root confinement.

---

## 2. Core Contracts & Invariants

### 2.1 Zero-Install Engine Discovery
Editor startup resolves the engine in this order:
1. User override (`g:vice_python_cmd`)
2. When `g:vice_prefer_bundled_core` is enabled (default `1`): Python 3.11+ interpreter (`py -3` on Windows → `python` → `python3`, skipping Windows Microsoft Store stubs) launching bundled `src/vice_core` via `PYTHONPATH=<plugin_root>/src`
3. Global `vice` executable on `PATH` (checked before bundled Python when `g:vice_prefer_bundled_core = 0`)

`:ViceCheckHealth` (Vim) and `:checkhealth vice` (Neovim) report resolved Python, compilers, demanglers, and any `compilers.toml` or plugin load warnings.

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
      "source_line": 2,
      "source_col": null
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
  "remarks": [
    {
      "kind": "missed",
      "pass_name": "loop-vectorize",
      "message": "loop not vectorized",
      "file_id": 0,
      "line": 5,
      "column": 5,
      "function": "sum"
    }
  ],
  "raw_stderr": "",
  "stats": { "compile_ms": 38, "instruction_count": 2, "raw_bytes": 1240 }
}
```

Key schema invariants:
- `request_id` + `buffer_tick` (`b:changedtick`) allow the View to drop stale async responses.
- `files[]` deduplicates source paths (`0` is the primary buffer).
- `source_file_id`, `source_line`, and `source_col` are `null` when unmapped (never magic `0`).
- `kind` is one of `"label" | "instruction" | "directive" | "data" | "comment"`.
- `severity` is one of `"error" | "warning" | "note"` (Clang optimization remarks map to `"note"`).
- `error_kind` is `null` when `ok: true`, or `"compile_error" | "compiler_not_found" | "timeout" | "internal_error" | "cancelled"` (`"cancelled"` added in Schema v1.x when a run is superseded or explicitly cancelled).
- `remarks[]` (additive Schema v1.x field, empty unless the request opts in with `"remarks": "missed" | "passed" | "analysis" | "all"`) holds normalized optimization remarks parsed by the pure `parsers/opt_remarks.py` (LLVM `-fsave-optimization-record` YAML subset, GCC `-fopt-info-all`, Clang `-Rpass*`, rustc `-C remark=all`). `kind` is `"passed" | "missed" | "analysis"`; `file_id` indexes `files[]` (`<stdin>`/`<anon>`/runner temp sources normalize to `0`); `file_id`/`line`/`column` are `null` when the compiler reported no location (never `0`).

### 2.4 Compilation, Cross-Platform Parsing & Batched Demangling
- **Stdin compilation**: Prefer piping unsaved buffers via `stdin` (`-x <lang> - -o -`) with `-iquote <source_dir>` and `cwd` set to `compile_commands.json`'s `directory` (or `<source_dir>`). This preserves relative `#include "..."` resolution, avoids temp-file leaks and Windows file-locking bugs, and makes primary-file vs header isolation straightforward. When a compiler requires a file path, write inside a `TemporaryDirectory` and close the handle before spawning.
- **DWARF v4/v5 AND Windows COFF/CodeView**:
  - GAS parser supports DWARF4 (`.file 1 "path"` + 3-field `.loc`), DWARF5 (`.file 0 "dir" "file"`), and Windows Clang CodeView (`.cv_file` + 4-field `.cv_loc`, quoted MSVC labels like `"?add@@YAHHH@Z":`, SEH directives `.seh_*`, `.pdata`/`.xdata`).
  - Gate `-masm=intel` to x86/x86-64 targets only (never pass on ARM64).
  - Select driver (`gcc`/`g++`, `clang`/`clang++`) from filetype + extension (supporting unnamed buffers and `.h`/`.hpp` headers).
- **Batched Demangling**: Collect all unique mangled symbols per compile and demangle in one batched call with a thread-safe bounded cache (in-process Windows `dbghelp.dll` `UnDecorateSymbolName` → `llvm-undname` → `undname` for MSVC; `llvm-cxxfilt` → `c++filt` → identity for Itanium/Rust), keyed by ABI (`itanium | msvc | rust | auto`).
- **Adapter separation**: `CompilerAdapter` separates `build_command(req) -> CommandSpec` (plus optional two-step/in-process `execute()` hook) from pure `parse_assembly(raw_text, req)` and `parse_diagnostics(stderr, req)` so adapters are deterministically unit-testable on golden fixtures.

### 2.5 Security & Workspace Trust Model
- **Hard trust boundary**: Custom compiler definitions (executables and command templates) are **only** loaded from user-owned config (`~/.config/vice/compilers.toml` on Linux, `%APPDATA%\vice\compilers.toml` on Windows)—**never** from project `.vice.toml`.
- **Workspace trust allow-list (TOCTOU-free)**: Project `.vice.toml` flags, `compile_commands.json`, and any referenced `@file.rsp` response files require explicit user trust (`:ViceTrust`, stored atomically in `trust.json` keyed by canonical path + SHA-256 hash; files are read once and verified in-memory before parsing, `.rsp` paths are constrained to the database directory and the project root it was found in, and symlinked config/DB/`.rsp` files are refused (`lstat` + `O_NOFOLLOW`; on Windows the `lstat` check rejects symlinks, while junctions in parent directories resolve normally)). Trusted Java projects (a trusted `.vice.toml` at or above the Maven/Gradle root) get their class directories on the classpath; `javac` always runs with `-proc:none`.
- **Execution safety**: Always execute `argv` lists (`shell=False`), never use POSIX `shlex.split(..., posix=True)` on Windows paths, strip build-only flags from `compile_commands.json`, never `exec()`/`eval()` user Python buffers (`compile()`/`ast.parse()` only with recursion/size guards), and enforce line caps & flag allowlists on `vice mcp`.
- **Optimization records**: opt-in remarks (`CompileRequest.remarks`) make adapters emit a `{remarks}` placeholder that the runner replaces with a file inside its private `TemporaryDirectory`; the record is read back capped at `max_output_bytes` and deleted with the directory. User-supplied record outputs (`-foptimization-record-file=`, `-fsave-optimization-record`, `-fopt-info-*=<file>`, `-Z remark-dir`) are rejected by the MCP `FlagPolicy` allowlists and stripped from `compile_commands.json`.

### 2.6 Editor View UX
- Assembly panes use scratch `buftype=nofile` buffers (`vice://...`), never backing temp files.
- Full-line highlights use `nvim_buf_set_extmark` in Neovim and `sign_place()` keyed by `bufnr` in Vim, with `highlight default` light/dark palettes refreshed on `ColorScheme`.
- Non-invasive `<Plug>(Vice...)` mappings only (no hardcoded leader mappings).
- Live editing (~400ms debounce): on transient syntax errors, keep the last valid assembly dimmed with a stale indicator while surfacing diagnostics.
