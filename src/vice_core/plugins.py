"""Third-party compiler adapter discovery via ``importlib.metadata.entry_points``.

Packages can advertise custom adapters in their ``pyproject.toml``:

.. code-block:: toml

    [project.entry-points."vice.compilers"]
    my_lang = "my_pkg.vice_adapter:create_adapter"

Adapters implementing a custom ``execute()`` hook (see
:class:`vice_core.adapters.base.ExecutableAdapter`) must accept
``on_process_start`` and forward it to ``run_command_spec()`` when spawning
subprocesses.

Plugin load errors are isolated and reported without breaking built-in adapters.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from vice_core.adapters.base import CompilerAdapter

ENTRY_POINT_GROUP = "vice.compilers"


@dataclass(frozen=True)
class PluginLoadError:
    """Isolated load failure for a single third-party entry point."""

    entry_point: str
    error: str

    def to_dict(self) -> dict[str, str]:
        return {"entry_point": self.entry_point, "error": self.error}


def _is_adapter_like(obj: Any) -> bool:
    return (
        hasattr(obj, "id")
        and hasattr(obj, "detect")
        and callable(getattr(obj, "build_command", None))
        and callable(getattr(obj, "parse_assembly", None))
    )


def discover_plugin_adapters(
    *,
    entry_points_fn: Callable[..., Iterable[Any]] | None = None,
) -> tuple[list[CompilerAdapter], list[PluginLoadError]]:
    """Load adapters registered under the ``vice.compilers`` entry-point group."""
    ep_loader = entry_points_fn if entry_points_fn is not None else importlib.metadata.entry_points
    adapters: list[CompilerAdapter] = []
    errors: list[PluginLoadError] = []

    try:
        discovered = list(ep_loader(group=ENTRY_POINT_GROUP))
    except Exception as exc:  # pragma: no cover - defensive stdlib boundary
        return [], [PluginLoadError(entry_point=ENTRY_POINT_GROUP, error=str(exc))]

    for ep in discovered:
        ep_name = str(getattr(ep, "name", repr(ep)))
        try:
            loaded = ep.load()
            produced = loaded() if callable(loaded) and not _is_adapter_like(loaded) else loaded
            if _is_adapter_like(produced):
                adapters.append(produced)
            elif isinstance(produced, Iterable):
                for item in produced:
                    if _is_adapter_like(item):
                        adapters.append(item)
                    else:
                        errors.append(
                            PluginLoadError(
                                entry_point=ep_name,
                                error=f"Item {item!r} does not implement CompilerAdapter",
                            )
                        )
            else:
                errors.append(
                    PluginLoadError(
                        entry_point=ep_name,
                        error=f"Entry point returned invalid adapter object: {produced!r}",
                    )
                )
        except Exception as exc:
            errors.append(PluginLoadError(entry_point=ep_name, error=str(exc)))

    return adapters, errors
