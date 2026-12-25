# vice — Local Compiler Explorer for Vim & Neovim

**`vice`** brings a fast, local-first, live Compiler Explorer directly into **Vim (8.2+/9+)** and **Neovim (0.10+)** on **Windows** and **Linux**.

No web APIs, no uploading private code, no embedded `+python3` build headaches, and **zero runtime third-party Python dependencies**.

---

## See It in Action

### Live Compilation & Bidirectional Source↔Assembly Sync
Type in your buffer and watch demangled assembly update asynchronously with color-coded line mappings (`:ViceOpen clang -O2`):

![Live C++ compilation and bidirectional highlight sync in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-live-sync.gif)

### Side-by-Side Optimization Comparison with Semantic Diff Cues
Compare flags or compilers side-by-side (`:ViceCompare clang -O0 vs clang -O2`) with label-normalized `+`/`-`/`~` gutter diff cues:

![Side-by-side clang -O0 vs -O2 comparison with semantic diff cues](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-compare.gif)

### Zero-Install Python Bytecode (`auto` Routing)
Open any `.py` file and run `:ViceOpen` with zero external compiler installs — or compare `-O0` vs `-O1` to watch `assert` bytecode disappear:

![Python bytecode disassembly and -O0 vs -O1 comparison](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-bytecode.gif)

### CFG Jump Arrows & Live `llvm-mca` Latency Heatmap
Toggle Unicode branch-target arrows (`:ViceToggleJumps`) and inline per-instruction latency/RThroughput badges (`:ViceMcaHeatmap`) directly in your assembly pane:

![CFG jump arrows and llvm-mca latency heatmap in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-cfg-heatmap.gif)

### CUDA PTX Inspection & `ptxas -v` Register Metrics
Open any `.cu` kernel with `:ViceOpen cuda-ptx` (or `cuda-sass`) for live `.loc`-synced PTX/SASS, CFG branch arrows, and `ptxas -v` register/spill reporting:

![CUDA PTX compilation with line sync and ptxas register metrics in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-cuda-ptx.gif)

### Interactive Optimization Pipeline Explorer (`:VicePasses`)
Step through Clang LLVM (or `mlir-opt`) optimization passes with `]p`/`[p`, seeing `+A/-R/~M` pass deltas and per-pass semantic IR diffs:

![Interactive LLVM optimization pass explorer in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-passes.gif)

### Reusable GitHub Action & Sticky PR Codegen Report
Gate pull requests with `.vice-ci.toml` and `vstiago/vice@v0.8.0` (`vice ci-check`) posting a bot-only sticky Markdown report:

![GitHub Action PR codegen diff report in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-action-comment.gif)

### AMDGPU GCN/RDNA & SPIR-V GPU Inspection
Inspect HIP kernels across `spirv` (`OpLine`-mapped) and `amdgpu` (`gfx1100`) with offline GPU opcode lookup (`:ViceExplain`):

![AMDGPU GCN/RDNA and SPIR-V inspection in vice](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-gpu-spirv.gif)

### Thin Emacs Client (`editors/emacs/vice.el`)
Run `M-x vice-open` inside Emacs 27.1+ for zero-external-dep NDJSON JSON-RPC 2.0 compilation, 16-color sync overlays, and idle-debounced updates:

