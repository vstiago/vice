# Changelog

All notable changes to `vice` are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

---

## [0.8.0] - 2026-12-25 — M16 Release

### Added
- **Reusable Composite GitHub Action & `.vice-ci.toml` (`vice ci-check`)** (#296–#299):
  - `src/vice_core/ci_manifest.py` (TOCTOU-safe `O_NOFOLLOW` + `fstat` reader, isolated `WorkspaceTrustStore`, default-deny flag validation, Markdown breakout escaping) and `vice ci-check` CLI.
  - Composite `action.yml` with fail-closed exit-code handling, bot-only sticky PR comments, leading-dash `VICE_REF` guard, and `.github/workflows/action-selftest.yml`.
- **Bytecode Backends & Trust-Gated JIT Plugin** (#300–#303):
  - `node-v8` (`parsers/v8_bytecode.py`, `adapters/node_v8.py`): compile-only `new vm.Script()` with `--no-lazy`, per-run random nonce markers, cleared `NODE_OPTIONS`, and `NODE_V8_POLICY`.
  - `luajit` (`parsers/luajit.py`, `adapters/luajit.py`): compile-and-list `luajit -bl` with `project_args` forwarding and `LUAJIT_POLICY`.
  - Out-of-core `examples/vice-jit-plugin/` for `.NET RyuJIT` (`VICE_DOTNET_TRUST_EXEC=1`) and `Julia code_native` (`VICE_JULIA_TRUST_EXEC=1`).
- **GPU Beyond CUDA: AMDGPU, SPIR-V & Expanded Opcodes** (#304–#307):
  - `amdgpu` (`parsers/amdgpu.py`, `adapters/amdgpu.py`): GCN/RDNA parser & `hipcc`/`clang -x hip` adapter with `AMDGPU_POLICY` (`gfx90a`/`gfx90c`/`gfx1100`).
  - `spirv` (`parsers/spirv.py`, `adapters/spirv.py`): `spirv-dis` parser with `OpString`/`OpSource`/`OpLine`/`OpNoLine`, `glslangValidator`/`dxc`/`clspv` frontends, and `SPIRV_POLICY`.
  - Expanded `data/opcodes.json` to **326 opcodes across 9 ISAs** (+20 AMDGPU, +20 SPIR-V) with `%id = Op...` extraction, `_e32`/`_e64`/`_dpp`/`_sdwa`/`_vop3`/`_vop3p` fallback, and updated MCP `explain_opcode` schema.
- **More Native Languages (28 Total Built-in Adapters)** (#308–#312):
  - `swift` (`swiftc -emit-assembly -g`, batched `swift-demangle`, `SWIFT_POLICY`), `ocaml` (`ocamlopt -S -g -c`, `caml*` symbol cleanup, `OCAML_POLICY`), `haskell` / auxiliary `haskell-core` (`parsers/ghc.py` with O(n) banner parser, `.lhs` preservation, safe-extension `HASKELL_POLICY` blocking TemplateHaskell/QuasiQuotes/CPP), `nim` (anchored `nimcache` lookup, `NIM_POLICY`), and `odin` (`ODIN_POLICY`).
- **Editor Ecosystem: VS Code Publishing & Emacs Client** (#313–#315):
  - `.github/workflows/release.yml`: VSIX packaging and opt-in VS Code Marketplace (`VSCODE_PUBLISH`/`VSCE_PAT`) & Open VSX (`OPENVSX_PUBLISH`/`OVSX_PAT`) publishing.
  - Zero-external-dep Emacs 27.1+ client (`editors/emacs/vice.el`), 11 offline ERT tests (`editors/emacs/vice-test.el`), `editors/emacs/README.md`, and strict byte-compile + ERT `emacs-client` CI job.
- **Docs, Website & Demo GIFs** (#316–#318): Synced docs/SECURITY/AGENTS/website to 28 adapters & 326 opcodes/9 ISAs, regenerated `website/docs.html`, and added offline generators for `demo-action-comment.gif`, `demo-gpu-spirv.gif`, and `demo-emacs.gif`.

### Fixed
- Normalized Windows path separators in `test_headless_editor_vice_size`.

---

## [0.7.0] - 2026-12-25 — M15 Release

### Added
- **DWARF / PDB Source Mapping for Linked Binaries (`:ViceInspectBin` / `vice inspect`)** (#277):
  - **Pure `parsers/debug_lines.py`**: Stdlib-only parsers for DWARF v4/v5 (`llvm-dwarfdump --debug-line`, including LLVM 14–17 2-column rows), Windows PDB (`llvm-pdbutil`, section-aware to avoid `0001:`/`0002:` collisions), and `objdump -d -l` fallback with `end_sequence` gaps and `bisect_right` lookup (#278).
  - **Source-Mapped Binary Inspection**: Additive `files`/`mappings` fields on `BinaryInspectResult`, workspace-confined sibling `.pdb` discovery (`lstat` symlink refusal), `--workspace-root` / `--no-debug-lines` CLI flags, and bidirectional `:ViceInspectBin` highlights that never clobber active `:ViceOpen` sessions (#279).
- **Read-Only Profile Overlay (`:ViceProfile` / `vice profile` / MCP `profile_hotspots`)** (#280):
  - **Pure `parsers/profile.py`**: Stdlib-only, overflow-safe parsers for `perf script`, `perf annotate --stdio`, and generic sample CSV with finite-float/digit guards (#281).
  - **Sample-to-Line Mapping & Heat Buckets**: `src/vice_core/profile.py` maps samples onto disassembly/source lines (with `DebugLineTable` fallback) and reuses `source_cost._bucket_heat` (#282).
  - **Read-Only Security Boundary**: Workspace-root confinement, symlink refusal, file-size cap, and streaming `Popen` + `ProcessTree` `perf script -i` execution — never invokes `perf record` (#283).
  - **Editor, CLI & MCP**: `profile_overlay` RPC, `:ViceProfile [file] [symbol]` (`autoload/vice/profile.vim`, `<Plug>(ViceProfile)`, Lua `M.profile()`) with in-place `'vice profile'` quickfix, `vice profile` CLI, and 8th MCP tool `profile_hotspots` (#284, #285).
- **Binary Size Attribution (`:ViceSize` / `vice size` / MCP `binary_size`)** (#286):
  - **Pure `parsers/binary_size.py`**: Stdlib-only parsers for `nm -S` (demangled names with spaces), `llvm-size -A`, and `llvm-readobj --sections`, plus `(anonymous namespace)`-safe namespace extraction and balanced template-argument grouping (#287).
  - **Analyzer, CI Gate & MCP**: Workspace-confined symlink-safe `src/vice_core/binary_size.py` (streaming `Popen` + `ProcessTree`, 16 MiB stdout / 64 KiB stderr caps), duplicate-safe `diff_binary_sizes()` rejecting non-finite thresholds, `size_report` RPC, `vice size [--diff] --fail-on-growth` CLI, and 9th MCP tool `binary_size` (#288).
  - **Foldable `:ViceSize` Pane**: `autoload/vice/size.vim` (`Section -> Namespace -> Symbol` tree with `foldmethod=expr`, hashed buffer names to prevent basename collisions, `<CR>` jump to `:ViceInspectBin`, `<Plug>(ViceSize)`, Lua `M.size()`) (#289).
- **Debugger PC Highlight in Mirror Panes** (#290):
  - **Optional Neovim `nvim-dap` Listener**: `lua/vice/dap.lua` (zero hard dependency on `nvim-dap`, `dap_highlight` in `setup()`, generation-guarded `vim.schedule`, `ViceDebugPC` highlight in isolated `vice_debug_pc` namespace) supporting both `:ViceOpen` mirrors and stripped `:ViceInspectBin` disassembly panes via `instructionPointerReference` (#291).
  - **Classic Vim `:Termdebug` Hook**: `autoload/vice/debug.vim` `vice#debug#sync_termdebug_pc()` and Vim-only `ViceTermdebugPC` augroup (`g:vice_termdebug_highlight`, zero-cost no-op when inactive) (#292).
- **Docs, Security & Demo GIFs** (#293–#295): Synced `doc/vice.txt`, `README.md`, `docs/ARCHITECTURE.md`, `docs/USE_CASES.md`, `SECURITY.md`, `AGENTS.md`, `website/index.html`, regenerated `website/docs.html`, and added offline generators for `demo-profile.gif`, `demo-size.gif`, and `demo-inspect-mapped.gif`.

### Fixed
- Isolated `test_discover_linux_macos_and_dedup` from host Visual Studio `vswhere.exe` on Windows CI.

---

## [0.6.0] - 2026-12-25 — M14 Release

### Added
- **Inline Optimization Remarks (`:ViceRemarks`)** (#257):
  - **Pure `parsers/opt_remarks.py` & Schema v1.x `remarks`**: Stdlib-only, size/recursion-guarded parsers for Clang/LLVM optimization records (YAML subset), Clang `-Rpass*` stderr, GCC `-fopt-info` and rustc `-C remark` output, plus an additive `OptRemark` / `CompilationResult.remarks` field (older payloads stay valid) (#258).
  - **Opt-in collection in `c_cpp` & `rust`**: New `CompileRequest.remarks` mode (`off`/`missed`/`passed`/`analysis`/`all`, default `off`) over RPC, `vice compile --remarks` and MCP; the runner writes optimization records into its private temp dir, remark function names are demangled, unsupported adapters (`zig`, `llvm-ir`, `preprocess`) report a `note`, and `FlagPolicy` allows only safe remark flags while denying project-supplied record-file/`-fopt-info` outputs (#259).
  - **Vim/Neovim `:ViceRemarks [missed|passed|analysis|all|off]`**: Neovim extmark / Vim 9 virtual text (Vim 8.2: signs + echo-on-cursor), `ViceRemarkMissed/Passed/Analysis` light/dark highlights, an in-place `'vice remarks'` quickfix/location list, `]r`/`[r` navigation, `<Plug>(ViceRemarks)`/`(ViceRemarkNext)`/`(ViceRemarkPrev)` and Lua `require('vice').remarks()` (#260).
  - **VS Code, MCP & `:ViceContext`**: `Vice: Toggle Remarks` after-line decorations, MCP `analyze_performance` returning structured remarks + `remarks_summary` from the shared parser (with `remarks`/`remarks_pattern` arguments; `compile_code` gains `remarks`), and a top-N missed-first remarks section in `:ViceContext` Markdown/JSON (`g:vice_context_max_remarks`) (#261).
- **Source-Side Cost Heatmap (`:ViceSourceHeat` / `vice cost`)** (#262):
  - **Pure `source_cost.py`**: Aggregates instruction count, encoded bytes (when present), and optional `llvm-mca` cycles per `(file_id, line)` with inlined-callsite attribution and deterministic cool/warm/hot percentile bucketing (#263).
  - **RPC & CLI**: Added `source_cost` JSON-RPC method reusing the server-side `CompilationResult` pane cache, and `vice cost <file> [--compiler] [--mca] --format text|json|markdown` (#264).
  - **Vim/Neovim & VS Code**: `:ViceSourceHeat` (`<Plug>(ViceSourceHeat)`, Lua `require('vice').source_heat()`), gutter/line heat + `[N insns · Bc · Kc]` EOL badges (Vim 8.2: signs fallback), buffer totals in `b:vice_status`, and VS Code `Vice: Toggle Source Cost Heatmap` decorations (#265, #266).
- **Compiler & Version Matrix (`:ViceMatrix` / `vice matrix`)** (#267):
  - **Versioned Discovery & User Presets**: Discovers `gcc-N`/`g++-N`, `clang-N`, `/usr/lib/llvm-N/bin`, Homebrew `llvm@N`, and MSVC via `vswhere` (TTL-cached); loads `[[matrix]]` presets strictly from user-owned `compilers.toml` (rejected in repository `.vice.toml` with `SecurityBoundaryError`) (#268).
  - **Parallel RPC & CLI**: `compile_matrix` JSON-RPC method (with multi-process `ProcessTree` cancellation) and `vice matrix` CLI emitting `codegen_diff` tables in `text`/`json`/`markdown` (#269).
  - **Vim/Neovim `:ViceMatrix`**: Read-only `vice://matrix/<bufnr>` summary pane with best/worst row highlights (`ViceDiffAdd`/`ViceDiffDelete`), `<CR>` jump-to-mirror, `<Plug>(ViceMatrix)`, and Lua `require('vice').matrix()` (#270).
- **Engine Latency Budget (`scripts/bench_serve.py`)** (#271):
  - **Offline Benchmark Harness**: Stdlib-only harness driving `vice serve` over binary NDJSON stdio (`cold_start`, `health`, `compile_python`, `diff`, `cfg_layout`, `mca_heatmap`, `source_cost`, `parse_only`) with `text`/`json`/`markdown` reports (#272).
  - **Baseline & CI Gate**: Committed `benchmarks/serve_baseline.json`, `--check`/`--metric`/`--tolerance`/`--min-floor-ms` regression gate (exit `1` on regression, `2` on invalid baseline), CI `latency-budget` job, and README latency table (#273).

### Changed
- **BREAKING (MCP `analyze_performance`)**: `remarks` now returns Schema v1.x `OptRemark` objects instead of scraped `note` strings, `diagnostics` contains all diagnostics, and `remarks_pattern` uses `|`-separated literals or `fnmatch` globs (no user regex).
- `:ViceRemarks` no longer injects `-Rpass*` flags into the pane's compiler arguments or shows remarks as `note` diagnostics; a non-mode argument (e.g. `:ViceRemarks loop-vectorize`) is kept as a pass-name filter.

### Fixed
- **Windows Trust-Store Concurrency**: `WorkspaceTrustStore` now serializes in-process writers with a per-file `threading.Lock`, polls `msvcrt` `LK_NBLCK` with millisecond backoff instead of `LK_LOCK`'s 1 s retries, retries transient Windows sharing violations on read/replace, and raises (instead of silently wiping `trust.json`) when the store is unreadable during `trust()`/`revoke()` (#255).

---

## [0.5.0] - 2026-12-20 — M12 + M13 Release

### Added
- **CUDA PTX, SASS & Register/Spill Metrics (`cuda-ptx`, `cuda-sass`)**: Pure PTX parser (`.file`/`.loc` mapping, unused-label pruning, debug stripping), `ptxas -v` register/smem/cmem/spill parser flagging local-memory register spills as warnings, pure SASS parser (`cuobjdump --dump-sass --dump-lineinfo` / `nvdisasm`), `CudaPtxAdapter` (`nvcc -ptx` with `clang --cuda-device-only -S` fallback), `CudaSassAdapter` (`nvcc -cubin` + `cuobjdump`/`nvdisasm`), `.cu`/`.cuh` auto-routing, and default-deny `CUDA_POLICY` (#210–#214).
- **MLIR Adapter & `:VicePasses` MLIR Pipeline (`mlir`)**: Pure MLIR parser with `--mlir-print-debuginfo` inline/aliased/named/callsite location tracking, `MlirAdapter` (`mlir-opt`), `.mlir` auto-routing, default-deny `MLIR_POLICY`, and `:VicePasses` / `vice passes` support for `mlir-opt --mlir-print-ir-after-all` (#215–#218).
- **Expanded Offline ISA Reference (286 Opcodes across 7 ISAs)**: Added 55 PTX/GPU opcodes (memory spaces, `cp.async`, `ldmatrix`, `bar.sync`, `shfl.sync`, `vote.sync`, `mma.sync`, `wmma.mma`) and 54 RISC-V `rv64gc` + RVV vector opcodes to `data/opcodes.json`, with PTX/SASS predicate-guard stripping, dotted suffix fallback, compressed `c.*` RISC-V lookup, and automatic `nvptx*`/`riscv*` target routing (#219–#220).
- **Visual Assembly Intelligence**:
  - **CFG Jump Arrows (`:ViceToggleJumps`)**: Pure interval-coloring `src/vice_core/cfg.py` layout engine (x86-64, ARM64, PTX, RISC-V) + `cfg_layout` RPC + Unicode box-drawing gutter rendering (#222).
  - **MCA Latency/RThroughput Heatmap (`:ViceMcaHeatmap`)**: Per-instruction uOps/Latency/RThroughput parser (`parse_llvm_mca_metrics`), `mca_heatmap` RPC, `[3c · 1.0 RT]` inline badges, and light/dark `ViceHeatCool`/`ViceHeatWarm`/`ViceHeatHot` highlights (#223).
  - **Inlined-Function Callsites & `gD` (`:ViceShowInlined`)**: Inline `// inlined from <file>:<line>` annotations for `source_file_id > 0` and buffer-local `gD` jump to the inlined header (#224).
- **Git Codegen Diff & Binary Symbol Inspector**:
  - **`:ViceSnapshot git [ref]` & `vice diff --git <ref> <file>`**: Safe `shell=False` `git show <ref>:<relpath>` with strict ref validation and repository-root confinement (`git_source.py`, `git_snapshot` RPC) (#226, #239).
  - **`:ViceInspectBin <file> [symbol]` & `vice inspect <bin> [symbol]`**: Direct `.o`/`.so`/ELF/Mach-O/PE symbol listing (`llvm-nm`/`nm`, with macOS BSD `nm -U`) and single-symbol disassembly (`llvm-objdump --disassemble-symbols=` / GNU `objdump --disassemble=`, including ARM64/RISC-V 32-bit opcode words) (#227, #239).
- **Plugin Ecosystem & Out-of-Core ML Runtime Bridge**: Added `docs/WRITING_A_PLUGIN.md`, `vice.compilers` entry-point contract tests (`tests/unit/test_plugins.py`, 100% coverage on `plugins.py`), and a trust-gated reference plugin scaffold (`examples/vice-ml-plugin/`) for Triton, TorchInductor, and JAX StableHLO/HLO gated behind `VICE_ML_TRUST_EXEC=1` (#228–#230).
- **Thin VS Code Extension (`editors/vscode/`)**: Zero-runtime-dependency TypeScript client talking directly to `vice serve` over binary NDJSON JSON-RPC 2.0 (no LSP): `vice://` virtual documents, debounced live compile, 16-color light/dark sync decorations, side-by-side compare with server-cached `diff` RPC, register/SSA highlighting, offline opcode hover (`explain_opcode`), `[N insns]` CodeLens, Diagnostics, `Vice: Trust Config`, and dedicated CI job (#231–#236).
- **MCP Server v3 (`inspect_binary`)**: Added 7th MCP tool `inspect_binary` strictly confined to `--workspace-root` with validated symbol names and capped output, added `ptx`/`riscv` to `explain_opcode`, and added parametrized CUDA/MLIR MCP flag-policy security tests (#237–#238).

---

## [0.4.0] - 2026-12-17 — M10 + M11 Release

### Security
- **Per-Adapter MCP Compiler-Flag Allowlist (`flag_policy.py`)**: Replaced the MCP flag denylist with default-deny per-adapter `FlagPolicy` allowlists normalizing `--flag`/`-flag`, MSVC `/X`/`-X`, and joined/separate values across all built-in adapters (#161).
- **MCP Request & Custom-Compiler Bounds**: Custom `compilers.toml` compilers accept MCP flags only when opting in via `mcp_allowed_args`; added `vice mcp --workspace-root DIR` (default: cwd) to confine `source_path`; clamped `CompileRequest` `timeout_ms` (<= 120 s), `max_output_bytes` (<= 64 MiB), and `max_lines` (<= 1,000,000) (#162).
- **Java Adapter Trust & Annotation-Processor Hardening**: `javac` always receives `-proc:none` after user/project flags; unsafe processor/plugin/`-J`/`@argfile` flags are rejected from project config; Maven/Gradle auto-discovered classpaths require a trusted `.vice.toml` at or above the project root (#164).
- **Trust Store, `.rsp` Containment & Sanitizer**: Refused symlinked `.vice.toml`, `compile_commands.json`, and `.rsp` files (`lstat`, `O_NOFOLLOW`, `fstat` identity check); restricted `.rsp` allowed roots to the DB directory and project root; expanded the compile-DB sanitizer strip list (#165).
- **Process-Tree Isolation (`proctree.py`)**: Terminates the entire compiler process tree on timeout, cancellation, or output overflow (POSIX process groups + `killpg`, Windows Job Objects with `taskkill /T` fallback) with thread-safe pipe capture (#166).
- **SQLite VDBE Sandbox**: Added SQLite authorizer (blocking `ATTACH`/`DETACH`/`PRAGMA`/non-allowlisted functions), progress-handler deadline & cancellation, `setlimit` caps, `CREATE ... AS SELECT` rejection, and `sqlite3.Warning` handling (#167).

### Fixed
- **GAS Comment Markers**: Per-architecture comment markers keep AArch64 `#imm` operands (`//` only), recognize ARM32 `@` comments and Apple ARM64 `;`, and preserve x86 `;` statement separators (`rep; movsb`, `lock; cmpxchg`) (#169).
- **Mach-O Assembly & Section Stack**: Unified local-label regex preserves referenced `L_.str`/`l_.str` string literals and `LJTI` jump tables, hides `Ltmp*`/`Lfunc_*`, skips `__DWARF` and `__LD,__compact_unwind`, and tracks `.pushsection`/`.popsection`/`.previous` (#170).
- **MASM Parser**: Keeps data outside `PROC` and referenced `??_C@`/`__real@`/`__xmm@` constants, matches noise directives on exact tokens (`ENDLOOP:` preserved), and parses real MSVC `/FAcs` interleaved `; <N> : <source>` line markers (#171, #191).
- **Demangler**: Parses `llvm-undname` 18 output on Linux, strips the extra underscore on Mach-O `__Z` symbols, tightens Rust v0 `_R` detection, uses LRU eviction, and grows Windows `dbghelp` buffers up to 64 KiB (#172).
- **Zig & Rust Live Codegen**: Passes `-fllvm` by default to Zig 0.14+ for `-femit-asm`; recognizes rustc `<anon>` on Mach-O and vice runner temp files (`vice_*/source.<ext>`) as primary file (#191).
- **RPC Engine & `compile_commands.json` Robustness**: Catch-all `-32603` dispatch keeps `vice serve` alive; notifications never get replies; strict boolean validation; `health`/`list_compilers` run off the reader thread; additive Schema v1.x `error_kind = "cancelled"`; trusted DBs up to 256 MiB across all build dirs with `(path, mtime, size)` caching (#174, #175).
- **Editor RPC Client (`rpc.vim`)**: Isolated callback errors without corrupting partial NDJSON framing; client-side per-request timeouts (`g:vice_rpc_timeout_ms`, `-32002`) with worker restart after 3 timeouts; bootstrap negative caching (`g:vice_bootstrap_retry_s`); `VimLeavePre` cleanup registered in `ensure_started()`; Vim `'noblock'` (#176).

### Added & Improved
- **Editor & Engine Performance**: Batched highlights (`sign_placelist()` in Vim, hoisted line count and single range extmark for stale dim in Neovim), per-pane re-render, cached cursor register/SSA highlighting with single-call window reads (#178); server-side per-pane line cache for `diff` RPC (#179); lazy runner temp dirs, `RunResult.total_bytes`, and unified TTL compiler-probe cache (#180).
- **Editor UX & Lua API Parity**: In-flight `[…]` compiling indicator in `b:vice_status`, dynamic compiler completion (`pp`/`cpp-e` + cached IDs) and `:ViceFlags`/`:ViceSnapshot` completion, single-`echo` `:ViceCompilers`, synchronized multi-pane toggles, foreign Vim loclist preservation (`g:vice_diagnostics_loclist`), `<Plug>(ViceTrust)`/`<Plug>(ViceFlags)`, `require('vice').check_health()`, and unknown-key warnings in `setup()` (#186, #187).
- **Core Refactoring & Schema Hygiene**: Extracted `parsers/_common.py`, split `RpcServer._dispatch` / `compile_source` / `parse_gas_assembly`, froze `CommandSpec.env` and `LineMappings` with `MappingProxyType`, added cross-platform file locking to `WorkspaceTrustStore`, and fixed joined `-x<lang>` detection (#182, #183, #184).
- **CI, Packaging & Release Engineering**: 3-OS Vim (8.2/9.0/stable) + Neovim (0.10.4/stable/nightly) matrix, per-OS live toolchain jobs, macOS core, Python 3.14, Windows wheel smoke test, `conftest.py` `requires_tool` + `integration` marker, 88% coverage gate, ruff `S` rules, `.pre-commit-config.yaml`, single-sourced PEP 639 packaging, and least-privilege release workflow with provenance and opt-in PyPI trusted publishing (#190, #191, #192, #194, #195).
- **Documentation**: Added `*vice-lua*` section, filetype-aware `:ViceCompare` defaults, engine resolution order, and diagnostics UI notes to `doc/vice.txt`; synced `README.md`, `SECURITY.md`, and `AGENTS.md` (#188).

---

## [0.3.0] — M7 + M8 + M9 Release

### Added

#### Deep Codegen & Interactive Workflows (M8)
- **Refactor Snapshots (`:ViceSnapshot[!] [label|clear]`)**: Pin any mirror pane as a baseline; live edits and flag changes show instruction-count deltas (`[snap: -4 insns]`) in the statusline and label-normalized `+`/`-`/`~` gutter diff cues against the pinned baseline.
- **Register-Family & LLVM SSA Def-Use Highlighting (`:ViceToggleRegHighlight`)**: Moving the cursor onto any x86-64 register (`rax`/`eax`/`ax`/`al`/`ah`, `r8`..`r15*`, `xmm`/`ymm`/`zmm`), ARM64 register (`xN`/`wN`, `vN`/`qN`/`dN`/`sN`), or LLVM IR SSA value (`%val`, `%0`) highlights every occurrence in the enclosing function across both Neovim (`extmarks`) and Vim (`matchaddpos`).
- **LLVM Optimization Pass Pipeline Explorer (`:VicePasses[!] [flags...]` & `vice passes`)**: Captures Clang `-mllvm -print-after-all -mllvm -print-module-scope`, filters no-op passes by default, strips boilerplate metadata, demangles symbols, and opens synchronized `vice://passes/list` and `vice://passes/ir` panes with per-pass `+`/`-`/`~` diffs and `]p`/`[p` stepping.
- **Lazy-Loaded Offline Opcode Reference (`src/vice_core/data/opcodes.json`)**: Moved static opcode tables out of `opcodes.py` into packaged JSON loaded lazily on first `explain_opcode()` call and expanded coverage to 177 instructions (x86-64 SSE/AVX/FMA/SETcc, ARM64, WebAssembly).

#### Real Projects, CI Codegen Regression Guard & MCP v2 (M9)
- **CI Codegen Regression Guard (`vice diff`)**: Compares compiled output of two files with instruction, branch, call, SIMD, memory-op, and optional `llvm-mca` Block RThroughput/IPC deltas, GitHub PR Markdown tables (`--format markdown`), JSON output, and `--fail-on-regression [PCT]` CI gating.
- **AI Performance-Tuning MCP Server v2 (`vice mcp`)**: Expanded zero-dep MCP server from 3 to 6 tools with `compare_implementations`, `analyze_performance` (`llvm-mca` + Clang `-Rpass*` remarks), and `explain_opcode`.
- **C/C++ Live Preprocessor Expansion (`:VicePreprocess` / `preprocess`)**: Expands macros and `#include`s via `clang -E` / `gcc -E` with linemarker source mapping and system-header collapsing.
- **Zero-Install SQLite VDBE Bytecode (`sqlite` / `sql`)**: Explains `.sql` buffers (`auto`-routed) using Python stdlib `sqlite3` `:memory:` `EXPLAIN` + `EXPLAIN QUERY PLAN` with statement-to-opcode line mappings and sandboxed DDL/read-only enforcement.
- **Real-Project Build Helpers**: Multi-build-dir CMake discovery (`find_all_compile_commands()` supporting `build-debug/`, `build-release/`, `cmake-build-*`, `out/build/*`) and automatic Maven/Gradle Java classpath detection (`target/classes`, `build/classes/java/main`).

### Fixed & Hardened (M7)
- **Security**: Workspace-trust containment and hashing for `@file.rsp` response files, TOCTOU-free `read_trusted_bytes()`, atomic `trust.json` writes, Python parser DoS/recursion guards, 16 MiB RPC/MCP line caps, and MCP compiler-flag allowlisting.
- **Performance**: Language-first `CompilerRegistry.resolve("auto")`, shared `process_utils.py` probe cache, skip `-dumpmachine` on `javac`, and thread-safe locks on demangler, compile-db cache, and RPC worker threads.
- **Editor Stability & Polish**: Preserved mirror scroll/cursor viewport across live recompiles, `last_request_id` staleness check, worker exit-race & crash-backoff guards, numeric `pane_10` > `pane_9` sorting, merged multi-mirror diagnostics, upward `:ViceTrust` discovery, live `OptionSet background` highlight refresh, Visual-mode `keymaps.context`, language-aware `:ViceCompare` defaults, ARM64 `K` target routing, smarter `gd` & function-only folding, and expanded RPC health checks.

---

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
