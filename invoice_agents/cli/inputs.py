"""Turning the --invoice_path argument into the invoice files to process.

The case brief's own example is `--invoice_path=data/invoices/invoice1.txt`, but the sample files are named
`invoice_1001.txt` ... `invoice_1016.json`. A missing path is resolved to the single matching sample when there is
exactly one (invoice1 -> invoice_1001, invoice_1003 -> invoice_1003), and the CLI says which file it used. Anything
ambiguous or unknown is an error with suggestions. A guessed file is never processed silently.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SUPPORTED = {".txt", ".pdf", ".json", ".csv", ".xml", ".eml"}
SAMPLE_BASE = 1000   # the sample inbox is numbered from 1001


class InvoiceNotFound(FileNotFoundError):
    def __init__(self, path: Path, suggestions: list[str]):
        self.path, self.suggestions = path, suggestions
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        super().__init__(f"No invoice at {path}.{hint}")


@dataclass
class Resolved:
    files: list[Path]
    note: Optional[str] = None   # set when the requested path was resolved to a different file


def _number(stem: str) -> Optional[int]:
    m = re.findall(r"\d+", stem)
    return int(m[-1]) if m else None


def resolve(raw: str | Path) -> Resolved:
    target = Path(raw)
    if target.is_dir():
        return Resolved(sorted(p for p in target.iterdir() if p.suffix.lower() in SUPPORTED))
    if target.is_file():
        return Resolved([target])

    folder = target.parent if target.parent.is_dir() else None
    candidates = sorted(p for p in folder.iterdir() if p.suffix.lower() in SUPPORTED) if folder else []
    n = _number(target.stem)
    if n is not None:
        wanted = {n, SAMPLE_BASE + n} if n < SAMPLE_BASE else {n}
        same_number = [p for p in candidates if _number(p.stem) in wanted]
        same_type = [p for p in same_number if p.suffix.lower() == target.suffix.lower()] or same_number
        if len(same_type) == 1:
            return Resolved(same_type, note=f"{target.name} not found; using {same_type[0].name} (the sample invoices are numbered from 1001).")
        if same_type:
            raise InvoiceNotFound(target, [p.name for p in same_type])
    close = difflib.get_close_matches(target.name, [p.name for p in candidates], n=3, cutoff=0.5)
    raise InvoiceNotFound(target, close)
