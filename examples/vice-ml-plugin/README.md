# `vice-ml-plugin` (Reference Out-of-Core ML Compiler Plugin)

A minimal, trust-gated reference plugin showing how to inspect **Triton** (TTIR / PTX), **TorchInductor** (generated Triton / C++), and **JAX** (StableHLO / HLO) inside `vice` without adding ML runtime dependencies or `exec()` to `vice-core`.

## Security Notice

Unlike `vice`'s built-in `python-dis` and `python-ast` adapters (which only parse/compile without executing code), ML compilers (`triton.compile`, `torch.compile`, `jax.jit`) **execute Python code** to trace kernels.

Therefore, every adapter in this plugin:
1. **Refuses to execute by default** unless you explicitly opt in with `VICE_ML_TRUST_EXEC=1`.
2. Runs in an **isolated child Python subprocess** (`python -I`, `shell=False`) with `vice`'s normal timeout and process-tree kill guards.
3. Declares a strict `FlagPolicy` allowlist for MCP callers.

## Install

```bash
pip install -e examples/vice-ml-plugin
VICE_ML_TRUST_EXEC=1 vice compile --compiler triton kernel.py
VICE_ML_TRUST_EXEC=1 vice compile --compiler jax-hlo model.py
VICE_ML_TRUST_EXEC=1 vice compile --compiler torch-inductor model.py
```
