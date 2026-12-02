"""Name normalization against master data."""
from __future__ import annotations

import difflib
import re
from typing import Optional


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def match_sku(name: str, catalog: dict) -> Optional[str]:
    """Exact match after stripping case/spaces/punctuation ("Widget A" -> WidgetA).

    Deliberately NO fuzzy matching: in SKU space a one-character difference is a different product
    (WidgetC is not WidgetA), so a near-miss must surface as 'unknown item', not be silently corrected.
    """
    n = _norm(name)
    for sku in catalog:
        if _norm(sku) == n:
            return sku
    return None


def match_vendor(name: Optional[str], vendors: list[dict]) -> tuple[Optional[dict], str]:
    """Returns (vendor_record, how) where how is exact | alias | fuzzy | none. Fuzzy is fine for names (typos)."""
    if not name:
        return None, "none"
    # "QuickShip Distributors (formerly FastShip Ltd.)" -> try the main name, then the name in brackets as a former name
    paren = re.search(r"\(([^)]*)\)", name)
    if paren:
        main = name[: paren.start()].strip()
        rec, how = match_vendor(main, vendors)
        if rec:
            return rec, how
        former = re.sub(r"(?i)^\s*(formerly|fka|f/k/a|previously)\s+", "", paren.group(1))
        rec, how = match_vendor(former, vendors)
        if rec:
            return rec, "alias" if how in ("exact", "alias") else how
    n = _norm(name)
    for v in vendors:
        if _norm(v["name"]) == n:
            return v, "exact"
        if any(_norm(a) == n for a in (v.get("aliases") or "").split("|") if a):
            return v, "alias"
    best = max(vendors, key=lambda v: difflib.SequenceMatcher(None, _norm(v["name"]), n).ratio(), default=None)
    if best and difflib.SequenceMatcher(None, _norm(best["name"]), n).ratio() >= 0.88:
        return best, "fuzzy"
    return None, "none"
