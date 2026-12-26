# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `0.8.x` / `main` | Yes |
| `< 0.8.0` | No — upgrade to the latest release |

## Security Architecture & Boundaries

`vice` executes local compiler toolchains and processes untrusted source repositories. Its core security boundaries are:

1. **No custom compiler executables from repositories**: Custom compiler executables and command templates are loaded **only** from the user-owned `compilers.toml` (`~/.config/vice/compilers.toml` on Linux/macOS or `%APPDATA%\vice\compilers.toml` on Windows) — never from repository `.vice.toml`.
2. **Explicit workspace trust & symlink refusal**: Project `.vice.toml` flags, `compile_commands.json`, expanded `@file.rsp` response files (constrained inside the DB directory and project root), and Maven/Gradle auto-discovered Java classpaths are ignored unless explicitly approved via `:ViceTrust` (tracked by canonical file path + SHA-256 content hash; symlinks are refused via `lstat`/`O_NOFOLLOW` and any modification revokes trust).
3. **No shell interpolation & process-tree isolation**: Compilers, Git (`git show`), binary inspection/size tools (`llvm-nm`/`nm`, `llvm-size`/`size`, `llvm-readobj`, `llvm-objdump`/`objdump`), and read-only profile readers (`perf script -i`, never `perf record`) are always invoked with explicit argv lists (`shell=False`). On timeout, cancellation, or output overflow, the entire process tree is terminated (POSIX process groups / Windows Job Objects).
4. **No user code execution in core**: The `python-dis` / `python-ast` adapters use stdlib `compile()`/`ast.parse()` only (never `exec()`/`eval()`). `node-v8` uses compile-only `new vm.Script()` with per-run random nonce markers and clears inherited `NODE_OPTIONS`. `luajit` runs compile-and-list `luajit -bl` only. The `java` adapter always appends `-proc:none` to disable annotation processors. The `sqlite` VDBE adapter runs strictly on `:memory:` with a SQLite authorizer, progress-handler deadline, and `setlimit` caps. Out-of-core plugins that execute runtimes (`examples/vice-ml-plugin/`, `examples/vice-jit-plugin/`) are strictly opt-in (`VICE_ML_TRUST_EXEC=1`, `VICE_DOTNET_TRUST_EXEC=1`, `VICE_JULIA_TRUST_EXEC=1`).
5. **Bounded stdio framing, untrusted-adapter policy & MCP allowlist**: `vice serve`, `vice mcp`, and `editors/emacs/vice.el` enforce a 16 MiB line cap on UTF-8 NDJSON JSON-RPC framing. `vice mcp` and `vice ci-check` enforce both per-adapter `safe_for_untrusted` capability checks (disabling adapters with compile-time execution capabilities such as `nim`, `haskell`, and `haskell-core` in untrusted contexts) and per-adapter default-deny flag allowlists (see below). `nim` also skips external configuration files (`--skipParentCfg`, `--skipProjCfg`, `--skipUserCfg`) and bounds generated assembly file reads to `max_output_bytes`.
6. **Git ref, CI manifest, binary-inspector, profile & size confinement**: `:ViceSnapshot git [ref]` and `vice diff --git <ref>` validate refs against a strict allowlist (rejecting leading `-`, `..`, `@{`, whitespace, and control characters) and confine file paths inside the discovered Git repository root. `vice ci-check` reads `.vice-ci.toml` via `O_NOFOLLOW` + `fstat` with strict byte caps and isolated `WorkspaceTrustStore`. `inspect_binary`, `profile_hotspots`, and `binary_size` validate inputs, reject symlinks (`lstat`/`S_ISLNK`), never implicitly record profiles (`perf script -i` only), confine sibling `.pdb` discovery inside `--workspace-root`, and enforce workspace-root confinement and streaming output caps (16 MiB stdout / 64 KiB stderr for size tools; capped streaming `Popen` + `ProcessTree` for `perf script -i`).

## MCP Compiler-Flag Allowlist Model

`vice mcp` clients are AI agents whose input may be influenced by untrusted content (prompt injection), so compiler flags they send are treated as untrusted:

