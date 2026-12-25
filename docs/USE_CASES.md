# `vice` Use Cases & Practical Examples

> Real-world workflows for systems programmers, performance engineers, compiler hackers, database developers, and AI-assisted coding—all 100% local in Vim, Neovim, CLI, CI, and MCP.

---

## Contents

1. [Micro-Optimization & Live Refactor Loop (`:ViceSnapshot`)](#1-micro-optimization--live-refactor-loop-vicesnapshot)
2. [Debugging Why Clang Didn't Vectorize or Inline (`:VicePasses`, `:ViceRemarks`, `llvm-mca`)](#2-debugging-why-clang-didnt-vectorize-or-inline)
3. [Side-by-Side Compiler, Flag & IR Shootouts (`:ViceCompare`)](#3-side-by-side-compiler-flag--ir-shootouts-vicecompare)
4. [Zero-Install Bytecode & Query Plan Exploration (Python, Java, SQLite)](#4-zero-install-bytecode--query-plan-exploration)
5. [Real C/C++ Projects, Headers & Macro Debugging (`:ViceTrust`, `:VicePreprocess`)](#5-real-cc-projects-headers--macro-debugging)
6. [WebAssembly, Binary Disassembly & Custom Cross-Compilers](#6-webassembly-binary-disassembly--custom-cross-compilers)
7. [Automated CI Codegen Regression Guards (`vice diff`)](#7-automated-ci-codegen-regression-guards-vice-diff)
8. [AI Coding Agent Performance-Tuning Loops (`:ViceContext` & `vice mcp` v2)](#8-ai-coding-agent-performance-tuning-loops)

---

## 1. Micro-Optimization & Live Refactor Loop (`:ViceSnapshot`)

**Goal:** Rewrite a hot C++/Rust/Python function to eliminate branches or spills and immediately verify whether the generated code actually improved—without switching windows or copying code to a browser.

### Example: Turning a Branchy Clamp into Branchless Code

Open `clamp.cpp`:

```cpp
int clamp_positive(int x, int limit) {
    if (x < 0) return 0;
    if (x > limit) return limit;
    return x;
}
```

1. **Open the live assembly pane & enable inline instruction counts:**
   ```vim
   :ViceOpen clang -O2
   :ViceToggleMetrics
   ```
   Each source line now shows inline `[N insns]` annotations, and moving the cursor onto any register (`eax`, `ecx`, `edx`) highlights every alias (`rax`, `eax`, `ax`, `al`) inside `clamp_positive` so you can trace register live ranges at a glance.

2. **Pin the current assembly as your refactor baseline:**
   ```vim
   :ViceSnapshot before
   ```
   The mirror statusline updates to `[vice: clang -O2 [snap:before =]]`.

3. **Refactor the source buffer in place** (e.g., rewrite with `std::clamp` or bitmasking, or test `-march=x86-64-v3`). Every debounced recompile automatically updates:
   - The **live delta badge** in the statusline (e.g., `[snap:before -3 insns]`).
   - **Label-normalized `+`/`-`/`~` gutter diff cues** directly against your pinned baseline.
   - Press `K` on `cmovg` or `cmovl` to read the offline instruction explanation, or `gd` on a branch target to jump directly to its basic block (`<C-o>` returns).

4. **Clear the snapshot when done:**
   ```vim
   :ViceSnapshot clear
   ```
   *(Or `:ViceSnapshot!`.)*

---

## 2. Debugging Why Clang Didn't Vectorize or Inline

**Goal:** Find out *which* LLVM optimization pass transformed (or refused to transform) a loop, why it missed vectorization, and what the CPU pipeline bottleneck is.

### Step A: Surface Optimization Remarks Inline (`:ViceRemarks`)

Open a loop file (`dot.cpp`):

```cpp
float dot(const float* a, const float* b, int n) {
    float acc = 0.0f;
    for (int i = 0; i < n; ++i) {
        acc += a[i] * b[i];
    }
    return acc;
}
```

Run:
```vim
:ViceOpen clang -O3
:ViceRemarks missed          " or passed / analysis / all / off (<Tab> completes)
```

`vice` asks Clang for a structured optimization record (`-fsave-optimization-record`) and renders each remark as end-of-line virtual text in `ViceRemarkMissed` / `ViceRemarkPassed` / `ViceRemarkAnalysis` (signs + echo-on-cursor on Vim 8.2), e.g. on line 3: *"[missed] loop-vectorize: loop not vectorized"*. The same remarks fill a `'vice remarks'` quickfix list (`:copen`), and `]r` / `[r` jump between remark lines. Add `-ffast-math` via `:ViceFlags -O3 -ffast-math` and watch it flip to *"[passed] loop-vectorize: vectorized loop (vectorization width: 4, …)"* after `:ViceRemarks all`. Narrow to a single pass with `:ViceRemarks loop-vectorize` (pass-name regex). GCC (`-fopt-info`) and rustc (`-C remark=all`) remarks work the same way; `vice compile --remarks missed --format json` exposes them to scripts.

### Step B: Step Through Every LLVM Optimization Pass (`:VicePasses`)

Run:
```vim
:VicePasses -O2
```

`vice` opens two synchronized scratch panes alongside your source:
- **`vice://passes/list`**: Ordered list of passes that actually changed the IR (use `:VicePasses! -O2` to include unchanged no-op passes), annotated with `[+A/-R/~M]` deltas.
- **`vice://passes/ir`**: Demangled LLVM IR with `+`/`~` semantic diff cues relative to the previous pass and live `%ssa` def-use cursor highlighting.

Move with `j`/`k` in the pass list or step directly from the IR pane with `]p` / `[p` to watch `SROAPass` eliminate stack `alloca`s, `InlinerPass` fold helpers, and `InstCombinePass` simplify arithmetic. Press `q` to close both panes.

From the CLI:
```bash
vice passes dot.cpp --args "-O2"
vice passes dot.cpp --args "-O3 -ffast-math" --format json --pretty
```

### Step C: Measure CPU Pipeline Throughput (`llvm-mca`)

Compare assembly side-by-side with `llvm-mca` port pressure and IPC:
```vim
:ViceCompare clang -O2 vs llvm-mca -O2 -mcpu=skylake
```
Inspect `IPC`, `Block RThroughput`, per-instruction latency/uOps, and execution port pressure without leaving your buffer.

---

## 3. Side-by-Side Compiler, Flag & IR Shootouts (`:ViceCompare`)

`:ViceCompare` opens two synchronized mirrors with color-coded source mapping and **label-normalized semantic diff cues** (`+`/`-`/`~`, ignoring synthetic `.LBB0_1` vs `.L3` label differences):

```vim
" Language-aware defaults (-O0 vs -O3 for C/C++, -O0 vs -O1 for Python, /Od vs /O2 for MSVC)
:ViceCompare

" Compare optimization levels on the same compiler
:ViceCompare clang -O1 vs clang -O3

" Compare GCC vs Clang on the exact same buffer
:ViceCompare gcc -O2 vs clang -O2

" Compare x86-64 machine code against LLVM IR simultaneously
:ViceCompare clang -O2 vs llvm-ir -O2

" Compare CPython AST against CPython bytecode (zero external compilers)
:ViceCompare python-ast vs python-dis

" Compare Python bytecode with and without assert stripping
:ViceCompare python-dis -O0 vs python-dis -O1
```

Quick live toggles apply to the focused mirror (or all open mirrors when called from the source buffer):
- `:ViceToggleSyntax` — flip Intel ↔ AT&T syntax
- `:ViceToggleDemangle` — toggle C++/Rust symbol demangling
- `:ViceToggleHighlight` — toggle color-coded source↔output line bands
- `:ViceToggleRegHighlight` — toggle register/SSA def-use cursor highlighting
- `:ViceToggleMetrics` — toggle `[N insns]` virtual text annotations

---

## 4. Zero-Install Bytecode & Query Plan Exploration

Three built-in backends require **zero external compiler installations** (Python 3.11+ stdlib only):

### Python Bytecode & AST (`python-dis`, `python-ast`)
Open any `.py` file and run `:ViceOpen` (auto-routes to `python-dis`).
- Uses static `compile()` + `dis.Bytecode` and `ast.parse()`—**never executes user code** (safe on untrusted files or scripts with side effects).
- Recursively disassembles nested functions, lambdas, comprehensions, and classes.
- Press `K` on `LOAD_FAST_LOAD_FAST`, `BINARY_OP`, or `RETURN_CONST` for CPython 3.11/3.12+ explanations, and `gd` on `(to 44)` jump targets.

### SQLite Query Plans & VDBE Bytecode (`sqlite`)
Open any `.sql` file—for example:

```sql
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    amount REAL NOT NULL
);

CREATE INDEX idx_orders_customer ON orders(customer_id);

SELECT customer_id, SUM(amount)
FROM orders
WHERE customer_id = 42
GROUP BY customer_id;
```

Run `:ViceOpen` (auto-routes `.sql` → `sqlite`):
- DDL statements (`CREATE TABLE`, `CREATE INDEX`, `CREATE VIEW`) build an ephemeral in-memory schema (`:memory:`).
- Queries are **never executed**—`vice` runs `EXPLAIN QUERY PLAN` (shown as `; plan: SEARCH orders USING INDEX idx_orders_customer ...`) and `EXPLAIN` VDBE opcodes (`OpenRead`, `SeekGE`, `Column`, `AggStep`, `ResultRow`, `Halt`), mapped directly to the SQL statement line.
- Comment out `CREATE INDEX` and watch the query plan flip from `SEARCH ... USING INDEX` to `SCAN orders` in real time!

### Java JVM Bytecode (`java`)
Open any `.java` file (when `javac` and `javap` are installed) and run `:ViceOpen`:
- Compiles with `javac -g` and disassembles with `javap -c -p -l`, back-patching `LineNumberTable` entries to exact Java lines.
- Automatically detects Maven (`target/classes`, `target/test-classes`) and Gradle (`build/classes/java/main`, `build/classes/java/test`) classpaths so multi-class project files compile without manual `-cp` flags.

---

## 5. Real C/C++ Projects, Headers & Macro Debugging

### Using Project `compile_commands.json` Safely (`:ViceTrust`)

In a CMake/Meson/Ninja project:
1. Open any `.cpp` or `.hpp` file inside the repo.
2. Run `:ViceOpen`. On first use, `vice` notices `compile_commands.json` (in `.`, `build/`, `build-debug/`, `build-release/`, `cmake-build-*`, or `out/build/*/`) and shows a note that untrusted project flags were ignored.
3. Review the file and run `:ViceTrust`. `vice` records its canonical path and SHA-256 hash in user state storage (`trust.json`) and immediately recompiles with your project's `-I`, `-D`, and `-std=` flags—piping your unsaved buffer over `stdin` with `-iquote <source_dir>` so relative `#include "..."` works while typing!
4. If `compile_commands.json` or any referenced `@response.rsp` changes on disk, trust is automatically revoked until re-approved.

### Inspecting Macro & `#include` Expansions (`:VicePreprocess`)

Debugging gnarly C/C++ preprocessor macros or conditional `#ifdef` branches? Run:

```vim
:VicePreprocess
" Or with explicit defines:
:VicePreprocess -DNDEBUG -DUSE_AVX2=1
```

`vice` runs `clang -E` (falling back to `gcc -E`), collapses verbose system headers (`// ... (N system header lines omitted)`), and maps every expanded line from your buffer back to its original source line.

---

## 6. WebAssembly, Binary Disassembly & Custom Cross-Compilers

### WebAssembly (`wasm` / `wat`)
Compile C/C++ straight to freestanding WebAssembly (`clang --target=wasm32 -nostdlib -O2`) and inspect disassembled WAT instructions (`local.get`, `i32.mul`, `i32.load`, `br_if`) with line mappings and offline `K` hover docs:
```vim
:ViceOpen wasm -O2
```

### Binary / Object File Disassembly (`objdump`)
Inspect final linked/assembled machine bytes and offsets via `llvm-objdump` / `objdump`:
```vim
:ViceOpen objdump -O2
```

### Custom Cross-Compilers (`compilers.toml`)
Define ARM64, RISC-V, AVR, or custom toolchain wrappers in your **user-owned** `compilers.toml`:
- **Linux / macOS:** `~/.config/vice/compilers.toml`
- **Windows:** `%APPDATA%\vice\compilers.toml`

```toml
[compilers.arm64-clang]
name = "Clang ARM64 Cross"
executable = "clang++"
args = ["--target=aarch64-linux-gnu", "-S", "-g1", "-x", "c++", "-", "-o", "-"]
languages = ["cpp"]
input_mode = "stdin"
output_mode = "stdout"
parser = "gas"
target = "aarch64-linux-gnu"

[compilers.riscv64-gcc]
name = "RISC-V 64 GCC"
executable = "riscv64-unknown-elf-g++"
args = ["-S", "-g1", "-O2", "-x", "c++", "-", "-o", "-"]
languages = ["cpp"]
input_mode = "stdin"
output_mode = "stdout"
parser = "gas"
target = "riscv64-unknown-elf"
```

Then run `:ViceOpen arm64-clang -O2`—`-masm=intel` is automatically suppressed for non-x86 targets, and `K` hover docs automatically resolve ARM64 mnemonics (`csel`, `cbz`, `adrp`, `sdiv`, `ret`).

### Third-Party Python Plugins (`vice.compilers`)
Package and distribute custom adapters via standard Python entry points:

```toml
[project.entry-points."vice.compilers"]
my_shader = "my_vice_plugin:create_shader_adapter"
```

`CompilerRegistry` discovers installed entry points automatically and surfaces any broken plugin errors safely inside `:ViceCheckHealth` / `:checkhealth vice`.

---

## 7. Automated CI Codegen Regression Guards (`vice diff`)

Because `vice-core` has **zero runtime dependencies**, you can drop `vice diff` straight into CI to catch unintended codegen regressions (e.g., lost auto-vectorization, extra branches, or increased `llvm-mca` RThroughput) on hot kernels.

### Local CLI Usage

```bash
# Terminal summary
vice diff baseline/kernel.cpp candidate/kernel.cpp --compiler clang --args "-O3"

# GitHub PR Markdown table + MCA throughput + fail if instructions or RThroughput grow > 5%
vice diff baseline/kernel.cpp candidate/kernel.cpp \
  --compiler clang --args "-O3" --mca --mcpu skylake \
  --fail-on-regression 5 --format markdown

# Structured JSON for custom dashboards
vice diff baseline/kernel.cpp candidate/kernel.cpp --compiler clang --args "-O2" --format json --pretty
```

### Example GitHub Actions Job

```yaml
name: Codegen Regression Guard
on: [pull_request]
jobs:
  codegen-guard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: sudo apt-get update && sudo apt-get install -y clang llvm
      - run: pip install --no-deps git+https://github.com/vstiago/vice.git
      - name: Compare hot kernel against base branch
        run: |
          git show origin/${{ github.base_ref }}:src/hot_kernel.cpp > /tmp/base_kernel.cpp
          vice diff /tmp/base_kernel.cpp src/hot_kernel.cpp \
            --compiler clang --args "-O3" --mca \
            --fail-on-regression 5 --format markdown >> "$GITHUB_STEP_SUMMARY"
```

---

## 8. AI Coding Agent Performance-Tuning Loops

### Interactive Editor Export (`:ViceContext`)
Select a function or loop in Visual mode (`V`) and run:
```vim
:'<,'>ViceContext          " Copies structured Markdown (source + exact mapped asm + flags) to clipboard
:'<,'>ViceContext! json    " Opens Schema v1 JSON context bundle in a vice://context scratch buffer
```

### Zero-Dependency MCP Server (`vice mcp` v3)
Configure any MCP-compatible AI agent (Claude Code, Cursor, Antigravity, etc.):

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

`vice mcp` exposes **9 tools** that let AI agents verify optimizations with real compiler facts instead of guessing:

| MCP Tool | What It Gives the Agent |
|---|---|
| `compile_code` | Schema v1 assembly/IR/CUDA/MLIR/bytecode output, exact source↔output mappings, and diagnostics. |
| `compare_compilers` | Side-by-side comparison of two compiler/flag specs + label-normalized semantic diff. |
| `compare_implementations` | Before/after diff of two code versions with instruction, branch, call, SIMD, and optional `llvm-mca` RThroughput deltas + Markdown summary. |
| `analyze_performance` | Combined instruction/branch/SIMD metrics + `llvm-mca` IPC/cycles/RThroughput + structured Schema v1.x optimization remarks (Clang optimization records, GCC `-fopt-info`, rustc `-C remark`; `remarks` = `missed`/`passed`/`analysis`/`all`, optional `remarks_pattern` `\|`-separated literals or `fnmatch` globs) with `remarks_summary` counts in one call. `compile_code` also accepts an opt-in `remarks` mode. |
| `explain_opcode` | Offline ISA reference across x86-64, ARM64, RISC-V, CUDA PTX, AMDGPU, SPIR-V, Python, JVM, and WebAssembly (326 instructions). |
| `list_compilers` | Discovered local compilers, target triples, and availability status. |
| `inspect_binary` | Workspace-confined symbol listing and DWARF/PDB source-mapped disassembly of `.o`/`.so`/ELF/Mach-O/PE binaries. |
| `profile_hotspots` | Read-only, workspace-confined hotspot overlay from `perf script`, `perf annotate`, or sample CSV (symlink refusal, never runs `perf record`). |
| `binary_size` | Workspace-confined section/namespace/symbol size attribution and optional `--diff` regression delta reporting (symlink refusal, capped streaming). |

An agent can autonomously loop:
1. Call `analyze_performance` on a hot function → see the `missed` remark reason (e.g. `loop-vectorize: loop not vectorized`) and `Block RThroughput`.
2. Propose a refactored version.
3. Call `compare_implementations(code_a, code_b, include_mca=True, max_regression_pct=0)` → objectively verify fewer instructions, fewer branches, and lower RThroughput before proposing the edit to you.

---

## 9. GPU, MLIR, Visual Assembly & Binary Workflows (v0.5.0+)

### CUDA PTX & SASS Kernel Tuning
Open any `.cu` file and inspect virtual PTX or hardware SASS with live `.loc` sync and `ptxas -v` register/spill reporting:
```vim
:ViceOpen cuda-ptx -O3 --gpu-architecture=sm_80
:ViceOpen cuda-sass -O3 --gpu-architecture=sm_80
```
Press `K` on PTX instructions (`mma.sync`, `fma.rn.f32`, `ld.shared`, `bar.sync`) for instant offline documentation.

### MLIR Pass Pipeline Exploration
Open a `.mlir` file and step through dialect lowerings with `:VicePasses`:
```vim
:ViceOpen mlir --canonicalize --cse
:VicePasses --canonicalize --convert-linalg-to-loops
```

### CFG Jump Arrows, `llvm-mca` Heatmaps & Inlined Callsites
Inside any assembly pane, layer visual diagnostics on demand:
```vim
:ViceToggleJumps    " Unicode branch-target arrows in the gutter
:ViceMcaHeatmap     " Inline [3c · 1.0 RT] latency/RThroughput badges + 3-tier heat colors
:ViceShowInlined    " // inlined from <header>:<line> annotations (press gD to jump to header)
```

### Diff Against Any Git Revision & Inspect Compiled Binaries
```vim
:ViceSnapshot git main        " Pin main branch's codegen without touching your working tree
:ViceInspectBin build/app.o   " List symbols; press <CR> to disassemble any function
```
Or from the CLI / CI:
```bash
vice diff --git HEAD~1 src/hot_loop.cpp --compiler clang --args "-O2" --format markdown
vice inspect build/libfoo.so hot_loop
```

### VS Code Integration (Thin Client, Zero LSP)
Install or run the thin extension under [`editors/vscode/`](../editors/vscode/README.md) to get live side-by-side disassembly, synchronized line highlights, remarks, source cost heatmaps, and flag switching over the exact same `vice serve` NDJSON worker.

---

## 10. Source Cost Heatmaps, Compiler Matrices & Latency Budgets (v0.6.0+)

### Source-Side Cost Heatmap (`:ViceSourceHeat` / `vice cost`)
Aggregate emitted instruction counts, encoded byte sizes (when available), and optional `llvm-mca` cycles back onto every source line — including inlined header callsites:
```vim
:ViceOpen clang -O2
:ViceSourceHeat     " Shows gutter/line heat + [N insns · Bc · Kc] EOL badges & b:vice_status totals
```
From the CLI / CI:
```bash
vice cost src/hot_loop.cpp --compiler clang --args "-O2" --mca --format markdown
```

### Parallel Compiler & Version Matrix (`:ViceMatrix` / `vice matrix`)
Compare multiple installed compilers, versioned toolchains (`gcc-13`, `clang-18`, Homebrew `llvm@N`, MSVC via `vswhere`), or user-owned `[[matrix]]` presets from `compilers.toml`:
```vim
:ViceMatrix gcc clang -O2
" Best/worst rows are highlighted; press <CR> on any row to open its live mirror pane.
```
From the CLI:
```bash
vice matrix src/hot_loop.cpp --compilers gcc,clang --args "-O2" --mca --format markdown
```

### Engine Latency Regression Check (`scripts/bench_serve.py`)
Verify `vice serve` stays within its offline latency budget:
```bash
python scripts/bench_serve.py --check benchmarks/serve_baseline.json --metric p50 --tolerance 200 --min-floor-ms 50
```

---

## 11. DWARF/PDB Source Mapping, Profiles, Binary Size & Debugger PC (v0.7.0+)

### Source-Mapped Linked Binary Inspection (`:ViceInspectBin` / `vice inspect`)
Disassemble linked release/LTO binaries with automatic DWARF v4/v5 (`llvm-dwarfdump`) or PDB (`llvm-pdbutil`) source line mapping (plus `objdump -d -l` fallback):
```vim
:ViceInspectBin build/app hot_loop
```
```bash
vice inspect build/app hot_loop --workspace-root . --format json
vice inspect build/app hot_loop --no-debug-lines
```

### Read-Only Profile Overlays (`:ViceProfile` / `vice profile`)
Overlay `perf script`, `perf annotate --stdio`, or sample CSV files onto source/disassembly lines without ever invoking `perf record`:
```vim
:ViceProfile perf.data hot_loop
```
```bash
vice profile perf.data --binary build/app --symbol hot_loop --workspace-root . --format markdown
```

### Binary Size Attribution & CI Growth Gate (`:ViceSize` / `vice size`)
Inspect foldable `Section -> Namespace -> Symbol` byte totals (press `<CR>` on any symbol to disassemble via `:ViceInspectBin`):
```vim
:ViceSize build/app
```
```bash
vice size build/base.elf --diff build/head.elf --fail-on-growth 5 --format markdown
```

### Debugger PC Highlight in Mirror Panes
- **Neovim (`nvim-dap`)**: Enabled automatically when `nvim-dap` is installed (`require("vice").setup({ dap_highlight = true })`; zero hard dependency). Stops highlight the mapped mirror/disassembly line (including stripped `:ViceInspectBin` panes via `instructionPointerReference`).
- **Classic Vim (`:Termdebug`)**: Hooks `User TermdebugStopPost` and `CursorMoved` to mirror `debugPC` signs automatically (`let g:vice_termdebug_highlight = 1`).

---

## 12. GitHub Action & `.vice-ci.toml` PR Guard (v0.8.0+)

Create `.vice-ci.toml` in your repository root:
```toml
base_ref = "origin/main"

[[diff]]
file = "src/hot_loop.cpp"
compiler = "clang"
args = ["-O2"]
mca = true
fail_on_regression_pct = 5

[[size]]
base = "build/base.elf"
candidate = "build/head.elf"
alloc_only = true
fail_on_growth_pct = 3
```
Run it locally with `vice ci-check --manifest .vice-ci.toml --format markdown`, or wire up `vstiago/vice@v0.8.0` with least-privilege permissions (`contents: read`, `pull-requests: write`).

**Trust model:** The CI runner owns the workflow and compiler toolchain; `.vice-ci.toml` cannot define custom compiler executables, every target's `args` passes through the strict per-adapter `FlagPolicy` allowlist, symlinks and paths outside the workspace root are rejected, and all `${{ inputs.* }}` values are passed via `env:` instead of inline shell interpolation.

