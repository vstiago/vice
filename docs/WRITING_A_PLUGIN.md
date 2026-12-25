# Writing a `vice` Compiler Plugin

`vice-core` stays **zero-dependency (Python 3.11+ stdlib only)** and never runs `exec()`/`eval()` on user code.
To add a proprietary toolchain, domain-specific IR compiler, or heavy Python-hosted ML compiler (Triton, TorchInductor, JAX, Mojo, etc.), publish a small Python package that registers an entry point under `vice.compilers`.

## 1. Declare the Entry Point

In your plugin's `pyproject.toml`:

```toml
[project]
name = "vice-my-compiler"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["vice-core>=0.5.0"]

[project.entry-points."vice.compilers"]
my_compiler = "vice_my_compiler:create_adapters"
```

The entry point may resolve to:
- a `CompilerAdapter` instance,
- a zero-arg callable returning a single `CompilerAdapter`, or
- a zero-arg callable returning an iterable of `CompilerAdapter` instances.

`vice-core` discovers entry points automatically in `CompilerRegistry` (`src/vice_core/plugins.py`) and isolates any load errors into `PluginLoadError` without breaking built-in adapters.

## 2. Implement `CompilerAdapter`

Every adapter implements the structural protocol in `vice_core.adapters.base.CompilerAdapter`:

| Member | Purpose |
| --- | --- |
| `id: str` | Unique lowercase identifier (e.g. `"triton"`, `"my-cc"`) |
| `name: str` | Human-readable display name for `:ViceCompilers` |
| `languages: tuple[str, ...]` | Canonical language tags (e.g. `("python",)`, `("mlir",)`) |
| `detect() -> CompilerDescriptor` | Fast availability/version probe (`available=False` when missing) |
| `build_command(req, *, project_args=(), cwd_override=None) -> CommandSpec` | Build argv (`shell=False` only) |
| `execute(req, spec, *, cancel_event=None, on_process_start=None) -> RunResult` | *(Optional)* Custom multi-step or in-process execution |
| `parse_assembly(raw_text, req) -> ParsedAssembly` | Pure parser returning sequential 1-based `AsmLine`s + `LineMappings` |
| `parse_diagnostics(stderr, req) -> tuple[Diagnostic, ...]` | Extract structured errors/warnings/notes |
| `compiler_info(spec) -> CompilerInfo` | Metadata for statusline, JSON output, and MCP |
| `flag_policy() -> FlagPolicy` | *(Recommended)* Default-deny allowlist for untrusted MCP callers |

> **Note:** If an adapter omits `flag_policy()`, `vice`'s MCP server rejects all `extra_args` by default (default-deny).

## 3. Security & Trust Boundaries

1. **Never use `shell=True`** in subprocess calls. Pass an explicit `argv` tuple and use `vice_core.process_utils.creation_flags()` on Windows.
2. **Gate code execution explicitly.** Compilers like Triton, `torch.compile`, or `jax.jit` execute user Python to trace kernels. Always run them in an isolated subprocess (`python -I`), require an explicit user opt-in (such as an environment variable or trust flag), and enforce timeouts.
3. **Keep parsers pure.** Reuse `vice_core.parsers.ptx.parse_ptx_assembly`, `vice_core.parsers.mlir.parse_mlir`, or `vice_core.parsers._common.finalize_parsed_assembly` so unit tests run offline on every OS.

## 4. Reference Examples

- [`examples/vice-ml-plugin/`](../examples/vice-ml-plugin/): trust-gated ML compiler scaffold (**Triton** TTIR/PTX, **TorchInductor**, and **JAX StableHLO/HLO**, gated by `VICE_ML_TRUST_EXEC=1`).
- [`examples/vice-jit-plugin/`](../examples/vice-jit-plugin/): trust-gated runtime-JIT scaffold (**.NET RyuJIT** `DOTNET_JitDisasm` gated by `VICE_DOTNET_TRUST_EXEC=1`, and **Julia** `code_native` gated by `VICE_JULIA_TRUST_EXEC=1`).

## 5. Testing Your Plugin

```python
from vice_core.plugins import discover_plugin_adapters
from vice_core.registry import CompilerRegistry

reg = CompilerRegistry(load_plugins=False)
for adapter in create_adapters():
    reg.register(adapter)
assert reg.get("triton") is not None
```

Verify with `vice list-compilers` once installed (`pip install -e .`).