- **Default = reject.** Every built-in adapter (including `CUDA_POLICY` for `nvcc`/`clang` CUDA and `MLIR_POLICY` for `mlir-opt`) declares a `FlagPolicy` (`src/vice_core/flag_policy.py`) listing the flags an untrusted caller may pass: optimization levels, language standards, macro definitions, project-relative include directories, target/CPU/GPU-arch/ISA selection, warnings, debug info, and read-only IR passes. Any flag not on the list (such as `-Xcompiler`, `-ccbin`, `--load-pass-plugin`, `-o`, or `@rsp`) is rejected by default. Adapters without a policy accept no flags.
- **Normalized matching.** Spellings are normalized before matching (`--flag` vs `-flag`, MSVC `/X` vs `-X`), and value-taking flags are validated in both joined (`-DNAME`, `--target=x`) and separate (`-D NAME`) forms. Response files (`@file`), control characters, absolute or parent-escaping include paths are always rejected.
- **Checked against the adapter that actually runs.** Validation happens after `auto` / project `default_compiler` resolution, for every MCP tool (`compile_code`, `compare_compilers`, `compare_implementations`, `analyze_performance`).
- **Untrusted-adapter restriction.** Adapters whose toolchains support compile-time execution or inline build configuration declare `safe_for_untrusted = False` (`nim`, `haskell`, `haskell-core`) and are rejected by default in `vice mcp` (all compilation tools, after `auto` / project `default_compiler` resolution) and `vice ci-check` (after `auto` resolution; `.vice.toml` is never trusted in CI). The `preprocess` adapter and assembler input language modes (`-x assembler`, `-x assembler-with-cpp`) are also disabled in `vice mcp`. Run these compilers or modes locally via the editor UI or CLI directly.
- **Default MCP isolation.** `McpServer` disables entry-point plugins by default (`load_plugins=False`; opt in with `vice mcp --allow-plugins`), uses an isolated empty `WorkspaceTrustStore` (so workspace `.vice.toml` / `compile_commands.json` flags are not inherited unless a caller supplies a trust store), clears `VICE_*_TRUST_EXEC` opt-in environment variables inside `vice mcp`, and defaults `workspace_root` to the current working directory.
- **Custom compilers are opt-in.** Compilers from `compilers.toml` accept MCP flags only if their entry declares `mcp_allowed_args = [...]` (exact tokens; a trailing `*` matches by prefix). Because `compilers.toml` is user-owned, repositories cannot widen this list.
- **Workspace root & symlink refusal.** `vice mcp --workspace-root DIR` (default: the current directory) enforces workspace-root containment via `resolve()` on `source_path`, and additionally enforces `lstat`/`S_ISLNK` and regular-file checks on file-reading tools (`inspect_binary` `path` and sibling `.pdb`, `profile_hotspots` `path`/`binary_path`, and `binary_size` `path`/`diff_path`).
- **OS sandboxing note.** Native compiler drivers invoked by `vice mcp` still execute with the host user's filesystem read permissions. When exposing `vice mcp` to untrusted agents or repositories, run it inside an OS-level sandbox (such as a container, bubblewrap, Landlock, or AppContainer).
- **Resource clamps.** `CompileRequest` clamps `timeout_ms` to 120 s, `max_output_bytes` to 64 MiB and `max_lines` to 1,000,000 for every front-end; `inspect_binary` caps MCP disassembly output to 2,000 lines; `profile_hotspots` streams `perf script -i` with a byte cap and rejects oversized profile files; `binary_size` streams `nm`/`size`/`readobj` with a 16 MiB stdout cap and 64 KiB stderr cap.

Flags and adapters from the editor UI, the CLI, and trusted project configuration (`:ViceTrust`) are user-controlled and are not filtered by this untrusted-caller policy.

## Reporting a Vulnerability

If you discover a security issue (such as a workspace-trust bypass, command injection, or unintended code execution), please **do not** open a public GitHub issue.

Instead, report it privately via GitHub's **Security → Advisories → Report a vulnerability** page for `vstiago/vice`, or contact the maintainer directly. Please include:

- Steps to reproduce or a minimal proof-of-concept
- Affected OS, editor (Vim/Neovim), and Python version
- Potential impact

We aim to acknowledge reports promptly and coordinate a fix before public disclosure.
