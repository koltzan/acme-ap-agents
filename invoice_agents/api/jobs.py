"""The run queue: ONE background worker fed by a bounded queue.

One worker on purpose: the ledger and duplicate detection need a single writer (SQLite, and "never pay twice").
The bound gives back-pressure (HTTP 429) instead of unbounded threads. Scaling out means a durable job table or
queue with per-vendor partitioning, not more threads here.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from fastapi import HTTPException


class RunQueue:
    def __init__(self, max_queued: int = 50):
        self.max_queued = max_queued
        self.queued = 0
        self.active_batch: Optional[str] = None
        self._lock = threading.Lock()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="baton-worker")

    def submit(self, n: int, fn: Callable[[], None]) -> None:
        """Queue `fn` (which runs `n` invoices), refusing with 429 when the queue is full."""
        with self._lock:
            if self.queued + n > self.max_queued:
                raise HTTPException(429, f"Run queue is full ({self.queued} waiting). Try again shortly.", headers={"Retry-After": "30"})
            self.queued += n

        def job():
            try:
                fn()
            finally:
                with self._lock:
                    self.queued -= n
        self._worker.submit(job)

    def status(self) -> dict:
        return {"queued": self.queued, "active_batch": self.active_batch, "max_queued": self.max_queued}

    def shutdown(self) -> None:
        self._worker.shutdown(wait=False, cancel_futures=True)
