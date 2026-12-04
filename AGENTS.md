# AGENTS.md — Repository Guide for AI Agents & Contributors

Read `docs/ARCHITECTURE.md` before making structural changes.

## Non-Negotiable Architecture Rules

1. **Zero runtime third-party dependencies in `vice-core`**:
   - `src/vice_core/` MUST run on **Python 3.11+ stdlib only** (`tomllib`, `json`, `subprocess`, `threading`, `dataclasses`, etc.).
   - Dev tools (`pytest`, `ruff`, `mypy`) belong strictly in `[project.optional-dependencies].dev`.
2. **No embedded `+python3` in Vim/Neovim**:
   - Editors communicate with `vice-core` exclusively via async binary **NDJSON JSON-RPC 2.0** over stdio (`vice serve`) or CLI (`vice compile --format json`).
3. **Security boundary is strict**:
   - Custom compiler executables/templates are loaded ONLY from user-owned `compilers.toml`, NEVER from repository `.vice.toml`.
   - Project `.vice.toml` flags and `compile_commands.json` MUST pass through the workspace trust guard.
   - Never invoke compilers with `shell=True`. Never apply POSIX `shlex.split(..., posix=True)` to Windows paths.
4. **Cross-platform parity (Windows + Linux, Vim + Neovim)**:
   - Handle both ELF DWARF (v4/v5 `.file`/`.loc`) and Windows COFF/CodeView (`.cv_file`/4-field `.cv_loc`, quoted MSVC labels, `.seh_*`).
   - Gate `-masm=intel` to x86/x86-64 targets only.
   - Use `sys.stdin.buffer` / `sys.stdout.buffer` (binary UTF-8 `\n`) for stdio RPC, `CREATE_NO_WINDOW` on Windows subprocesses, and `bufnr` (never `file={name}`) in Vim signs.
5. **Pure parsers & golden fixtures**:
   - Keep `parse_assembly()` and `parse_diagnostics()` pure functions tested against golden fixtures under `tests/fixtures/` so unit tests pass offline on every OS.

## Verification Commands

### Windows (PowerShell)
```powershell
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\mypy.exe src
.\.venv\Scripts\pytest.exe -v
```

### Linux / macOS
```bash
ruff check src tests
ruff format --check src tests
mypy src
pytest -v
```

## Git & GitHub Workflow

- One feature branch per WBS Epic/Task (e.g., `feat/1.1-schema-v1`).
- Keep PRs small, reference the GitHub issue (`Closes #N`), and verify all checks above pass before pushing.
- Legacy 2021 prototype code is preserved at git tag `v0.0-legacy`.
