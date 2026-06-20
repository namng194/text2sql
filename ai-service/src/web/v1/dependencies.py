"""FastAPI dependency injection for the SOC platform.

Provides the compiled graph as a dependency via `Depends(get_graph)`.
No more module-level globals in the router.
"""

from __future__ import annotations

from typing import Any

from src.web.v1.exceptions import ServiceNotReady

# The graph instance is set once during app lifespan.
_compiled_graph: Any = None


def set_graph(graph: Any) -> None:
    """Called once at startup to inject the compiled graph."""
    global _compiled_graph
    _compiled_graph = graph


def get_graph() -> Any:
    """FastAPI dependency — returns the compiled graph or raises 503."""
    if _compiled_graph is None:
        raise ServiceNotReady("Graph not initialized — service is still starting.")
    return _compiled_graph
