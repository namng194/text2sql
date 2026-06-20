"""LangGraph Platform-compatible API router.

Implements the subset of the LangGraph Platform API that agent-chat-ui requires.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from src.config import GRAPH_RECURSION_LIMIT
from src.web.platform.serializers import serialize_message, serialize_state_values
from src.web.platform.streaming import stream_graph_run
from src.web.platform.thread_store import ThreadStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["LangGraph Platform"])

_graph: Any = None
_thread_store: ThreadStore | None = None


def set_platform_dependencies(graph: Any, thread_store: ThreadStore) -> None:
    global _graph, _thread_store
    _graph = graph
    _thread_store = thread_store


def _get_graph():
    if _graph is None:
        raise HTTPException(503, "Graph not initialized")
    return _graph


def _get_store():
    if _thread_store is None:
        raise HTTPException(503, "Thread store not initialized")
    return _thread_store


@router.get("/info")
async def info():
    return {
        "version": "0.4.0",
        "graphs": {"agent": {"graph_id": "agent"}},
    }


@router.post("/threads")
async def create_thread(request: Request):
    body = await request.json()
    thread_id = body.get("thread_id") or str(uuid.uuid4())
    metadata = body.get("metadata", {})
    store = _get_store()
    record = store.create(thread_id, metadata)
    return _thread_response(record)


@router.post("/threads/search")
async def search_threads(request: Request):
    body = await request.json()
    limit = body.get("limit", 10)
    offset = body.get("offset", 0)
    metadata_filter = body.get("metadata")
    store = _get_store()
    records = store.search(metadata=metadata_filter, limit=limit, offset=offset)

    results = []
    graph = _get_graph()
    for record in records:
        resp = _thread_response(record)
        try:
            config = {"configurable": {"thread_id": record.thread_id}}
            snapshot = graph.get_state(config)
            if snapshot and snapshot.values:
                values = serialize_state_values(snapshot.values)
                resp["values"] = values
        except Exception:
            pass
        results.append(resp)
    return results


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: str):
    store = _get_store()
    record = store.get(thread_id)
    if not record:
        raise HTTPException(404, "Thread not found")
    resp = _thread_response(record)
    graph = _get_graph()
    try:
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = graph.get_state(config)
        if snapshot and snapshot.values:
            resp["values"] = serialize_state_values(snapshot.values)
    except Exception:
        pass
    return resp


@router.get("/threads/{thread_id}/state")
async def get_thread_state(thread_id: str):
    graph = _get_graph()
    config = {"configurable": {"thread_id": thread_id}}
    try:
        snapshot = graph.get_state(config)
    except Exception:
        raise HTTPException(404, "Thread state not found")

    if not snapshot or not snapshot.values:
        raise HTTPException(404, "Thread state not found")

    return _snapshot_to_state(snapshot, thread_id)


@router.post("/threads/{thread_id}/history")
async def get_thread_history(thread_id: str, request: Request):
    graph = _get_graph()
    body = await request.json() if await request.body() else {}
    limit = body.get("limit", 10)
    config = {"configurable": {"thread_id": thread_id}}

    history = []
    try:
        for state in graph.get_state_history(config):
            history.append(_snapshot_to_state(state, thread_id))
            if len(history) >= limit:
                break
    except Exception as e:
        logger.warning("History fetch failed: %s", e)

    return history


@router.post("/threads/{thread_id}/runs/stream")
async def stream_run(thread_id: str, request: Request):
    body = await request.json()
    input_data = body.get("input")
    command = body.get("command")
    if_not_exists = body.get("if_not_exists", "reject")

    store = _get_store()
    graph = _get_graph()

    if not store.get(thread_id):
        if if_not_exists == "create":
            metadata = body.get("metadata", {})
            assistant_id = body.get("assistant_id", "agent")
            metadata["graph_id"] = assistant_id
            store.create(thread_id, metadata)
        else:
            raise HTTPException(404, "Thread not found")

    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": GRAPH_RECURSION_LIMIT,
    }

    return StreamingResponse(
        stream_graph_run(graph, input_data, command, config, store, thread_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _thread_response(record) -> dict:
    return {
        "thread_id": record.thread_id,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "metadata": record.metadata,
        "status": {"status": record.status},
        "values": {},
    }


def _snapshot_to_state(snapshot, thread_id: str) -> dict:
    values = serialize_state_values(snapshot.values) if snapshot.values else {}

    tasks = []
    for task in (snapshot.tasks or []):
        task_dict = {
            "id": getattr(task, "id", str(uuid.uuid4())),
            "name": getattr(task, "name", ""),
            "error": getattr(task, "error", None),
            "interrupts": [],
            "state": None,
            "result": None,
        }
        if hasattr(task, "interrupts") and task.interrupts:
            for intr in task.interrupts:
                task_dict["interrupts"].append({
                    "value": intr.value,
                    "resumable": True,
                    "ns": getattr(intr, "ns", None),
                })
        tasks.append(task_dict)

    checkpoint_config = snapshot.config.get("configurable", {}) if snapshot.config else {}

    return {
        "values": values,
        "next": list(snapshot.next) if snapshot.next else [],
        "checkpoint": {
            "thread_id": thread_id,
            "checkpoint_ns": checkpoint_config.get("checkpoint_ns", ""),
            "checkpoint_id": checkpoint_config.get("checkpoint_id"),
        },
        "metadata": snapshot.metadata or {},
        "created_at": snapshot.metadata.get("created_at") if snapshot.metadata else None,
        "parent_checkpoint": (
            {
                "thread_id": thread_id,
                "checkpoint_ns": snapshot.parent_config["configurable"].get("checkpoint_ns", ""),
                "checkpoint_id": snapshot.parent_config["configurable"].get("checkpoint_id"),
            }
            if snapshot.parent_config
            else None
        ),
        "tasks": tasks,
    }
