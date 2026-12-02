"""Ingestion agent: document -> validated `Invoice`.

Grok reads every document against a JSON-schema contract; deterministic parsers produce a reference copy to cross-check.
Self-correction: the extraction is reconciled (qty x price = line, lines = subtotal, subtotal + tax + shipping = total).
If it doesn't reconcile, the model is shown the discrepancies and asked to re-read the document; if the document
itself is wrong the model must keep the printed numbers (validation will flag them, we never "fix" a vendor's math).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from invoice_agents.domain.catalog import _norm
from invoice_agents.llm import LLM, LLMUnavailable
from invoice_agents.core.observability import get_logger
from invoice_agents.domain.models import ExtractionResult, Invoice
from invoice_agents.documents.parsers import STRUCTURED, fix_ocr, heuristic_parse_text, parse_structured, read_text, render_pdf_pages

log = get_logger("ingestion")

SYSTEM = """You are the Ingestion Agent in Acme Corp's accounts-payable pipeline.
Extract invoice data from messy documents (scans with OCR errors, e-mails, free text) into the JSON schema.
Rules:
- Copy values exactly as printed. Never invent data; use null when a field is absent.
- vendor is the company BILLING Acme (the seller), never "Acme Corp" / the bill-to party. Correct obvious OCR letter/digit swaps in numbers (2O26 -> 2026).
- Dates must be ISO YYYY-MM-DD. If a due date is not a real date (e.g. "yesterday", "ASAP"), set due_date null and put the text in due_date_raw.
- One line_items entry per printed line. Keep duplicate products as separate lines. Put qualifiers like "(rush order)", "Sample", "Volume discount" in note, and strip them from item.
- invoice_number as printed but normalized to the form INV-<digits>.
- tax, shipping, subtotal, total are the printed amounts. currency is an ISO code (USD if not stated).
- If the document's own arithmetic is wrong, KEEP the printed numbers; downstream validation reports the error."""


def reconcile(inv: Invoice, tol: float = 0.01) -> list[str]:
    issues = []
    for li in inv.line_items:
        if li.unit_price is not None and li.amount is not None and abs(li.quantity * li.unit_price - li.amount) > tol:
            issues.append(f"line '{li.item}': {li.quantity} x {li.unit_price} != {li.amount}")
    line_sum = sum((li.amount if li.amount is not None else li.quantity * (li.unit_price or 0)) for li in inv.line_items)
    if inv.subtotal is not None and abs(line_sum - inv.subtotal) > tol:
        issues.append(f"sum of lines {line_sum:.2f} != subtotal {inv.subtotal:.2f}")
    if inv.total is not None:
        base = inv.subtotal if inv.subtotal is not None else line_sum
        expected = base + (inv.tax or 0) + (inv.shipping or 0)
        if abs(expected - inv.total) > tol:
            issues.append(f"subtotal+tax+shipping {expected:.2f} != total {inv.total:.2f}")
    if not inv.line_items:
        issues.append("no line items extracted")
    if inv.total is None:
        issues.append("no total extracted")
    return issues


def content_hash(inv: Invoice) -> str:
    """Format-independent fingerprint: the same invoice as .txt and .pdf hashes identically.
    Vendor spelling is deliberately excluded (OCR/vision can disagree on it); number + total + lines identify the bill."""
    key = {
        "n": inv.invoice_number, "t": round(inv.total or 0, 2),
        "i": sorted((_norm(li.item), li.quantity, round(li.unit_price or 0, 2)) for li in inv.line_items),
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16]


