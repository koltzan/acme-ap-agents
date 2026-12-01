"""SQLite system of record: inventory (README seed, extended with catalog prices), vendor master,
processed-invoice ledger (duplicate detection), payments and an append-only audit log."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from .config import SETTINGS

# README minimum seed (item, stock) + catalog unit price and category (our extension for price validation).
INVENTORY_SEED = [
    ("WidgetA", 15, 250.00, "widgets"),
    ("WidgetB", 10, 500.00, "widgets"),
    ("GadgetX", 5, 750.00, "gadgets"),
    ("FakeItem", 0, None, "unknown"),
]

# Approved vendor master (assumption: Acme keeps one). Address on file lets us catch remit-address changes,
# a classic invoice-fraud pattern. Aliases capture legitimate renames.
VENDOR_SEED = [
    ("Widgets Inc.", "100 Main St, Chicago, IL 60601", ""),
    ("Gadgets Co.", None, ""),
    ("Precision Parts Ltd.", "742 Evergreen Terrace, Springfield, IL 62704", ""),
    ("Global Supply Chain Partners", "88 Harbor Way, Baltimore, MD 21230", ""),
    ("Acme Industrial Supplies", None, ""),
    ("MegaWidgets Corp", None, ""),
    ("Consolidated Materials Group", None, ""),
    ("Summit Manufacturing Co.", None, ""),
    ("QuickShip Distributors", None, "FastShip Ltd."),
    ("Atlas Industrial Supply", "500 Commerce Blvd, Detroit, MI 48201", ""),
    ("TechParts International", None, ""),
    ("Reliable Components Inc.", None, ""),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory (item TEXT PRIMARY KEY, stock INTEGER NOT NULL, unit_price REAL, category TEXT);
CREATE TABLE IF NOT EXISTS vendors (name TEXT PRIMARY KEY, address TEXT, aliases TEXT, status TEXT DEFAULT 'approved');
CREATE TABLE IF NOT EXISTS processed_invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_number TEXT, vendor TEXT, revision TEXT, content_hash TEXT,
    total_usd REAL, decision TEXT, paid_usd REAL DEFAULT 0, source_file TEXT, processed_at TEXT);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT, invoice_number TEXT, vendor TEXT, amount_usd REAL, paid_at TEXT);
CREATE TABLE IF NOT EXISTS payment_claims (
    idempotency_key TEXT PRIMARY KEY, invoice_number TEXT, vendor TEXT, amount_usd REAL, status TEXT NOT NULL,
    reference TEXT, run_id TEXT, created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_processed_hash ON processed_invoices(content_hash);
CREATE INDEX IF NOT EXISTS ix_processed_number ON processed_invoices(invoice_number);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, invoice_number TEXT, stage TEXT, event TEXT, detail TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """One short-lived connection per unit of work: commit on success, roll back on any error.

    WAL lets the live event stream read while a run writes; busy_timeout makes writers wait instead of
    failing with 'database is locked' when the API, the worker and the stream touch the DB at once.
    """
    conn = sqlite3.connect(path or SETTINGS.db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(path: Optional[Path] = None, reset: bool = False) -> Path:
    path = Path(path or SETTINGS.db_path)
    if reset and path.exists():
        path.unlink()
    with connect(path) as c:
        c.executescript(SCHEMA)
        if c.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 0:
            c.executemany("INSERT INTO inventory VALUES (?,?,?,?)", INVENTORY_SEED)
        if c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == 0:
            c.executemany("INSERT INTO vendors (name, address, aliases) VALUES (?,?,?)", VENDOR_SEED)
    return path


class Repository:
    """Thin data-access layer; agents and tools only touch the DB through here."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or SETTINGS.db_path)
        init_db(self.path)

    # inventory
    def catalog(self) -> dict[str, dict]:
        with connect(self.path) as c:
            return {r["item"]: dict(r) for r in c.execute("SELECT * FROM inventory")}

    def get_item(self, item: str) -> Optional[dict]:
        with connect(self.path) as c:
            r = c.execute("SELECT * FROM inventory WHERE item = ?", (item,)).fetchone()
            return dict(r) if r else None

    # vendors
    def vendors(self) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute("SELECT * FROM vendors")]

    # ledger
    def find_invoices(self, invoice_number: str) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM processed_invoices WHERE invoice_number = ? ORDER BY id", (invoice_number,))]

    def find_by_hash(self, content_hash: str) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute("SELECT * FROM processed_invoices WHERE content_hash = ?", (content_hash,))]

    def vendor_history(self, vendor: str) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute(
                "SELECT invoice_number, total_usd, decision, paid_usd, processed_at FROM processed_invoices WHERE vendor = ? ORDER BY id", (vendor,))]

    def record_invoice(self, *, invoice_number, vendor, revision, content_hash, total_usd, decision, paid_usd, source_file):
        with connect(self.path) as c:
            c.execute(
                "INSERT INTO processed_invoices (invoice_number, vendor, revision, content_hash, total_usd, decision, paid_usd, source_file, processed_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (invoice_number, vendor, revision, content_hash, total_usd, decision, paid_usd, source_file, _now()))

    # payments: claim -> call bank -> settle. The claim's PRIMARY KEY is the invoice fingerprint, so the same
    # invoice can never be paid twice, even by two concurrent runs or after a crash between the bank call and the ledger write.
    def claim_payment(self, *, key: str, invoice_number, vendor, amount_usd, run_id) -> bool:
        with connect(self.path) as c:
            try:
                c.execute("INSERT INTO payment_claims (idempotency_key, invoice_number, vendor, amount_usd, status, run_id, created_at, updated_at) "
                          "VALUES (?,?,?,?,'pending',?,?,?)", (key, invoice_number, vendor, amount_usd, run_id, _now(), _now()))
                return True
            except sqlite3.IntegrityError:
                return False

    def settle_payment(self, *, key: str, reference: str, invoice_number, vendor, amount_usd) -> None:
        """Mark the claim paid and write the payment row in ONE transaction."""
        with connect(self.path) as c:
            c.execute("UPDATE payment_claims SET status='paid', reference=?, updated_at=? WHERE idempotency_key=? AND status='pending'",
                      (reference, _now(), key))
            c.execute("INSERT INTO payments (reference, invoice_number, vendor, amount_usd, paid_at) VALUES (?,?,?,?,?)",
                      (reference, invoice_number, vendor, amount_usd, _now()))

    def release_claim(self, key: str) -> None:
        """The bank declined: free the claim so the invoice can be retried."""
        with connect(self.path) as c:
            c.execute("DELETE FROM payment_claims WHERE idempotency_key=? AND status='pending'", (key,))

    def record_payment(self, *, reference, invoice_number, vendor, amount_usd):
        with connect(self.path) as c:
            c.execute("INSERT INTO payments (reference, invoice_number, vendor, amount_usd, paid_at) VALUES (?,?,?,?,?)",
                      (reference, invoice_number, vendor, amount_usd, _now()))

    def audit(self, *, run_id, invoice_number, stage, event, detail=None):
        with connect(self.path) as c:
            c.execute("INSERT INTO audit_log (ts, run_id, invoice_number, stage, event, detail) VALUES (?,?,?,?,?,?)",
                      (_now(), run_id, invoice_number, stage, event, json.dumps(detail or {}, default=str)))

    def ledger(self) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute("SELECT * FROM processed_invoices ORDER BY id")]

    def payments(self) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute("SELECT * FROM payments ORDER BY id")]
