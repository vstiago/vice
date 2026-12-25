# `vice` for VS Code

A thin, zero-runtime-dependency VS Code client for [`vice`](https://github.com/vstiago/vice) that talks directly to `vice serve` over binary NDJSON JSON-RPC 2.0 (no LSP overhead).

## Prerequisites

Install `vice-core` (Python 3.11+, zero runtime dependencies):

```bash
pip install vice-core
```

## Features

- **Live Compiler Explorer (`Vice: Open Compiler Output`)**: Opens a read-only `vice://` side pane for C, C++, Rust, Go, Zig, CUDA PTX/SASS, MLIR, Python bytecode/AST, Java, WebAssembly, and SQLite VDBE.
- **16-Color Bidirectional Sync**: Highlights matching source lines and assembly instructions and tracks cursor movement.
- **Side-by-Side Compare (`Vice: Compare Two Compilers / Flags`)**: Compiles two compilers or flag sets and displays semantic diff gutter markers (`+`, `-`, `~`) via the server-cached `diff` RPC.
- **Offline Opcode Hover**: Hover any assembly or bytecode mnemonic in a `vice://` pane to inspect offline ISA documentation (`explain_opcode` RPC across x86-64, ARM64, PTX, RISC-V, Python, JVM, WASM).
- **Register & SSA Highlighting**: Highlights all occurrences of the register/SSA value under the cursor.
- **Instruction Count CodeLens (`Vice: Toggle Instruction Count CodeLens`)**: Displays `[N insns]` above mapped source lines.
- **Source Cost Heatmap (`Vice: Toggle Source Cost Heatmap`)**: Fetches per-source-line costs via `source_cost` (`vice.showSourceHeat`) and renders gutter/overview-ruler heat plus `[N insns · Bc · Kc]` after-line badges.
- **Optimization Remarks (`Vice: Toggle Remarks`)**: Collects structured Clang/GCC/rustc optimization remarks (`vice.remarks` / `vice.remarksDefault`) and renders them as italic after-line decorations (missed > passed > analysis, `(+N)` for more) with the full list on hover.
- **Diagnostics & Workspace Trust**: Maps compiler errors/warnings to VS Code Problems and exposes `Vice: Trust Project Config`.

## Development

```bash
cd editors/vscode
npm install
npm run typecheck
npm test
```
