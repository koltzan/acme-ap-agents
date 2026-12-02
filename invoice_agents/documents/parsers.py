"""Document loaders and deterministic parsers.

Structured formats (JSON / CSV / XML) are parsed with code: it's exact, free and instant. Free text
(TXT, PDF, e-mail) goes to the LLM extractor, with `heuristic_parse_text` as the offline fallback.
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from typing import Optional

from dateutil import parser as dateparser

from invoice_agents.domain.models import Invoice, LineItem

STRUCTURED = {".json", ".csv", ".xml"}
TEXT = {".txt", ".pdf", ".eml", ".md"}
MONEY = r"-?[\d,]+(?:\.\d+)?"


# ---------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------
def fix_ocr(text: str) -> str:
    """Repair classic OCR confusions inside numbers: 2O26 -> 2026, $3,500.O0 -> $3,500.00, 1l0 -> 110."""
    text = re.sub(r"(?<=[\d.,$])[Oo](?=[\d.,]|\b)", "0", text)
    text = re.sub(r"(?<=\d)[Oo]", "0", text)
    text = re.sub(r"(?<=\d)[lI](?=\d)", "1", text)
    return text


def to_money(value) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = fix_ocr(str(value)).replace("$", "").replace("€", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def to_date(value) -> tuple[Optional[date], Optional[str]]:
    """Returns (parsed_date, raw_if_unparseable)."""
    if value is None or str(value).strip() == "":
        return None, None
    raw = fix_ocr(str(value).strip())
    try:
        return dateparser.parse(raw, fuzzy=False, dayfirst=False).date(), None
    except (ValueError, OverflowError):
        return None, raw


def normalize_invoice_number(value) -> Optional[str]:
    if value is None:
        return None
    m = re.search(r"(\d{3,})", str(value))
    return f"INV-{m.group(1)}" if m else (str(value).strip() or None)


def pct_in(text) -> Optional[float]:
    """'Tax (6%)' -> 0.06; None when no percentage is printed."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", str(text or ""))
    return round(float(m.group(1)) / 100, 6) if m else None


def to_rate(value) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, str) and "%" in value:
        return pct_in(value)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 100 if v > 1 else v


def _f(v):
    return None if v in (None, "") else v


# ---------------------------------------------------------------------------------------------------
# loaders
# ---------------------------------------------------------------------------------------------------
def read_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    return path.read_text(encoding="utf-8", errors="replace")


def render_pdf_pages(path: Path, max_pages: int = 3, scale: float = 1.6) -> list[str]:
    """Rasterise the first pages of a PDF to base64 PNGs for vision models (handles scans with no text layer)."""
    import base64
    import io

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    out = []
    for i in range(min(len(pdf), max_pages)):
        buf = io.BytesIO()
        pdf[i].render(scale=scale).to_pil().save(buf, format="PNG")
        out.append(base64.b64encode(buf.getvalue()).decode())
    return out


def parse_structured(path: Path) -> Invoice:
    ext = path.suffix.lower()
    raw = path.read_text(encoding="utf-8")
    if ext == ".json":
        return _from_json(json.loads(raw))
    if ext == ".xml":
        return _from_xml(raw)
    if ext == ".csv":
        return _from_csv(raw)
    raise ValueError(f"not a structured format: {ext}")


def _from_json(d: dict) -> Invoice:
    vendor = d.get("vendor")
    vname, vaddr = (vendor.get("name"), vendor.get("address")) if isinstance(vendor, dict) else (vendor, None)
    inv_date, _ = to_date(d.get("date") or d.get("invoice_date"))
    due, due_raw = to_date(d.get("due_date"))
    items = [
        LineItem(item=str(li.get("item") or li.get("name") or "").strip(), quantity=float(li.get("quantity", 0)),
                 unit_price=to_money(li.get("unit_price")), amount=to_money(li.get("amount")), note=_f(li.get("note")))
        for li in d.get("line_items") or d.get("items") or []
    ]
    return Invoice(
        invoice_number=normalize_invoice_number(d.get("invoice_number")), vendor=_f(vname), vendor_address=_f(vaddr),
        invoice_date=inv_date, due_date=due, due_date_raw=due_raw, currency=d.get("currency") or "USD", line_items=items,
        subtotal=to_money(d.get("subtotal")), tax=to_money(d.get("tax_amount", d.get("tax"))), tax_rate=to_rate(d.get("tax_rate")), shipping=to_money(d.get("shipping")),
        total=to_money(d.get("total")), payment_terms=_f(d.get("payment_terms")), notes=_f(d.get("notes")), revision=_f(d.get("revision")),
    )


