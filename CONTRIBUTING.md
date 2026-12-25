# Contributing to vice

Thanks for helping! Please read [AGENTS.md](AGENTS.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
and [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) before making structural changes. The
non-negotiable rules in short:

- `src/vice_core/` is **Python 3.11+ stdlib only** (`dependencies = []`).
- Editors talk to the engine only through NDJSON JSON-RPC (`vice serve`) or the CLI; no `+python3`.
- Never `shell=True`, never `exec()`/`eval()` user buffers, and custom compilers come only from the
  user-owned `compilers.toml` (see [SECURITY.md](SECURITY.md)).
- Vim 8.2+/9 and Neovim 0.10+, Linux, Windows and macOS stay at parity.
- Parsers are pure functions tested against offline golden fixtures in `tests/fixtures/`, which
  must never contain personal or machine paths.

## Development setup

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pre-commit install              # ruff, ruff-format, mypy, fixture path guard
```

## Checks

```bash
ruff check src tests scripts
ruff format --check src tests scripts
mypy src
pytest -v                        # everything available on this machine
pytest -m "not integration"      # fully offline: no compilers or editors needed
pytest tests/unit --cov=vice_core   # coverage; CI enforces fail_under (pyproject.toml)
pre-commit run --all-files
```

### Live tests and `requires_tool`

Tests that need an external binary declare it, and are tagged `integration` automatically:

```python
@pytest.mark.requires_tool("clang", "llvm-objdump")
def test_live_disassembly() -> None: ...

def test_partly_live(requires_tool) -> None:
    clang = requires_tool("clang")   # path to the tool, or skip
```

Missing tools skip by default. Set `VICE_REQUIRE_TOOLS=clang,rustc` (or `*`) to turn a missing tool
into a failure; the CI live-toolchain jobs do this so live coverage can't silently disappear.

Editor tests run against every Vim/Neovim found on `PATH`. To target one binary, set
`VICE_TEST_EDITOR=vim|nvim` and optionally `VICE_TEST_EDITOR_EXE=/path/to/binary`.

## CI matrix

| Job | What runs |
| --- | --- |
| `lint` | ruff (check + format) over `src tests scripts`, mypy `--strict` |
| `python-core` | unit tests on Linux & Windows × Python 3.11-3.13 (3.14 allowed to fail), and macOS × Python 3.12 |
| `live-toolchains` | Linux: gcc, clang/LLVM (incl. llvm-mca), rustc, Go, Zig, JDK, LuaJIT, SPIR-V (`glslangValidator`/`spirv-dis`), OCaml, Nim, Node.js, plus the coverage gate. Windows: MSVC (`cl`) and LLVM clang. macOS: Apple clang |
| `editor-headless` | Vim v8.2 / v9.0 / stable and Neovim v0.10 / stable / nightly on Linux & Windows; Vim stable and Neovim stable on macOS |
| `package-build` | sdist + wheel build and installed-wheel smoke test on Linux and Windows |

## Pull requests

- One feature branch per task, small focused commits using conventional commit subjects that
  reference the issue, e.g. `fix(parsers): keep AArch64 '#' immediates (#169)`.
- Add or adjust tests with every change; bug fixes start with a failing test.
- New compiler adapters and editor commands follow the checklists in [AGENTS.md](AGENTS.md).
- Don't edit `CHANGELOG.md` or the version number in feature PRs; they are updated at release time.
