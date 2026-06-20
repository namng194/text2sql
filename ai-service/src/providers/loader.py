"""Decorator-based provider registry with auto-discovery.

Usage::

    # In a provider module (e.g. src/providers/llm/bedrock.py):
    from src.providers.loader import provider

    @provider("bedrock_llm")
    class BedrockLLMProvider(LLMProvider):
        ...

    # At startup (e.g. src/globals.py):
    from src.providers.loader import get_provider

    llm_cls = get_provider("bedrock_llm")
    llm = llm_cls(config.aws)
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from typing import Any

logger = logging.getLogger(__name__)

PROVIDERS: dict[str, type] = {}
_discovered = False


def provider(name: str):
    """Class decorator that registers a provider under *name*."""

    def decorator(cls: type) -> type:
        PROVIDERS[name] = cls
        logger.debug("Registered provider '%s' -> %s", name, cls.__qualname__)
        return cls

    return decorator


def import_mods() -> None:
    """Walk ``src.providers`` sub-packages and import every module.

    This triggers all ``@provider`` decorators so that ``PROVIDERS``
    is fully populated.  Safe to call multiple times (no-op after first).
    """
    global _discovered
    if _discovered:
        return

    import src.providers as _pkg

    for _importer, modname, _ispkg in pkgutil.walk_packages(
        _pkg.__path__,
        prefix=_pkg.__name__ + ".",
    ):
        try:
            importlib.import_module(modname)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to import provider module %s: %s", modname, exc)

    _discovered = True
    logger.info("Provider discovery complete — %d providers registered", len(PROVIDERS))


def get_provider(name: str) -> type:
    """Return a previously registered provider class by *name*.

    Triggers auto-discovery on first call.
    """
    import_mods()
    try:
        return PROVIDERS[name]
    except KeyError:
        available = ", ".join(sorted(PROVIDERS)) or "(none)"
        raise KeyError(
            f"Unknown provider '{name}'. Available: {available}"
        ) from None


def list_providers() -> dict[str, type]:
    """Return a copy of all registered providers (triggers discovery)."""
    import_mods()
    return dict(PROVIDERS)