def _from_xml(raw: str) -> Invoice:
    root = ET.fromstring(raw)
    g = lambda p: (root.findtext(p) or "").strip() or None  # noqa: E731
    inv_date, _ = to_date(g("header/date"))
    due, due_raw = to_date(g("header/due_date"))
    items = [
        LineItem(item=(it.findtext("name") or "").strip(), quantity=float(it.findtext("quantity") or 0),
                 unit_price=to_money(it.findtext("unit_price")), amount=to_money(it.findtext("amount")))
        for it in root.findall("line_items/item")
    ]
    return Invoice(
        invoice_number=normalize_invoice_number(g("header/invoice_number")), vendor=g("header/vendor"), invoice_date=inv_date,
        due_date=due, due_date_raw=due_raw, currency=g("header/currency") or "USD", line_items=items,
        subtotal=to_money(g("totals/subtotal")), tax=to_money(g("totals/tax_amount")), tax_rate=to_rate(g("totals/tax_rate")), total=to_money(g("totals/total")),
        payment_terms=g("payment_terms"),
    )


def _from_csv(raw: str) -> Invoice:
    rows = [r for r in csv.reader(io.StringIO(raw)) if any(c.strip() for c in r)]
    header = [h.strip().lower() for h in rows[0]]
    if header[:2] == ["field", "value"]:
        return _from_kv_csv(rows[1:])
    return _from_table_csv(header, rows[1:])


def _from_kv_csv(rows: list[list[str]]) -> Invoice:
    fields: dict[str, str] = {}
    items: list[dict] = []
    for key, value, *_ in rows:
        key = key.strip().lower()
        if key == "item":
            items.append({"item": value.strip()})
        elif key in ("quantity", "unit_price", "amount", "note") and items:
            items[-1][key] = value
        else:
            fields[key] = value
    inv_date, _ = to_date(fields.get("date"))
    due, due_raw = to_date(fields.get("due_date"))
    return Invoice(
        invoice_number=normalize_invoice_number(fields.get("invoice_number")), vendor=_f(fields.get("vendor")),
        invoice_date=inv_date, due_date=due, due_date_raw=due_raw, currency=fields.get("currency", "USD"),
        line_items=[LineItem(item=i["item"], quantity=float(i.get("quantity", 0)), unit_price=to_money(i.get("unit_price")),
                             amount=to_money(i.get("amount"))) for i in items],
        subtotal=to_money(fields.get("subtotal")), tax=to_money(fields.get("tax")), total=to_money(fields.get("total")),
        payment_terms=_f(fields.get("payment_terms")),
    )


def _from_table_csv(header: list[str], rows: list[list[str]]) -> Invoice:
    col = {name: i for i, name in enumerate(header)}
    def get(r, *names):
        for n in names:
            if n in col and col[n] < len(r) and r[col[n]].strip():
                return r[col[n]].strip()
        return None
    inv: dict = {}
    items: list[LineItem] = []
    totals: dict[str, Optional[float]] = {}
    for r in rows:
        if get(r, "item"):
            inv.setdefault("number", get(r, "invoice number", "invoice_number"))
            inv.setdefault("vendor", get(r, "vendor"))
            inv.setdefault("date", get(r, "date"))
            inv.setdefault("due", get(r, "due date", "due_date"))
            items.append(LineItem(item=get(r, "item"), quantity=float(get(r, "qty", "quantity") or 0),
                                  unit_price=to_money(get(r, "unit price", "unit_price")), amount=to_money(get(r, "line total", "amount"))))
        else:  # footer rows: label in one cell, value in the next
            cells = [c.strip() for c in r]
            for i, c in enumerate(cells[:-1]):
                label = c.lower()
                if label.startswith("subtotal"):
                    totals["subtotal"] = to_money(cells[i + 1])
                elif label.startswith("tax"):
                    totals["tax"] = to_money(cells[i + 1])
                    totals["tax_rate"] = pct_in(label)
                elif label.startswith("total"):
                    totals["total"] = to_money(cells[i + 1])
    inv_date, _ = to_date(inv.get("date"))
    due, due_raw = to_date(inv.get("due"))
    return Invoice(invoice_number=normalize_invoice_number(inv.get("number")), vendor=inv.get("vendor"), invoice_date=inv_date,
                   due_date=due, due_date_raw=due_raw, line_items=items, **totals)