![Emacs vice.el client with bidirectional sync overlays](https://raw.githubusercontent.com/vstiago/vice/main/docs/assets/demo-emacs.gif)

> *All demos above are reproducibly generated from live `vice-core` output via [`scripts/demos/generate_gifs.py`](scripts/demos/generate_gifs.py).*

---

## Highlights

- **Works in Vim, Neovim, VS Code & Emacs (Linux, Windows & macOS)**: Async binary NDJSON JSON-RPC 2.0 stdio worker (`vice-core`, Python 3.11+ stdlib-only)—never freezes your editor, needs zero `pip install`, and pairs with thin zero-dependency clients under [`editors/vscode/`](editors/vscode/README.md) (Marketplace / Open VSX publishing) and [`editors/emacs/`](editors/emacs/README.md) (`vice.el`).
- **Real project & unsaved buffer support**: Pipes unsaved buffer contents via `stdin` with `-iquote <source_dir>` so relative `#include "..."` works while typing, plus trust-gated `compile_commands.json` flag loading.
- **Cross-platform ABI & debug info**: Parses Linux ELF DWARF v4/v5 (`.file`/`.loc`), Windows Clang COFF/CodeView (`.cv_file`/`.cv_loc`, quoted MSVC labels, SEH), ARM64 (`//` comments, arch-gated `-masm=intel`), CUDA PTX/SASS, AMDGPU GCN/RDNA, SPIR-V (`OpLine`/`OpSource`), MLIR, and **LLVM IR** (`!dbg`/`!DILocation`).
- **Batched symbol demangling**: Demangles hundreds of C++ symbols in one call (in-process Windows `dbghelp.dll` for MSVC + `llvm-cxxfilt` / `c++filt`), plus Swift (`swift-demangle`) and OCaml `caml*` symbol cleanup.
- **28 built-in compiler, GPU, IR & bytecode adapters**: **C/C++** (GCC, Clang, MSVC `cl.exe`, and `:VicePreprocess` `-E`), **CUDA** (`cuda-ptx`, `cuda-sass`), **AMDGPU** (`amdgpu` via `hipcc`/`clang -x hip`), **SPIR-V** (`spirv` via `glslangValidator`/`dxc`/`clspv` + `spirv-dis`), **MLIR** (`mlir`), **LLVM IR** (`llvm-ir`), **LLVM-MCA** (`llvm-mca`), **WebAssembly** (`wasm`), **Binary Disassembly** (`objdump` + `:ViceInspectBin`), **Swift** (`swift`), **OCaml** (`ocaml`), **Haskell** (`haskell` native asm & `haskell-core` GHC Core), **Nim** (`nim`), **Odin** (`odin`), **Node/V8 Ignition Bytecode** (`node-v8`, compile-only `new vm.Script()`), **LuaJIT Bytecode** (`luajit -bl`), **Python Bytecode & AST** (`python-dis`, `python-ast`, never executes user code), **SQLite VDBE Bytecode** (`sqlite`), **Java Bytecode** (`java`), **Rust** (`rustc`), **Zig** (`zig`), and **Go** (`go`). `:ViceOpen` automatically routes by filetype/extension.
- **Interactive assembly UX & deep codegen workflows**: Press `K` (`:ViceExplain`) on any **x86-64, ARM64, RISC-V, CUDA PTX, AMDGPU, SPIR-V, Python, JVM, or WebAssembly** instruction for an offline opcode explanation (**326 opcodes across 9 ISAs**, lazy-loaded from packaged `data/opcodes.json`); visualize branch structure with `:ViceToggleJumps` Unicode CFG jump arrows; spot bottlenecks inline with `:ViceMcaHeatmap` per-instruction latency/RThroughput badges, source-side `:ViceSourceHeat` cost heatmaps, and read-only `:ViceProfile` overlays (`perf script`, `perf annotate`, CSV); compare multiple compilers and versions in parallel with `:ViceMatrix`; inspect inlined header callsites with `:ViceShowInlined` and jump to them via `gD`; highlight register-family and LLVM SSA `%value` def-use under the cursor; pin a live or Git baseline (`:ViceSnapshot` / `:ViceSnapshot git [ref]`) to watch instruction deltas (`[snap: -4 insns]`) and `+`/`-`/`~` diff cues; step through LLVM or MLIR optimization passes interactively with `:VicePasses`; inspect compiled `.o`/`.so`/ELF/Mach-O/PE binaries with DWARF/PDB source mapping (`:ViceInspectBin`), foldable size trees (`:ViceSize`), and debugger PC highlights (`nvim-dap` / `:Termdebug`); jump to branch/call targets with `gd`/`<CR>`; fold functions with `za`/`zM`/`zR`; toggle inline instruction counts (`[3 insns]`) with `:ViceToggleMetrics`; and show Clang/GCC/rustc optimization remarks (missed/passed/analysis) as inline virtual text with a quickfix list and `]r`/`[r` navigation via `:ViceRemarks`.
- **Multi-pane comparisons with semantic diff cues**: Open synchronized mirrors (`:ViceCompare clang -O0 vs clang -O3`, or `:ViceCompare clang -O2 vs llvm-ir -O1`) with color-coded source↔output highlighting, **label-normalized semantic diff signs** (`+`/`-`/`~`, ignoring synthetic `.LBB0_1` vs `.L3` label differences), bidirectional cursor sync, and dimmed `[STALE]` retention on transient syntax errors.
- **Extensible by design**: Add any local compiler declaratively via user-owned `compilers.toml` (`gas`, `llvm-ir`, or `passthrough` parsers), or ship third-party Python adapters via the `vice.compilers` entry-point group (see [`docs/WRITING_A_PLUGIN.md`](docs/WRITING_A_PLUGIN.md), [`examples/vice-ml-plugin/`](examples/vice-ml-plugin/), and trust-gated [`examples/vice-jit-plugin/`](examples/vice-jit-plugin/)).
- **AI-friendly & CI-ready**: Export selected source + exact mapped assembly/IR + flags via `:ViceContext`, gate PRs with the reusable composite GitHub Action (`action.yml`, `.vice-ci.toml`, `vice ci-check`), run CI codegen regression checks with `vice diff baseline.cpp candidate.cpp --fail-on-regression 5 --format markdown` or `vice diff --git HEAD~1 file.cpp`, gate binary size growth with `vice size base.elf --diff head.elf --fail-on-growth 5`, inspect binaries and profiles with `vice inspect` / `vice profile`, script structured Schema v1 JSON with `vice compile --format json`, or connect MCP-compatible AI agents directly via the zero-dependency **`vice mcp` v3** server (**9 tools**: `compile_code`, `compare_compilers`, `compare_implementations`, `analyze_performance`, `explain_opcode`, `list_compilers`, `inspect_binary`, `profile_hotspots`, `binary_size`).

---

## Requirements

- **Editor**: Vim 8.2+ / 9+ or Neovim 0.10+
- **Python**: Python 3.11+ on `PATH` (no external Python packages required)
- **Compiler**: `clang`/`clang++` and/or `gcc`/`g++` (or any custom compiler configured in `compilers.toml`)

---

## Installation

### Neovim (`lazy.nvim`)
```lua
{
  "vstiago/vice",
  config = function()
    require("vice").setup({
      default_compiler = "auto",
      syntax = "intel", -- automatically gated to x86/x86-64 targets
      debounce_ms = 400,
      keymaps = {
        open = "<leader>vo",
        compare = "<leader>vd",
        close = "<leader>vc",
        toggle_highlight = "<leader>vh",
        context = "<leader>vx",
      },
    })
  end,
}
```

### Vim (`vim-plug`)
```vim
Plug 'vstiago/vice'

" Optional configuration & <Plug> mappings:
let g:vice_default_compiler = 'auto'
let g:vice_debounce_ms = 400

nmap <leader>vo <Plug>(ViceOpen)
nmap <leader>vd <Plug>(ViceCompare)
nmap <leader>vc <Plug>(ViceClose)
nmap <leader>vh <Plug>(ViceToggleHighlight)
nmap <leader>vx <Plug>(ViceContext)
xmap <leader>vx <Plug>(ViceContext)
```

### Native Vim / Neovim Packages
```bash
git clone https://github.com/vstiago/vice.git ~/.vim/pack/plugins/start/vice
```

### Verify your setup
- **Neovim**: `:checkhealth vice`
- **Vim**: `:ViceCheckHealth`

---

## Quickstart Commands

| Command | Description |
|---|---|
| `:ViceOpen [compiler] [flags...]` | Open a synchronized output pane (auto-routes C/C++, CUDA, MLIR, Python, SQL, Java, Rust, Go, Zig; e.g. `:ViceOpen clang -O2`, `:ViceOpen cuda-ptx`, `:ViceOpen llvm-mca`, `:ViceOpen python-dis -O1`). |
| `:ViceCompare [A] vs [B]` | Open two synchronized mirrors side-by-side (filetype-aware defaults: `-O0 vs -O3` for C/C++, `-O0 vs -O1` for Python, `opt-level=0 vs 3` for Rust, `/Od vs /O2` for MSVC; try `:ViceCompare clang -O2 vs llvm-ir -O1`). |
| `:ViceFlags [flags...]` | Update compiler flags on the current pane/session and recompile immediately. |
| `:ViceRemarks [missed\|passed\|analysis\|all\|off]` | Show structured optimization remarks (Clang optimization records/`-Rpass*`, GCC `-fopt-info`, rustc `-C remark`) as end-of-line virtual text (`ViceRemarkMissed/Passed/Analysis`; signs + echo on Vim 8.2), a `'vice remarks'` quickfix list, and `]r`/`[r` jumps. No argument toggles `off` ↔ `g:vice_remarks_default`; a pass filter (literal or fnmatch glob, e.g. `loop-vectorize`) filters. |
| `:ViceExplain [mnemonic]` (`K`) | Show offline opcode documentation (**326 opcodes across 9 ISAs**: x86-64, ARM64, RISC-V, CUDA PTX, AMDGPU, SPIR-V, Python, JVM, WebAssembly) in a floating window / popup. |
| `:ViceSnapshot[!] [label\|clear\|git [ref]]` | Pin the current compiled output — or any Git revision (`:ViceSnapshot git main`, `HEAD~1`) — as a refactor baseline; live recompiles show instruction deltas (`[snap: -4 insns]`) and `+`/`-`/`~` gutter diff cues. |
| `:VicePasses[!] [flags...]` | Open the interactive LLVM (`-mllvm -print-after-all`) or MLIR (`mlir-opt --mlir-print-ir-after-all`) optimization pass pipeline explorer with per-pass IR diffs; add `!` to include unchanged no-op passes. |
| `:VicePreprocess [flags...]` | Expand C/C++ macros and `#include`s (`-E`) in a live synchronized pane with system-header collapsing. |
| `:ViceToggleJumps` | Toggle Unicode CFG jump-arrow lanes in assembly scratch panes (x86-64, ARM64, PTX, RISC-V). |
| `:ViceMcaHeatmap` | Toggle inline per-instruction `llvm-mca` latency/RThroughput badges (`[3c · 1.0 RT]`) and 3-tier heat highlights. |
| `:ViceSourceHeat` | Toggle source-side cost heatmap (`[N insns · Bc · Kc]` EOL badges, gutter/line heat, and buffer totals in `b:vice_status`). |
| `:ViceMatrix [compilers/flags...]` | Compile the buffer across multiple compilers/versions in parallel with best/worst highlights and `<CR>` jump-to-mirror. |
| `:ViceShowInlined` (`gD`) | Toggle `// inlined from <file>:<line>` virtual-text annotations; press `gD` to jump directly to the inlined header line. |
| `:ViceInspectBin {file} [symbol]` | List defined symbols in a compiled binary (`.o`/`.so`/ELF/Mach-O/PE) and press `<CR>` to disassemble with DWARF/PDB source mapping. |
| `:ViceProfile [file] [symbol]` | Read-only hot-line heat & hotspot quickfix overlay from `perf script`, `perf annotate`, or CSV (never runs `perf record`). |
| `:ViceSize {binary}` | Foldable `Section -> Namespace -> Symbol` binary size tree; press `<CR>` on any symbol to disassemble via `:ViceInspectBin`. |
| `:ViceToggleHighlight` | Toggle color-coded source↔output line highlights (light & dark theme aware). |
| `:ViceToggleRegHighlight` | Toggle live register-family (`eax`↔`rax`, `w0`↔`x0`) and LLVM SSA (`%val`) def-use highlighting under the cursor. |
| `:ViceToggleSyntax` | Flip active mirror(s) between Intel and AT&T syntax and recompile immediately. |
| `:ViceToggleDemangle` | Toggle symbol demangling on active mirror(s) and recompile immediately. |
| `:ViceToggleMetrics` | Toggle inline per-source-line instruction-count virtual text (`[N insns]`). |
| `:[range]ViceContext[!] [markdown\|json]` | Copy selected source + exact mapped assembly/IR + flags to clipboard (`+`) and unnamed register (`"`); add `!` to open in a `vice://context` buffer. |
| `:ViceCompilers` | List detected built-in and user-configured compilers. |
| `:ViceTrust [path]` | Trust a project `.vice.toml` or `compile_commands.json` by canonical path + SHA-256 hash. |
| `:ViceCheckHealth` | Check Python 3.11+ engine discovery and compiler availability (Vim; Neovim also supports `:checkhealth vice`). |
| `:ViceClose` | Close the current mirror (or all mirrors for the current source buffer). |

See `:help vice` ([doc/vice.txt](doc/vice.txt)) or browse the searchable [online HTML documentation](https://vstiago.github.io/vice/docs.html).

---

## Standalone CLI (Scripts, CI & AI Agents)

`vice-core` also runs directly as a CLI (install with `pipx install vice-core` once published to PyPI, `pipx install git+https://github.com/vstiago/vice`, or run zero-install via `PYTHONPATH=src python -m vice_core`):

```bash
# Emit normalized Schema v1 JSON (lines, source_to_asm, asm_to_source, diagnostics)
vice compile path/to/file.cpp --compiler clang --args "-O2" --format json --pretty

# Inspect LLVM IR from the CLI
vice compile path/to/file.cpp --compiler llvm-ir --args "-O1" --format text

# Explain any x86-64, ARM64, PTX, RISC-V, Python, JVM, or WebAssembly opcode offline
vice explain cmovg
vice explain mma.sync --arch ptx

# Inspect LLVM or MLIR optimization passes from the CLI
vice passes path/to/file.cpp --args "-O2"
vice passes path/to/kernel.mlir --args "--canonicalize --convert-linalg-to-loops"

# CI codegen regression guard (two files OR against any Git ref)
vice diff before.cpp after.cpp --compiler clang --args "-O2" --mca --fail-on-regression 5 --format markdown
vice diff --git HEAD~1 path/to/hot_loop.cpp --compiler clang --args "-O2" --format markdown

# Inspect symbols or disassemble a single symbol with DWARF/PDB source mapping
vice inspect build/libfoo.so
vice inspect build/libfoo.so hot_loop --workspace-root .

# Read-only profile overlay & binary size growth CI gate
vice profile perf.data --binary build/libfoo.so --symbol hot_loop --workspace-root . --format markdown
vice size build/base.elf --diff build/head.elf --fail-on-growth 5 --format markdown

# Per-source-line cost attribution & parallel compiler matrix
vice cost path/to/hot_loop.cpp --compiler clang --args "-O2" --mca --format markdown
vice matrix path/to/hot_loop.cpp --compilers gcc,clang --args "-O2" --format markdown

# List detected compilers and targets
vice list-compilers

# Run as an MCP (Model Context Protocol) stdio server for AI coding agents
vice mcp
```

### MCP Server Configuration (Zero Dependencies)
Point any MCP-compatible AI client (Claude Code, Cursor, Antigravity, etc.) at `vice mcp`:
```json
{
  "mcpServers": {
    "vice": {
      "command": "python",
      "args": ["-m", "vice_core", "mcp"],
      "env": { "PYTHONPATH": "/path/to/vice/src" }
    }
  }
}
```
Exposes 9 tools: `compile_code`, `compare_compilers`, `compare_implementations`, `analyze_performance`, `explain_opcode`, `inspect_binary`, `profile_hotspots`, `binary_size`, and `list_compilers`.

MCP compiler flags pass through a per-compiler **allowlist** (unknown flags are rejected), `source_path`, `inspect_binary`, `profile_hotspots`, and `binary_size` paths must stay inside `--workspace-root` (default: the current directory; symlinks are refused for profile, size, and sibling `.pdb` files), and custom `compilers.toml` compilers accept MCP flags only when they declare `mcp_allowed_args = ["-O2", "-march=*"]`. See [SECURITY.md](SECURITY.md).

### GitHub Action (`.vice-ci.toml` PR Guard)
Gate codegen and binary-size regressions directly on pull requests with a sticky Markdown comment:
```yaml
permissions:
  contents: read
  pull-requests: write

steps:
  - uses: actions/checkout@v7
    with: { fetch-depth: 0 }
  - uses: vstiago/vice@v0.8.0
    with:
      manifest: .vice-ci.toml
      comment: "true"
      fail-on-regression: "true"
```
`.vice-ci.toml` accepts only built-in adapter IDs, enforces per-adapter `FlagPolicy` allowlists, and rejects symlinks, workspace escapes, and custom compiler keys — see [docs/USE_CASES.md](docs/USE_CASES.md).

---

## VS Code Extension & Plugin Ecosystem

- **VS Code (`editors/vscode/`)**: A thin, zero-runtime-dependency TypeScript extension communicating directly with `vice serve` over binary NDJSON JSON-RPC 2.0 (no LSP). Supports `vice://` live panes, 16-color sync decorations, side-by-side compare diff, offline opcode hover, register/SSA highlights, `[N insns]` CodeLens, Diagnostics, and `Vice: Trust Config`. See [editors/vscode/README.md](editors/vscode/README.md).
- **Third-Party & Out-of-Core ML Plugins**: Register adapters via `vice.compilers` Python entry points — see [docs/WRITING_A_PLUGIN.md](docs/WRITING_A_PLUGIN.md) and the trust-gated Triton / TorchInductor / JAX reference scaffold in [examples/vice-ml-plugin/](examples/vice-ml-plugin/).

---

## Performance & Latency Budget

`scripts/bench_serve.py` is a stdlib-only offline benchmark harness that drives `vice serve` over binary NDJSON stdio using fixtures under `tests/fixtures/` (no external compilers required). CI gates pull requests against [benchmarks/serve_baseline.json](benchmarks/serve_baseline.json) with `--metric p50 --tolerance 200 --min-floor-ms 50`.

| Benchmark | Iterations | p50 (ms) | p95 (ms) | Notes |
|---|---:|---:|---:|---|
| `cold_start` | 3 | 628.2 | 672.0 | Spawn `vice serve` → first `health` reply |
| `health` | 20 | 8.7 | 15.8 | Warm worker `health` RPC |
| `compile_python` | 20 | 3.4 | 3.6 | End-to-end `python-dis` compile RPC |
| `diff` | 20 | 1.6 | 1.8 | Semantic diff RPC on ELF GAS fixture |
| `cfg_layout` | 20 | 0.6 | 0.8 | CFG jump-arrow layout RPC |
| `mca_heatmap` | 20 | 0.2 | 0.4 | `llvm-mca` metric parser RPC |
| `source_cost` | 20 | 1.6 | 1.9 | Source-line cost aggregation RPC |
| `parse_only` | 20 | 8.8 | 9.7 | In-process GAS + opt-remarks YAML parse |

```bash
python scripts/bench_serve.py --iterations 20 --cold-iterations 3 --format markdown
python scripts/bench_serve.py --check benchmarks/serve_baseline.json --metric p50 --tolerance 200 --min-floor-ms 50
```

---

## Adding Custom Compilers (`compilers.toml`)

Define custom compilers, cross-compilers, or other languages in your **user-owned** `compilers.toml`:
- **Linux / macOS**: `~/.config/vice/compilers.toml`
- **Windows**: `%APPDATA%\vice\compilers.toml`

```toml
[compilers.arm64-clang]
name = "Clang ARM64 Cross"
executable = "clang++"
args = ["--target=aarch64-linux-gnu", "-S", "-g1", "-x", "c++", "-", "-o", "-"]
languages = ["cpp"]
input_mode = "stdin"
output_mode = "stdout"
parser = "gas"          # "gas" | "llvm-ir" | "passthrough"
target = "aarch64-linux-gnu"
```

Then run `:ViceOpen arm64-clang -O2` inside Vim or Neovim!

### Security & Workspace Trust
- Custom compiler executables/templates are **never** loaded from repository `.vice.toml` files—only from your user-owned `compilers.toml`.
- Repository `.vice.toml` flags and `compile_commands.json` are ignored until explicitly approved with `:ViceTrust` (stored by canonical path + SHA-256 hash; any change on disk automatically revokes trust).

---

## Architecture, Docs & Development

| Document | Contents |
|---|---|
| [docs/USE_CASES.md](docs/USE_CASES.md) | Step-by-step workflows & examples (`:ViceSnapshot`, `:VicePasses`, `:ViceRemarks`, `llvm-mca`, SQLite/Python/Java bytecode, `:VicePreprocess`, CI `vice diff`, `vice mcp`). |
| [docs/WRITING_A_PLUGIN.md](docs/WRITING_A_PLUGIN.md) | Authoring third-party `vice.compilers` plugins and out-of-core ML runtime bridges. |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layered architecture, zero-install discovery, binary NDJSON transport, and Schema v1 specification. |
| [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | System diagram and Architecture Decision Records (ADRs) explaining key design & security trade-offs. |
| [doc/vice.txt](doc/vice.txt) | Full Vim/Neovim `:help vice` reference (commands, `<Plug>` mappings, options). |
| [AGENTS.md](AGENTS.md) | Contributor & AI coding agent guide (repository map, invariants, extension checklists, cross-editor gotchas). |
| [SECURITY.md](SECURITY.md) | Security model and vulnerability reporting policy. |

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate | Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check src tests && ruff format --check src tests && mypy src && pytest -v
```

*(The original 2021 `+python3` prototype is preserved at git tag `v0.0-legacy`.)*

---

## License

MIT — see [LICENSE](LICENSE).
