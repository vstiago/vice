# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `0.7.x` / `main` | Yes |
| `< 0.7.0` | No — upgrade to the latest release |

## Security Architecture & Boundaries

`vice` executes local compiler toolchains and processes untrusted source repositories. Its core security boundaries are:

1. **No custom compiler executables from repositories**: Custom compiler executables and command templates are loaded **only** from the user-owned `compilers.toml` (`~/.config/vice/compilers.toml` on Linux/macOS or `%APPDATA%\vice\compilers.toml` on Windows) — never from repository `.vice.toml`.
2. **Explicit workspace trust & symlink refusal**: Project `.vice.toml` flags, `compile_commands.json`, expanded `@file.rsp` response files (constrained inside the DB directory and project root), and Maven/Gradle auto-discovered Java classpaths are ignored unless explicitly approved via `:ViceTrust` (tracked by canonical file path + SHA-256 content hash; symlinks are refused via `lstat`/`O_NOFOLLOW` and any modification revokes trust).
3. **No shell interpolation & process-tree isolation**: Compilers, Git (`git show`), binary inspection/size tools (`llvm-nm`/`nm`, `llvm-size`/`size`, `llvm-readobj`, `llvm-objdump`/`objdump`), and read-only profile readers (`perf script -i`, never `perf record`) are always invoked with explicit argv lists (`shell=False`). On timeout, cancellation, or output overflow, the entire process tree is terminated (POSIX process groups / Windows Job Objects).
4. **No user code execution in core**: The `python-dis` / `python-ast` adapters use stdlib `compile()`/`ast.parse()` only (never `exec()`/`eval()`). The `java` adapter always appends `-proc:none` to disable annotation processors. The `sqlite` VDBE adapter runs strictly on `:memory:` with a SQLite authorizer, progress-handler deadline, and `setlimit` caps. Out-of-core ML plugins that trace Python (`examples/vice-ml-plugin/`) are strictly opt-in (`VICE_ML_TRUST_EXEC=1`) and run in isolated `python -I` subprocesses.
5. **Bounded stdio framing & MCP allowlist**: `vice serve` and `vice mcp` enforce a 16 MiB line cap on binary stdio JSON-RPC framing, and `vice mcp` validates compiler flags via per-adapter allowlists (see below).
6. **Git ref, binary-inspector, profile & size confinement**: `:ViceSnapshot git [ref]` and `vice diff --git <ref>` validate refs against a strict allowlist (rejecting leading `-`, `..`, `@{`, whitespace, and control characters) and confine file paths inside the discovered Git repository root. `inspect_binary`, `profile_hotspots`, and `binary_size` validate inputs, reject symlinks (`lstat`/`S_ISLNK`), never implicitly record profiles (`perf script -i` only), confine sibling `.pdb` discovery inside `--workspace-root`, and enforce workspace-root confinement and streaming output caps (16 MiB stdout / 64 KiB stderr for size tools; capped streaming `Popen` + `ProcessTree` for `perf script -i`).

## MCP Compiler-Flag Allowlist Model

`vice mcp` clients are AI agents whose input may be influenced by untrusted content (prompt injection), so compiler flags they send are treated as untrusted:

- **Default = reject.** Every built-in adapter (including `CUDA_POLICY` for `nvcc`/`clang` CUDA and `MLIR_POLICY` for `mlir-opt`) declares a `FlagPolicy` (`src/vice_core/flag_policy.py`) listing the flags an untrusted caller may pass: optimization levels, language standards, macro definitions, project-relative include directories, target/CPU/GPU-arch/ISA selection, warnings, debug info, and read-only IR passes. Any flag not on the list (such as `-Xcompiler`, `-ccbin`, `--load-pass-plugin`, `-o`, or `@rsp`) is rejected by default. Adapters without a policy accept no flags.
- **Normalized matching.** Spellings are normalized before matching (`--flag` vs `-flag`, MSVC `/X` vs `-X`), and value-taking flags are validated in both joined (`-DNAME`, `--target=x`) and separate (`-D NAME`) forms. Response files (`@file`), control characters, absolute or parent-escaping include paths are always rejected.
- **Checked against the adapter that actually runs.** Validation happens after `auto` / project `default_compiler` resolution, for every MCP tool (`compile_code`, `compare_compilers`, `compare_implementations`, `analyze_performance`).
- **Custom compilers are opt-in.** Compilers from `compilers.toml` accept MCP flags only if their entry declares `mcp_allowed_args = [...]` (exact tokens; a trailing `*` matches by prefix). Because `compilers.toml` is user-owned, repositories cannot widen this list.
- **Workspace root.** `vice mcp --workspace-root DIR` (default: the current directory) rejects `source_path`, `inspect_binary` `path` (and sibling `.pdb`), `profile_hotspots` `path`/`binary_path`, and `binary_size` `path`/`diff_path` values that are symlinks (for profile/size/PDB) or resolve outside `DIR`.
- **Resource clamps.** `CompileRequest` clamps `timeout_ms` to 120 s, `max_output_bytes` to 64 MiB and `max_lines` to 1,000,000 for every front-end; `inspect_binary` caps MCP disassembly output to 2,000 lines; `profile_hotspots` streams `perf script -i` with a byte cap and rejects oversized profile files; `binary_size` streams `nm`/`size`/`readobj` with a 16 MiB stdout cap and 64 KiB stderr cap.

Flags from the editor UI, the CLI, and trusted project configuration (`:ViceTrust`) are user-controlled and are not filtered by this allowlist.

## Reporting a Vulnerability

If you discover a security issue (such as a workspace-trust bypass, command injection, or unintended code execution), please **do not** open a public GitHub issue.

Instead, report it privately via GitHub's **Security → Advisories → Report a vulnerability** page for `vstiago/vice`, or contact the maintainer directly. Please include:

- Steps to reproduce or a minimal proof-of-concept
- Affected OS, editor (Vim/Neovim), and Python version
- Potential impact

We aim to acknowledge reports promptly and coordinate a fix before public disclosure.
