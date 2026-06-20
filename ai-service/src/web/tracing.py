"""Shared Langfuse tracing utilities for the web layer.

Provides a factory for ``LangfuseCallbackHandler`` and a module-level
``_thread_trace_map`` that both the v1 chat service and the LangGraph Platform
streaming path can use to keep interrupt/resume flows inside one trace.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# Maps thread_id -> Langfuse trace_id.
# Allows a resume call to continue the same trace that was opened by the
# initial run so that the full human-approval flow appears as one trace.
_thread_trace_map: dict[str, str] = {}


def make_langfuse_handler(trace_id: str | None = None):
    """Return a LangfuseCallbackHandler when DEBUG_MODE is enabled, else None.

    Reads DEBUG_MODE at call time so tests can set it via env vars without
    reloading the module.

    Passing *trace_id* links callbacks to an existing trace so that a resume
    step is nested inside the same Langfuse trace as the original run.
    """
    if os.environ.get("DEBUG_MODE", "").lower() != "true":
        return None
    try:
        from langfuse.langchain import CallbackHandler
        trace_context = {"trace_id": trace_id} if trace_id else None
        return CallbackHandler(trace_context=trace_context)
    except Exception:
        logger.exception("Failed to create LangfuseCallbackHandler — tracing disabled for this request")
        return None
