"""Reference out-of-core ML compiler plugin for ``vice`` (Triton, TorchInductor, JAX HLO)."""

from __future__ import annotations

from vice_ml_plugin.adapters import JaxHloAdapter, TorchInductorAdapter, TritonAdapter


def create_adapters() -> tuple[TritonAdapter, TorchInductorAdapter, JaxHloAdapter]:
    """Entry-point factory registered under ``vice.compilers``."""
    return (TritonAdapter(), TorchInductorAdapter(), JaxHloAdapter())


__all__ = ["JaxHloAdapter", "TorchInductorAdapter", "TritonAdapter", "create_adapters"]
