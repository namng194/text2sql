"""In-memory thread metadata store for LangGraph Platform API compatibility."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class ThreadRecord:
    thread_id: str
    created_at: str
    updated_at: str
    metadata: dict[str, Any]
    status: str = "idle"


class ThreadStore:
    """Simple in-memory store for thread metadata."""

    def __init__(self):
        self._threads: dict[str, ThreadRecord] = {}

    def create(self, thread_id: str | None = None, metadata: dict | None = None) -> ThreadRecord:
        if thread_id is None:
            thread_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        record = ThreadRecord(
            thread_id=thread_id,
            created_at=now,
            updated_at=now,
            metadata=metadata or {},
        )
        self._threads[thread_id] = record
        return record

    def get(self, thread_id: str) -> ThreadRecord | None:
        return self._threads.get(thread_id)

    def search(self, metadata: dict | None = None, limit: int = 10, offset: int = 0) -> list[ThreadRecord]:
        results = list(self._threads.values())
        if metadata:
            results = [r for r in results if self._metadata_matches(r.metadata, metadata)]
        results.sort(key=lambda r: r.updated_at, reverse=True)
        return results[offset:offset + limit]

    def update_status(self, thread_id: str, status: str) -> None:
        record = self._threads.get(thread_id)
        if record:
            record.status = status
            record.updated_at = datetime.now(timezone.utc).isoformat()

    def _metadata_matches(self, record_meta: dict, filter_meta: dict) -> bool:
        for key, value in filter_meta.items():
            if record_meta.get(key) != value:
                return False
        return True
