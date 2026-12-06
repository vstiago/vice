# Changelog

All notable changes to `vice` are documented in this file.

## [0.2.0] — M4 + M5 + M6 Release

### Added

#### Multi-Language, Bytecode & Performance Adapters
- **Python Bytecode (`python-dis`)**: Zero-external-tool static CPython bytecode disassembler using stdlib `compile()` + `dis.Bytecode` only (never executes user code), recursive nested code objects, `-O0`/`-O1`/`-O2`, exact line/col mappings, and `SyntaxError` diagnostics.
- **Python AST (`python-ast` / `ast`)**: Zero-external-tool static CPython AST viewer (`ast.parse()` only) enabling `:ViceCompare python-ast vs python-dis`.
- **Java JVM Bytecode (`java` / `javac` / `javap`)**: Two-step `javac -g` → `javap -c -p -l` adapter with pure `LineNumberTable` offset-to-source-line back-patching.
- **WebAssembly (`wasm` / `wat`)**: Two-step `clang --target=wasm32 -nostdlib -c` → `llvm-objdump` / `wasm2wat` adapter with exact source-line mappings.
- **LLVM-MCA (`llvm-mca` / `mca`)**: Two-step `clang -S` → `llvm-mca` pipeline analyzer reporting IPC, cycles, uOps, latency, and resource pressure with x86-gated Intel syntax.
- **Rust (`rustc`), MSVC (`cl.exe` / MASM `.cod`), Go (`go` Plan 9 asm), Zig (`zig`), and Binary Disassembly (`objdump` / `llvm-objdump`)**.
- **Multi-language `auto` routing**: `:ViceOpen` automatically selects the matching primary compiler/adapter across C/C++, Python, Java, Rust, Go, and Zig.

#### Interactive Assembly UX & Editor Polish (Vim & Neovim)
- **Offline Opcode Hover (`K` / `:ViceExplain` / `vice explain`)**: Built-in zero-dep instruction reference across x86-64 (with AT&T suffix normalization), ARM64, Python bytecode, JVM bytecode, and WebAssembly, rendered in floating windows (Neovim) or popups (Vim).
- **Jump-to-Label Navigation (`gd` / `<CR>`)**: Jump directly from branch targets or function calls to their label definitions inside `vice://` panes with jumplist (`<C-o>`) support.
- **Section Folding (`g:vice_folding`)**: Label-based function/section folding (`za`/`zM`/`zR`) in `vice://` panes (starts unfolded).
- **Quick Live Toggles**: `:ViceToggleSyntax` (`intel` ↔ `att`), `:ViceToggleDemangle`, `:ViceToggleMetrics`, and `:ViceRemarks [pattern]` (Clang `-Rpass*` optimization remarks as inline `note` diagnostics).
- **Inline Instruction-Count Annotations**: Per-source-line `[N insns]` virtual text via `nvim_buf_set_extmark` (Neovim) and `prop_add` (Vim).
- **Label-Normalized Semantic Diff**: `+`/`-`/`~` gutter cues on `:ViceCompare` mirrors ignoring synthetic compiler label renames (`.LBB0_1` vs `.L3`).

#### Extensibility, AI & Distribution
- **Zero-dependency MCP stdio server (`vice mcp`)**: Exposes `compile_code`, `compare_compilers`, and `list_compilers` to MCP-compatible AI agents.
- **Third-party Python plugins**: Discovers external adapters registered under the `vice.compilers` entry-point group.
- **Reproducible README usage GIFs**: Zero-dep live-generated terminal demos under `docs/assets/`.
- **CI, Security & Release Automation**: Wheel/sdist build & `--no-deps` install verification, tag-triggered GitHub Release workflow (`.github/workflows/release.yml`), Ubuntu OpenJDK CI, Node 24-compatible Actions (`v7`), `.github/dependabot.yml`, and `SECURITY.md`.

---

## [0.1.0] — Initial Revitalized Release (M0–M3)

- Zero-dependency Python 3.11+ `vice-core` engine communicating over binary NDJSON JSON-RPC 2.0 (no `+python3` required).
- Full Vim (8.2+/9+) and Neovim (0.10+) support on Linux and Windows.
- GCC, Clang, LLVM IR (`llvm-ir`), and user-owned `compilers.toml` custom adapters with strict workspace trust (`:ViceTrust`) and `compile_commands.json` support.
- Multi-pane `:ViceCompare`, bidirectional cursor sync, color-coded line highlights, batched demangling (including Windows `dbghelp.dll`), and `:ViceContext` Markdown/JSON AI export.