class IngestionAgent:
    name = "ingestion"

    def __init__(self, llm: LLM):
        self.llm = llm

    def run(self, path: Path, context: str = "", hint: str = "") -> tuple[ExtractionResult, str]:
        """Grok reads every document. Code parsers only produce a reference copy to cross-check against.

        context: directive + memory block; hint: a colleague's note when the baton was handed back.
        """
        if not self.llm.available:
            raise LLMUnavailable("Intake needs an LLM: add an xAI or Anthropic API key in Settings")
        ext = path.suffix.lower().lstrip(".")
        raw = read_text(path)
        try:   # deterministic reference extraction (a tool, never the answer)
            reference = parse_structured(path) if path.suffix.lower() in STRUCTURED else heuristic_parse_text(raw)
        except Exception:
            reference = None
        user = f"{context}\n\nDocument ({ext}):\n<<<\n{fix_ocr(raw)}\n>>>" if context else f"Document ({ext}):\n<<<\n{fix_ocr(raw)}\n>>>"
        if hint:
            user += f"\n\nA colleague handed this back to you with a note. Re-read with it in mind:\n{hint}"
        notes: list[str] = []
        images: list[str] = []
        if path.suffix.lower() == ".pdf":   # PDFs: Grok sees the rendered pages as well as the text layer
            try:
                images = render_pdf_pages(path)
            except Exception as exc:
                notes.append(f"could not render PDF pages ({exc}); text layer only")
            if not raw.strip():
                notes.append("PDF has no text layer (scan): extracted from page images only")
            user += ("\n\nThe rendered page image(s) are attached. Treat the image as the source of truth where the text layer is garbled, "
                     "but still copy names exactly as printed (do not correct the vendor's spelling).") if images else ""
        inv = self.llm.structured(agent=self.name, system=SYSTEM, user=user, schema=Invoice, images=images or None)
        attempts = 1
        for _ in range(2):  # self-correction rounds
            issues = reconcile(inv)
            if not issues:
                break
            attempts += 1
            notes.append(f"self-check round {attempts - 1}: {'; '.join(issues)}")
            log.info("extraction_self_correct", issues=issues)
            inv = self.llm.structured(
                agent=self.name, system=SYSTEM, schema=Invoice, images=images or None,
                user=f"{user}\n\nYour previous extraction:\n{inv.model_dump_json()}\n\nIt does not reconcile: {issues}.\n"
                     "Re-read the document carefully. Fix any extraction mistakes. If the DOCUMENT itself is inconsistent, keep the printed values.",
            )
        if reference is not None:
            if path.suffix.lower() in STRUCTURED:
                inv, overrides = self._prefer_parser(inv, reference)   # exact parser wins on structured files
                notes += overrides
            else:
                notes += self._cross_check(inv, reference)
        return self._finish(inv, "llm+vision" if images else "llm", ext, attempts, notes), raw

    @staticmethod
    def _prefer_parser(llm_inv: Invoice, parsed: Invoice) -> tuple[Invoice, list[str]]:
        """JSON/CSV/XML have an exact parse. If the LLM disagrees on any money- or identity-bearing field, the parser
        wins and the disagreement is recorded (an LLM must never invent a payee or 'fix' a vendor's numbers)."""
        notes = []
        for field in ("vendor", "invoice_number", "subtotal", "tax", "tax_rate", "shipping", "total", "currency", "due_date", "revision"):
            a, b = getattr(llm_inv, field), getattr(parsed, field)
            if (a or None) != (b or None):
                notes.append(f"parser override: {field} LLM={a!r} parser={b!r}")
        llm_lines = sorted((_norm(li.item), li.quantity, li.unit_price) for li in llm_inv.line_items)
        ref_lines = sorted((_norm(li.item), li.quantity, li.unit_price) for li in parsed.line_items)
        if llm_lines != ref_lines:
            notes.append("parser override: line items")
        if not notes:
            return llm_inv, []
        return parsed.model_copy(update={"vendor_address": parsed.vendor_address or llm_inv.vendor_address,
                                         "notes": parsed.notes or llm_inv.notes}), notes

    @staticmethod
    def _cross_check(llm_inv: Invoice, rule_inv: Invoice) -> list[str]:
        """Two independent extractors; disagreement is a cheap signal that a human should look."""
        out = []
        if rule_inv.total is not None and llm_inv.total is not None and abs(rule_inv.total - llm_inv.total) > 0.01:
            out.append(f"cross-check: Grok read total {llm_inv.total}, parser read {rule_inv.total}")
        if rule_inv.line_items and len(rule_inv.line_items) != len(llm_inv.line_items):
            out.append(f"cross-check: Grok found {len(llm_inv.line_items)} lines, parser found {len(rule_inv.line_items)}")
        if rule_inv.invoice_number and llm_inv.invoice_number and rule_inv.invoice_number != llm_inv.invoice_number:
            out.append(f"cross-check: invoice number {llm_inv.invoice_number} vs parser {rule_inv.invoice_number}")
        return out

    @staticmethod
    def _finish(inv: Invoice, method: str, ext: str, attempts: int, notes: list[str]) -> ExtractionResult:
        return ExtractionResult(invoice=inv, method=method, source_format=ext, attempts=attempts, corrections=notes, content_hash=content_hash(inv))