# ---------------------------------------------------------------------------------------------------
# offline fallback for free text
# ---------------------------------------------------------------------------------------------------
_LABEL_END = r"(?=\s+[A-Za-z]+\s*:\s|\s*$)"
_ITEM_INLINE = re.compile(
    r"^\s*[-*•]?\s*(?P<item>[A-Za-z][\w .]*?(?:\s*\([^)]*\))?)\s+(?:qty:?\s*|x\s*)(?P<qty>-?\d+(?:\.\d+)?)\s+"
    r"(?:unit\s*price:?\s*|@\s*)?\$?(?P<price>" + MONEY + r")", re.I)
_ITEM_TABLE = re.compile(
    r"^\s*(?P<item>[A-Za-z][A-Za-z0-9 .]*?(?:\s*\((?P<paren>[^)]*)\))?)\s+(?P<qty>-?\d+(?:\.\d+)?)\s+\$?(?P<price>" + MONEY + r")"
    r"\s+\$?(?P<amount>" + MONEY + r")(?:\s+(?P<note>[A-Za-z].*))?\s*$")
_HEADER_WORDS = {"item", "description", "items", "itms", "qty"}


def heuristic_parse_text(text: str) -> Invoice:
    text = fix_ocr(text)
    lines = text.splitlines()
    out: dict = {"line_items": []}

    m = re.search(r"(?i)\bINV[\s#.:-]*(?:NO[.:]?\s*)?(?:INV[\s#-]*)?(\d{3,})", text) or \
        re.search(r"(?i)\binv(?:oice)?\s*(?:number|no\.?|#)?\s*[:#]\s*(\d{3,})", text)
    out["invoice_number"] = f"INV-{m.group(1)}" if m else None

    for label, key in [(r"vendor|vndr|from|supplier", "vendor"), (r"payment\s*terms|pymnt\s*terms|terms", "payment_terms"), (r"notes?", "notes")]:
        for line in lines:
            mm = re.search(rf"(?i)^\s*(?:{label})\s*:\s*(.+?){_LABEL_END}", line)
            if mm:
                val = mm.group(1).strip()
                if key == "vendor" and "@" in val:
                    out.setdefault("vendor_email", val)
                    continue
                out.setdefault(key, val)
    if "vendor" not in out:
        mm = re.search(r"(?im)^\s*(?:regards|sincerely),?\s*\n(?:.*\n)?\s*(.+)$", text)
        out["vendor"] = mm.group(1).strip() if mm else None

    for mm in re.finditer(rf"(?i)\b(due\s*(?:date|dt)?|date|dt)\s*:\s*(.+?){_LABEL_END}", text, flags=re.M):
        key = "due" if mm.group(1).lower().startswith("due") else "date"
        out.setdefault(key, mm.group(2).strip())

    for line in lines:
        first = line.strip().split(" ")[0].lower() if line.strip() else ""
        if first in _HEADER_WORDS or re.search(r"(?i)total|tax|shipping|subtotal", line):
            continue
        t = _ITEM_TABLE.match(line)
        if t:
            item = t.group("item")
            note = t.group("paren") or t.group("note")
            if t.group("paren"):
                item = item[: item.index("(")].strip()
            out["line_items"].append(LineItem(item=item.strip(), quantity=float(t.group("qty")), unit_price=to_money(t.group("price")),
                                              amount=to_money(t.group("amount")), note=note))
            continue
        i = _ITEM_INLINE.match(line)
        if i:
            out["line_items"].append(LineItem(item=i.group("item").strip(), quantity=float(i.group("qty")), unit_price=to_money(i.group("price"))))

    def money_after(pattern: str) -> Optional[float]:
        hits = re.findall(rf"(?im)(?:{pattern})[^:\n]*:\s*\$?({MONEY})", text)
        return to_money(hits[-1]) if hits else None

    inv_date, _ = to_date(out.get("date"))
    due, due_raw = to_date(out.get("due"))
    return Invoice(
        invoice_number=out["invoice_number"], vendor=out.get("vendor"), vendor_email=out.get("vendor_email"),
        invoice_date=inv_date, due_date=due, due_date_raw=due_raw,
        currency="EUR" if re.search(r"€|\bEUR\b", text) else "USD", line_items=out["line_items"],
        subtotal=money_after(r"sub\s*total"), tax=money_after(r"(?:sales\s+)?\btax\b"), tax_rate=pct_in((re.search(r"(?i)\btax\s*\(([^)]*%)\)", text) or [None, None])[1]),
        shipping=money_after(r"\bshipping\b"),
        total=money_after(r"(?:^|\s)(?:grand\s+)?(?<!sub)total(?:\s+amount)?|^\s*amt\b|amount\s+due"),
        payment_terms=out.get("payment_terms"), notes=out.get("notes"),
    )
