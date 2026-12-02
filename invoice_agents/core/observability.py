"""Structured JSON-lines logging. Each record carries the invoice run id so a whole run can be traced end to end."""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

run_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default="-")
_configured = False


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "run_id": run_id_var.get(),
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        return json.dumps(payload, default=str)


class StructLogger:
    def __init__(self, name: str):
        self._log = logging.getLogger(f"invoice.{name}")

    def _emit(self, level: int, event: str, **fields):
        self._log.log(level, event, extra={"fields": fields})

    def debug(self, event: str, **f): self._emit(logging.DEBUG, event, **f)
    def info(self, event: str, **f): self._emit(logging.INFO, event, **f)
    def warning(self, event: str, **f): self._emit(logging.WARNING, event, **f)
    def error(self, event: str, **f): self._emit(logging.ERROR, event, **f)


def configure_logging(log_dir: Path, verbose: bool = False) -> Path:
    """File gets full JSON logs; stderr only gets them when --verbose (the console UI is the human view)."""
    global _configured
    root = logging.getLogger("invoice")
    root.setLevel(logging.DEBUG)
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "pipeline.jsonl"
    if not _configured:
        fh = logging.FileHandler(path)
        fh.setFormatter(_JsonFormatter())
        root.addHandler(fh)
        if verbose:
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(_JsonFormatter())
            root.addHandler(sh)
        root.propagate = False
        _configured = True
    return path


def get_logger(name: str) -> StructLogger:
    return StructLogger(name)
