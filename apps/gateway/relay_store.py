#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TrueMem v7.0 中央路由器状态与异步唤醒核心（apps/gateway/relay_store.py）。"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

DEFAULT_HEARTBEAT_TTL_SEC = 90.0


@dataclass
class WorkerRecord:
    worker_id: str
    organ: str = ""
    capabilities: list[str] = field(default_factory=list)
    mode: str = "sse"
    status: str = "idle"
    registered_at: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)

    def to_public(self, ttl_sec: float = DEFAULT_HEARTBEAT_TTL_SEC) -> dict[str, Any]:
        age = max(0.0, time.time() - self.last_heartbeat)
        return {
            "worker_id": self.worker_id,
            "organ": self.organ,
            "capabilities": list(self.capabilities),
            "mode": self.mode,
            "status": self.status if age <= ttl_sec else "stale",
            "online": age <= ttl_sec,
            "heartbeat_age_sec": round(age, 2),
        }


@dataclass
class RelayTask:
    task_id: str
    seq: int
    worker_id: str
    order_by: str
    task_type: str
    title: str
    payload: dict[str, Any]
    state: str = "queued"  # queued | running | done | failed
    created_at: float = field(default_factory=time.time)
    completed_at: float | None = None
    result: dict[str, Any] | None = None
    done_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "seq": self.seq,
            "worker_id": self.worker_id,
            "order_by": self.order_by,
            "task_type": self.task_type,
            "title": self.title,
            "payload": self.payload,
            "state": self.state,
            "created_at": round(self.created_at, 3),
            "completed_at": round(self.completed_at, 3) if self.completed_at else None,
            "result": self.result,
        }


class RelayRouter:
    """In-process async central router with millisecond Event wakeups for Workers and Orders."""

    def __init__(self, heartbeat_ttl_sec: float = DEFAULT_HEARTBEAT_TTL_SEC) -> None:
        self.heartbeat_ttl_sec = float(heartbeat_ttl_sec)
        self._workers: dict[str, WorkerRecord] = {}
        self._worker_events: dict[str, asyncio.Event] = {}
        self._worker_queues: dict[str, list[RelayTask]] = {}
        self._tasks: dict[str, RelayTask] = {}
        self._seq = 0

    def _wake_event(self, worker_id: str) -> asyncio.Event:
        ev = self._worker_events.get(worker_id)
        if ev is None:
            ev = asyncio.Event()
            self._worker_events[worker_id] = ev
        return ev

    def has_worker(self, worker_id: str) -> bool:
        return worker_id in self._workers

    def register_worker(
        self,
        worker_id: str,
        *,
        organ: str = "",
        capabilities: list[str] | None = None,
        mode: str = "sse",
    ) -> dict[str, Any]:
        wid = str(worker_id or "").strip()
        if not wid:
            raise ValueError("worker_id is required")
        now = time.time()
        rec = self._workers.get(wid)
        if rec is None:
            rec = WorkerRecord(
                worker_id=wid,
                organ=str(organ or "").strip(),
                capabilities=[str(c) for c in (capabilities or []) if str(c).strip()],
                mode=str(mode or "sse").strip(),
                status="idle",
                registered_at=now,
                last_heartbeat=now,
            )
            self._workers[wid] = rec
        else:
            rec.organ = str(organ or rec.organ).strip()
            if capabilities is not None:
                rec.capabilities = [str(c) for c in capabilities if str(c).strip()]
            rec.mode = str(mode or rec.mode).strip()
            rec.status = "idle"
            rec.last_heartbeat = now
        self._worker_queues.setdefault(wid, [])
        self._wake_event(wid)
        return rec.to_public(self.heartbeat_ttl_sec)

    def heartbeat(self, worker_id: str, *, status: str = "idle") -> dict[str, Any]:
        rec = self._workers.get(worker_id)
        if rec is None:
            raise KeyError(f"worker not registered: {worker_id}")
        if status not in ("idle", "busy"):
            raise ValueError("status must be idle|busy")
        rec.status = status
        rec.last_heartbeat = time.time()
        return rec.to_public(self.heartbeat_ttl_sec)

    def list_workers(self) -> list[dict[str, Any]]:
        return [
            self._workers[k].to_public(self.heartbeat_ttl_sec)
            for k in sorted(self._workers.keys())
        ]

    def dispatch(
        self,
        *,
        worker_id: str,
        order_by: str,
        task_type: str,
        title: str,
        payload: dict[str, Any] | None = None,
    ) -> RelayTask:
        wid = str(worker_id or "").strip()
        if wid not in self._workers:
            raise KeyError(f"worker not registered: {wid}")
        self._seq += 1
        tid = f"RTK-{uuid.uuid4().hex[:8].upper()}"
        task = RelayTask(
            task_id=tid,
            seq=self._seq,
            worker_id=wid,
            order_by=str(order_by or "order").strip(),
            task_type=str(task_type or "code").strip(),
            title=str(title or "").strip() or tid,
            payload=dict(payload or {}),
        )
        self._tasks[tid] = task
        self._worker_queues.setdefault(wid, []).append(task)
        self._wake_event(wid).set()
        return task

    def pending_after(self, worker_id: str, after_seq: int) -> list[RelayTask]:
        return [t for t in self._worker_queues.get(worker_id, []) if t.seq > after_seq and t.state == "queued"]

    async def wait_for_tasks(self, worker_id: str, after_seq: int, timeout_sec: float) -> list[RelayTask]:
        items = self.pending_after(worker_id, after_seq)
        if items:
            return items
        ev = self._wake_event(worker_id)
        ev.clear()
        items = self.pending_after(worker_id, after_seq)
        if items:
            return items
        try:
            await asyncio.wait_for(ev.wait(), timeout=max(0.05, float(timeout_sec)))
        except asyncio.TimeoutError:
            return []
        return self.pending_after(worker_id, after_seq)

    def submit_result(
        self,
        task_id: str,
        *,
        worker_id: str,
        status: str,
        summary: str = "",
        output: Any = None,
        artifacts: list[str] | None = None,
    ) -> RelayTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"task not found: {task_id}")
        if worker_id and task.worker_id != worker_id:
            raise PermissionError("worker_id does not own this task")
        if status not in ("done", "failed"):
            raise ValueError("status must be done|failed")
        task.state = status
        task.completed_at = time.time()
        task.result = {
            "status": status,
            "summary": str(summary or ""),
            "output": output,
            "artifacts": list(artifacts or []),
        }
        task.done_event.set()
        rec = self._workers.get(task.worker_id)
        if rec is not None:
            rec.status = "idle"
            rec.last_heartbeat = time.time()
        return task

    def get_task(self, task_id: str) -> RelayTask | None:
        return self._tasks.get(task_id)
