# Work Breakdown Structure (WBS)

> Milestones **M0–M16** are tracked historically in [GitHub Milestones](https://github.com/vstiago/vice/milestones?state=all). This document tracks the active Work Breakdown Structure starting with **M17**.

---

## M17: Security Hardening, Adapter Correctness & UX Polish & v0.9.0 Release

- **GitHub Milestone:** [M17 (#18)](https://github.com/vstiago/vice/milestone/18)
- **Baseline:** Post-v0.8.0 deep audit at `24d006e`
- **Scope:** 6 Epics, 19 Tasks (25 GitHub issues: `#338`–`#362`)

> **Security Disclosure Policy:** Because `vstiago/vice` is a public repository, exploit/bypass mechanics for `17.1.*` items are intentionally withheld here per [`SECURITY.md`](../SECURITY.md). This WBS records only defensive hardening goals, affected modules, and acceptance criteria. See the maintainer's private security advisory / notes (WBS 17.x security details) for reproduction vectors.

### Epic Summary

| WBS | Epic | Issue | Priority | Areas | Tasks |
|---|---|---|---|---|---|
| **17.1** | Security Boundary Hardening (MCP, CI & VS Code) | [#338](https://github.com/vstiago/vice/issues/338) | P0 | `area:security` | 5 (`17.1.1`–`17.1.5`) |
| **17.2** | Adapter Contract, Parser Correctness & End-to-End Test Coverage | [#344](https://github.com/vstiago/vice/issues/344) | P0 | `area:compilers`, `area:core` | 3 (`17.2.1`–`17.2.3`) |
| **17.3** | Core Engine Reliability, Concurrency & Architecture Refactoring | [#348](https://github.com/vstiago/vice/issues/348) | P1 | `area:core` | 3 (`17.3.1`–`17.3.3`) |
| **17.4** | Vim & Neovim UX Polish, Performance & Cross-Editor Parity | [#352](https://github.com/vstiago/vice/issues/352) | P1 | `area:vim`, `area:neovim` | 3 (`17.4.1`–`17.4.3`) |
| **17.5** | VS Code, Emacs, CLI & MCP UX Hardening | [#356](https://github.com/vstiago/vice/issues/356) | P1 | `area:vscode`, `area:ai`, `area:core` | 3 (`17.5.1`–`17.5.3`) |
| **17.6** | Documentation Sync & v0.9.0 Release Prep | [#360](https://github.com/vstiago/vice/issues/360) | P1 | `area:docs`, `area:release` | 2 (`17.6.1`–`17.6.2`) |

---

### [17.1] Security Boundary Hardening (MCP, CI & VS Code) — [#338](https://github.com/vstiago/vice/issues/338)

Harden untrusted-caller security boundaries across `vice mcp`, `vice ci-check` / `action.yml`, compiler/bytecode adapters, and VS Code configuration scope.

#### `17.1.1` Harden untrusted-input policy for compile-time execution adapters (Nim, Haskell GHC) in MCP & CI — [#339](https://github.com/vstiago/vice/issues/339) · `P0` · `area:security` `area:compilers` `area:ai` `area:ci`
- [ ] Add an explicit adapter capability flag (e.g. `safe_for_untrusted: bool`) distinguishing adapters safe for untrusted input from those with compile-time execution/pragma surfaces.
- [ ] Restrict `nim`, `haskell`, and `haskell-core` by default in `McpServer` and `ci_manifest.py` (or enforce compiler-level safe mode + explicit opt-in).
- [ ] Pass config-skip flags (`--skipParentCfg`, `--skipProjCfg`, `--skipUserCfg`) and enforce `req.max_output_bytes` when reading output in `src/vice_core/adapters/nim_odin.py`.
- [ ] Update `SECURITY.md` to document the untrusted-adapter policy.
- [ ] Add parametrized unit tests verifying default denial and opt-in behavior in MCP and CI.

#### `17.1.2` Harden `FlagPolicy` value validation (`NODE_V8_POLICY`, `ValueFlag` values & `_GNU_F_VALUED`) — [#340](https://github.com/vstiago/vice/issues/340) · `P0` · `area:security` `area:compilers` `area:ai`
- [ ] Tighten `NODE_V8_POLICY` in `src/vice_core/flag_policy.py` (`separate=False`, disallow flag-like values).
- [ ] Disallow leading `-` in `ValueFlag` value validators where values cannot be flags (`GNU_CC_POLICY`, `LLVM_MCA_POLICY`, `ZIG_POLICY`, `RUSTC_POLICY`, `SWIFT_POLICY`, `MLIR_POLICY`).
- [ ] Wire per-flag value regexes in `_GNU_F_VALUED` (`flag_policy.py:343-369, 444`) instead of using the broad fallback pattern.
- [ ] Expand `GNU_CC_PROJECT_DENIED` (`--prefix`, `-mllvm`, `-Wp,`/`-Xpreprocessor`, `-Wa,`/`-Xassembler`, `-ftime-trace=`, normalized `--Xclang`).
- [ ] Scope placeholder substitution (`{input}`, `{output}`, `{remarks}`) in `src/vice_core/runner.py` to adapter template tokens rather than caller-supplied `extra_args`.
- [ ] Add parametrized unit tests for joined/separate spellings, flag-like values, `_GNU_F_VALUED` constraints, and placeholder handling.

#### `17.1.3` Isolate `McpServer` plugin loading, trust defaults, workspace confinement & preprocessor exposure — [#341](https://github.com/vstiago/vice/issues/341) · `P0` · `area:security` `area:ai`
- [ ] Default `McpServer` (`src/vice_core/mcp_server.py`) to `CompilerRegistry(load_plugins=False)` with an explicit `--allow-plugins` CLI opt-in.
- [ ] Ignore/strip `VICE_*_TRUST_EXEC` opt-in environment variables in MCP mode.
- [ ] Isolate `WorkspaceTrustStore` in MCP mode or validate trusted `project_args` through `_validate_mcp_extra_args()`.
- [ ] Default `self._workspace_root` to `Path.cwd().resolve()` when `workspace_root` is omitted.
- [ ] Add `lstat` / `S_ISLNK` rejection to `inspect_binary` path confinement (matching `profile_hotspots` and `binary_size`).
- [ ] Disable `preprocess` (and assembler input modes) by default in MCP or require explicit opt-in.
- [ ] Document OS-sandbox guidance for native compilers in `SECURITY.md`.

#### `17.1.4` Restrict VS Code `vice.pythonPath` to application/machine scope & `untrustedWorkspaces` — [#342](https://github.com/vstiago/vice/issues/342) · `P0` · `area:security` `area:vscode`
- [ ] Declare `"scope": "application"` (or `"machine"`) on `vice.pythonPath` in `editors/vscode/package.json`.
- [ ] Declare `capabilities.untrustedWorkspaces` restricting `vice.pythonPath` in `editors/vscode/package.json`.
- [ ] Read `cfg.inspect<string>("pythonPath")?.globalValue` in `createRpcClient()` (`editors/vscode/src/extension.ts`) so workspace and folder overrides are ignored in code as well.
- [ ] Add unit tests covering configuration resolution.

#### `17.1.5` Harden SQLite VDBE authorizer, trust/`compile_db` symlinks, Go/MSVC object isolation & CI supply chain — [#343](https://github.com/vstiago/vice/issues/343) · `P1` · `area:security` `area:compilers` `area:ci` `area:release`
- [ ] Replace SQLite VDBE DDL regex/denylist with a phase-aware allowlist authorizer (`src/vice_core/adapters/sqlite_vdbe.py`) and bound output bytes by `req.max_output_bytes`.
- [ ] Redirect Go (`-o`) and MSVC (`/Fo`) intermediate object files into `TemporaryDirectory` (`adapters/go.py`, `adapters/msvc.py`).
- [ ] Pass `-E` and/or clear `LUA_INIT`/`LUA_INIT_5_1` in `src/vice_core/adapters/luajit.py`.
- [ ] Harden `WorkspaceTrustStore.trust()` (`src/vice_core/config.py:360-374`) with single-fd `O_NOFOLLOW`, `(st_ino, st_dev)` verification, and size cap.
- [ ] Reject symlinked intermediate build directories in `src/vice_core/compile_db.py:374-389` and resolve `db_path` before computing `@rsp` roots.
- [ ] Add `--no-textconv` and `-c core.fsmonitor=false` to `git` invocations in `src/vice_core/git_source.py`.
- [ ] Add node/line budget and `cancel_event` checks inside `src/vice_core/parsers/python_ast.py` and `python_dis.py`.
- [ ] Reuse `_md_code()` in `src/vice_core/codegen_diff.py` and `binary_size.py` for Markdown report spans.
- [ ] Pin third-party GitHub Actions to full 40-char commit SHAs (with `# vX.Y.Z` comments for Dependabot) and pin exact versions/lockfile for `@vscode/vsce` and `ovsx` in `action.yml`, `.github/workflows/ci.yml`, and `.github/workflows/release.yml`.

---

### [17.2] Adapter Contract, Parser Correctness & End-to-End Test Coverage — [#344](https://github.com/vstiago/vice/issues/344)

Fix the 7-adapter `compile_source()` `TypeError` regression, eliminate parser line-0 crashes and minor backend bugs, standardize parsers on `parsers/_common.py`, and add a parametrized contract test covering all 28 built-in adapters.

#### `17.2.1` Fix `on_process_start` `TypeError` across 7 built-in adapters & formalize typed adapter hook protocols — [#345](https://github.com/vstiago/vice/issues/345) · `P0` · `area:compilers` `area:core`
- [ ] Add `on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None` and forward it to `run_command_spec()` in `_GhcBaseAdapter` (`haskell`, `haskell-core`), `LuaJitAdapter`, `NimAdapter`, `NodeV8Adapter`, `OcamlAdapter`, and `SpirvAdapter` (plus `examples/vice-jit-plugin`).
- [ ] Formalize optional adapter hook protocols (`execute`, `flag_policy`, `parse_remarks`, `project_notices`, `trusted_root`) in `src/vice_core/adapters/base.py`.
- [ ] Replace untyped `getattr()` dispatch in `src/vice_core/registry.py:700-736` with typed `isinstance()` / `Protocol` checks so `mypy --strict` enforces signatures.

#### `17.2.2` Fix line-0 parser crashes, AMDGPU default demangling, `PreprocessAdapter` GCC fallback & CLI `explain --arch` — [#346](https://github.com/vstiago/vice/issues/346) · `P0` · `area:compilers` `area:core`
- [ ] Guard `line > 0` (`line if line > 0 else None`) in `parsers/amdgpu.py:124`, `parsers/spirv.py:73`, `parsers/luajit.py:47`, and `adapters/preprocess.py:87,123`.
- [ ] Fall back to `get_default_demangler()` in `parsers/amdgpu.py:150` when `demangle=True` and `demangler is None`.
- [ ] Select `-fdiagnostics-color=never` when `PreprocessAdapter` falls back to GCC (`adapters/preprocess.py:195`).
- [ ] Add `"amdgpu"` and `"spirv"` to `--arch` choices in `src/vice_core/cli.py:735`.
- [ ] Add regression unit tests for each of the 4 fixes.

#### `17.2.3` Add parametrized `compile_source()` contract tests across all 28 adapters & standardize parsers on `_common.py` — [#347](https://github.com/vstiago/vice/issues/347) · `P1` · `area:compilers` `area:ci`
- [ ] Add parametrized unit tests invoking `compile_source()` (with mocked `run_command_spec`) across all 28 registered adapters covering `on_process_start`, Schema v1 invariants, line-0 resilience, and `max_lines` truncation.
- [ ] Migrate assembly/bytecode parsers to import `ParsedAssembly` from `vice_core.parsers._common`, normalize paths via `normalize_path()`, and finalize via `finalize_parsed_assembly(..., max_lines=...)` (`amdgpu`, `spirv`, `luajit`, `v8_bytecode`, `ghc`).
- [ ] Move `parse_preprocessed_output()` from `src/vice_core/adapters/preprocess.py` into `src/vice_core/parsers/preprocess.py`.
- [ ] Eliminate redundant double `TemporaryDirectory` creation and brittle `argv.index()` slicing in `execute()` adapters (`haskell`, `luajit`, `nim_odin`, `node_v8`, `ocaml`, `spirv`).
- [ ] Use `probe_compiler_cached` consistently for version probing where appropriate.

---

### [17.3] Core Engine Reliability, Concurrency & Architecture Refactoring — [#348](https://github.com/vstiago/vice/issues/348)

Unify duplicated subprocess supervision and path-confinement helpers, eliminate synchronous RPC reader-thread blocking and dual-`ProcessTree` cancellation races, fix matrix defaults/MCA accuracy, and refactor god functions and eager imports for faster startup.

#### `17.3.1` Unify capped subprocess supervision, single `ProcessTree` ownership & shared path confinement — [#349](https://github.com/vstiago/vice/issues/349) · `P1` · `area:core` `area:security` `os:windows` `os:linux`
- [ ] Extract a single streaming-capped subprocess helper with `ProcessTree` and safe pipe cleanup.
- [ ] Replace duplicated copies in `binary_size.py` and `profile.py`, and migrate `binary_inspect.py` and `git_source.py` to it.
- [ ] Share a single `ProcessTree` between `runner.py` and `_ActiveJob` (`rpc.py:96-106`) via a cancel/kill callback instead of instantiating a second `ProcessTree`.
- [ ] Consolidate regular-file, symlink-refusal, and workspace-root confinement into one shared helper module (e.g. `src/vice_core/_fs.py`).

#### `17.3.2` Make blocking RPC handlers async, tighten param validation & fix matrix defaults/MCA accuracy — [#350](https://github.com/vstiago/vice/issues/350) · `P1` · `area:core`
- [ ] Offload `_handle_git_snapshot`, `_handle_inspect_binary`, `_handle_profile_overlay`, `_handle_size_report`, and matrix default-compiler discovery (`_handle_compile_matrix`) to `_spawn_job()`.
- [ ] Replace `bool(params.get("demangle", True))` (`rpc.py:870`) with `_param_bool()`; reject `bool` in integer validators (`rpc.py:353,356,572`); clamp `opt_pipeline` `max_passes`/`timeout_ms`; cap concurrent RPC jobs and matrix entries; build the `handlers` dict once in `RpcServer.__init__`; remove redundant `try/except _ParamsError` wrappers.
- [ ] Filter default matrix compilers by inferred source language in `rpc.py:807-815` and `cli.py:620-626`.
- [ ] Fix `matrix.py:457-476` so `include_mca=True` analyzes each entry's actual compiled assembly output (or skips cleanly when unsupported for that target).

#### `17.3.3` Decompose god functions, bound caches & lazy-load registry adapters for faster cold start — [#351](https://github.com/vstiago/vice/issues/351) · `P2` · `area:core`
- [ ] Refactor `McpServer._call_tool()` (395 lines) into a handler dispatch table.
- [ ] Deduplicate LLVM/MLIR `RunResult` → `OptPipelineResult` mapping in `src/vice_core/opt_pipeline.py` and extract shared input/flag helpers in `src/vice_core/cli.py`.
- [ ] Lazy-load built-in adapters in `CompilerRegistry` and defer heavy imports in `cli.py` to cut cold-start latency.
- [ ] Replace `_DB_CACHE.clear()` cliff eviction (`compile_db.py:460`) with an `OrderedDict` LRU plus total-bytes budget; bound `_PROCESS_LOCKS` (`config.py:174`).
- [ ] Type `CiDiffTarget.syntax: SyntaxFlavor` in `ci_manifest.py` and remove the sole `# type: ignore` (`ci_manifest.py:409`).
- [ ] Remove redundant `_creation_flags()` pass-through wrappers where appropriate.

---

### [17.4] Vim & Neovim UX Polish, Performance & Cross-Editor Parity — [#352](https://github.com/vstiago/vice/issues/352)

Fix Neovim `setup()` option gaps, `:ViceTrust` build-dir discovery, stuck statusline spinners, and classic Vim `CursorMoved` overhead; align Vim 8.2 / Vim 9 / Neovim visual parity and secondary-pane ergonomics.

#### `17.4.1` Fix Neovim `setup()` options, `:ViceTrust` build-dir discovery, stuck `[…]` statusline & Vim `CursorMoved` overhead — [#353](https://github.com/vstiago/vice/issues/353) · `P1` · `area:vim` `area:neovim`
- [ ] Add `show_jumps`, `show_heatmap`, and `show_inlined` to `OPTION_MAP` and `BOOL_KEYS` in `lua/vice/init.lua`.
- [ ] Align `s:find_trust_candidate` (`autoload/vice/core.vim:624-638`) with `compile_db.py` build dirs (or add a `discover_untrusted` RPC method) and make `registry.py` trust notices editor-neutral.
- [ ] Reset `l:pane.compiling = 0`, mark stale, and call `vice#view#update_pane_status()` on RPC error in `autoload/vice/view.vim:886-892`.
- [ ] Gate classic Vim `:Termdebug` PC sync so `CursorMoved *` does not autoload `core.vim` or scan `getbufinfo()` when no vice or Termdebug session is active (`plugin/vice.vim:197`, `autoload/vice/debug.vim:213`).
- [ ] Add parameterized headless Vim/Neovim tests covering these fixes.

#### `17.4.2` Unify Vim 8.2 / Vim 9 / Neovim visual parity, highlight safety & secondary-pane ergonomics — [#354](https://github.com/vstiago/vice/issues/354) · `P1` · `area:vim` `area:neovim`
- [ ] Warn instead of claiming `"enabled"` when Vim 8.2 lacks virtual-text props (`toggle_metrics`, `toggle_jumps`, `toggle_inlined`).
- [ ] Align `:ViceProfile` (line-bg signs in Vim 9), `:ViceMatrix` (`linehl` signs in classic Vim), and `ViceDebugPC` (`sign_text: '=>'` in Neovim).
- [ ] Avoid clobbering user-customized `Vice*` highlight groups on `OptionSet background`.
- [ ] Add `setlocal nomodeline` to scratch buffers and `str2nr()` coercion in `autoload/vice/view.vim:1575`.
- [ ] Reuse a single disassembly pane in `:ViceInspectBin` and wire `&l:statusline`, folding, cursor sync, register highlight, and target-aware `K`.
- [ ] Map `q` consistently (`:ViceOpen`, read-only `vice://context`), add loading indicator + `BufWipeout` cleanup in `:VicePasses`, switch `:ViceMatrix` to `bufhidden=wipe` + expose `preset`/`discover`/`include_mca`.
- [ ] Surface `engine.notes` in `:ViceCheckHealth` / `:checkhealth vice` and avoid blocking `Press ENTER` pauses in `:ViceCheckHealth` / `:ViceCompilers`.

#### `17.4.3` Improve command completions, scratch filetypes, ISA register/folding coverage & multi-pane compare UX — [#355](https://github.com/vstiago/vice/issues/355) · `P2` · `area:vim` `area:neovim`
- [ ] Add `-complete` specs for `:ViceContext`, `:VicePasses`, `:VicePreprocess`, and `:ViceProfile` (`off`/`clear`), and add missing compiler aliases to `s:comp_choices` in `plugin/vice.vim`.
- [ ] Assign accurate filetypes (`mlir`, `python`, `sql`, `java`, etc.) in `autoload/vice/core.vim:59-69` and `autoload/vice/passes.vim:80`.
- [ ] Extend `s:init_reg_families()` (RISC-V, AMDGPU) and `s:is_func_boundary()` (MLIR, WAT, Python, Go) in `autoload/vice/view.vim`.
- [ ] Coordinate stacked EOL virtual text on source buffers (`metrics`, `source_heat`, `remarks`, `profile`).
- [ ] Fix 2-mirror cursor sync and deterministic `:ViceSourceHeat` pane selection in `:ViceCompare`.
- [ ] Improve Neovim `K` hover placement/focusability (`autoload/vice/compat.vim`) and make 256-color `ViceLine1..16` `ctermbg` slots more distinct.

---

### [17.5] VS Code, Emacs, CLI & MCP UX Hardening — [#356](https://github.com/vstiago/vice/issues/356)

Bring the VS Code extension up to its documented lifecycle and UX bar, polish Emacs and CLI consistency across all 14 subcommands, and upgrade MCP tool schemas, error ergonomics, and token efficiency.

#### `17.5.1` Fix VS Code pane lifecycle, stderr drain, `python3` auto-detect, stale retention & bidirectional cursor sync — [#357](https://github.com/vstiago/vice/issues/357) · `P1` · `area:vscode`
- [ ] Drain `child.stderr` into a VS Code `OutputChannel`, cap `this.buffer` at 16 MiB, and add crash backoff in `editors/vscode/src/rpcClient.ts`.
- [ ] Implement `python3`/`python` fallback in `createRpcClient()` matching `package.json:72`.
- [ ] Add `onDidCloseTextDocument` pane cleanup; make `vice.close` close `vice://` tabs, cancel timers/RPCs, and clear `codeLensProvider`.
- [ ] Gate async responses by `buffer_tick` / request sequence, retain dimmed stale output on transient compile errors, and re-apply sync/diff decorations on `onDidChangeVisibleTextEditors`.
- [ ] React to `vice.pythonPath`, `vice.syntax`, `vice.demangle`, and `vice.showMetrics` in `onDidChangeConfiguration`.
- [ ] Implement bidirectional cursor/reveal sync matching `editors/vscode/README.md:16`, fix compare-mode source highlight clobbering, add clickable `statusBar` tooltip/command, enable untitled CodeLens, and expand `LANGUAGE_ID_MAP` to all supported languages.

#### `17.5.2` Polish Emacs client & CLI UX consistency across all 14 subcommands — [#358](https://github.com/vstiago/vice/issues/358) · `P2` · `area:core`
- [ ] In `editors/emacs/vice.el`: add `:risky t` on `vice-command`, light/dark theme-aware sync colors, crash backoff, and compiler completion.
- [ ] In `src/vice_core/cli.py`: add `--lang`/`--filetype` aliases and `-c` shorthand consistently across subcommands.
- [ ] Render remarks in `compile --format text` when `--remarks != off`; emit plain text in `size --diff --format text`; honor `--format json` in `trust <path>`; show `demanglers`, `plugin_errors`, and `config_errors` in `list-compilers` text mode; fix MLIR header in `passes`; update top-level CLI description/docstring.

#### `17.5.3` Upgrade MCP tool schemas, agent error ergonomics, token efficiency & tool coverage — [#359](https://github.com/vstiago/vice/issues/359) · `P2` · `area:ai`
- [ ] Update `TOOLS_SPEC` descriptions, parameter docs, and module docstring (9 tools, all 28 adapters).
- [ ] Make `compare_compilers` and `analyze_performance` defaults language-aware when `compiler_id == 'auto'`, and add `source_path` to `compare_implementations`.
- [ ] Return tool-level `isError: true` with concise recovery hints for policy/path errors where appropriate.
- [ ] Reduce redundant pretty-printed JSON token bloat between `content[0].text` and `structuredContent`.
- [ ] Evaluate/add MCP tools for `opt_pipeline` (`passes`) and `source_cost` (`cost`).

---

### [17.6] Documentation Sync & v0.9.0 Release Prep — [#360](https://github.com/vstiago/vice/issues/360)

Refresh README onboarding flow, synchronize vimdoc/architecture/use-case docs and stale docstrings with the codebase, verify benchmarks and CI, and cut `v0.9.0`.

#### `17.6.1` Restructure `README.md` & sync `doc/vice.txt`, `USE_CASES.md`, `ARCHITECTURE.md` & `DESIGN_DECISIONS.md` — [#361](https://github.com/vstiago/vice/issues/361) · `P1` · `area:docs`
- [ ] Place Requirements, Installation, and Quickstart above the full GIF gallery in `README.md` and add `:helptags` instructions for native packages.
- [ ] Sync `docs/USE_CASES.md` TOC (sections 9–12, `mcp v3`, `:ViceTrust` paths).
- [ ] Update `doc/vice.txt` (`g:vice_show_source_heat`, Highlight Groups section, `:ViceProfile off/clear`, secondary-pane mappings, full adapter list) and regenerate `website/docs.html`.
- [ ] Fix drift in `docs/ARCHITECTURE.md` (`source_col` omission), `docs/DESIGN_DECISIONS.md` (header version & Mermaid arrows), and stale module docstrings in `mcp_server.py`, `opcodes.py`, and `cli.py`.

#### `17.6.2` Version bump, `CHANGELOG`, latency benchmark check & tag `v0.9.0` — [#362](https://github.com/vstiago/vice/issues/362) · `P1` · `area:release`
- [ ] Bump version to `0.9.0` across `src/vice_core/__init__.py`, `editors/vscode/package.json`, `editors/emacs/vice.el`, `README.md`, `SECURITY.md`, and `website/`.
- [ ] Update `CHANGELOG.md` with all v0.9.0 changes and public-safe security hardening highlights.
- [ ] Run `scripts/bench_serve.py` and refresh `benchmarks/serve_baseline.json` if improved.
- [ ] Verify full CI matrix (Linux/Windows/macOS, Python 3.11–3.14, Vim/Neovim headless, VS Code, Emacs, zero-dep wheel smoke test).
- [ ] Tag and publish `v0.9.0`.

---

## Global Definition of Done (M17)

- [ ] `vice-core` stays Python 3.11+ stdlib-only (`dependencies = []`) and respects all security boundaries in `AGENTS.md` and `SECURITY.md`.
- [ ] `ruff check src tests scripts`, `ruff format --check src tests scripts`, `mypy src`, and `pytest -v` pass on Linux & Windows (plus macOS CI).
- [ ] All 28 registered adapters pass the `compile_source()` contract suite.
- [ ] Golden fixtures remain free of personal/machine paths (`test_no_personal_paths_leaked_in_any_fixture`).
- [ ] Documentation (`README.md`, `doc/vice.txt`, `website/docs.html`, `SECURITY.md`, `CHANGELOG.md`) matches shipped behavior.
