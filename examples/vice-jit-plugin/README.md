# vice-jit-plugin (Example Out-of-Core Runtime-JIT Plugin)

Reference `vice.compilers` plugin for runtimes whose disassembly requires
executing user code:

- **`dotnet-jit`** — `.NET` RyuJIT disassembly via `DOTNET_JitDisasm=*`
- **`julia-native`** — Julia LLVM/native disassembly via `code_native`

## Security Model

Neither adapter is included in `vice-core`, and both **refuse to execute**
unless explicitly opted in:

```bash
export VICE_DOTNET_TRUST_EXEC=1   # opt in for dotnet-jit
export VICE_JULIA_TRUST_EXEC=1    # opt in for julia-native
```

All subprocesses run with `shell=False`, isolated temp directories, and strict
timeouts. Install into the same Python environment running `vice` with:

```bash
pip install -e examples/vice-jit-plugin
```
