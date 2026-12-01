"""Validation agent.

Two layers:
1. Deterministic controls (`Validator`). These are the only checks allowed to raise blocking ERRORs:
   money and stock decisions must be reproducible and explainable to an auditor.
2. The Grok validator agent (see roles.py) reads the control results, investigates with tools what controls
   can't see (odd addresses, implausible notes, vendor history), adds WARNING/INFO findings and chooses the hand-off.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

from pydantic import BaseModel, Field

from ..catalog import match_sku, match_vendor
from ..config import SETTINGS, Policy
from ..db import Repository
from ..llm import LLM, Tool
from ..logging_utils import get_logger
from ..models import ExtractionResult, Finding, Invoice, Severity

log = get_logger("validation")
E, W, I = Severity.ERROR, Severity.WARNING, Severity.INFO

URGENCY = re.compile(r"(?i)\b(urgent|immediately|asap|avoid penalt|final notice|wire transfer|gift card|bank details (have )?changed|act now)\b")


def _money(x: Optional[float]) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


def _same_vendor(a: Optional[str], b: Optional[str]) -> bool:
    """Missing names count as the same vendor, so an unidentifiable invoice is never netted or cleared against someone else's."""
    if not a or not b:
        return True
    n = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    return n(a) == n(b)


class ValidationContext(BaseModel):
    """Facts computed during validation that later agents need."""
    total_usd: Optional[float] = None
    amount_due_usd: Optional[float] = None
    fx_rate: float = 1.0
    vendor_record: Optional[dict] = None
    previously_paid_usd: float = 0.0
    fraud_signals: list[str] = Field(default_factory=list)


class Validator:
    """Deterministic rule checks. Each check is a pure function of (invoice, master data)."""

    def __init__(self, repo: Repository, policy: Policy = SETTINGS.policy):
        self.repo, self.p = repo, policy

    def run(self, ex: ExtractionResult, raw_text: str) -> tuple[list[Finding], ValidationContext]:
        inv = ex.invoice
        ctx = ValidationContext()
        findings: list[Finding] = []
        for check in (self.check_completeness, self.check_integrity, self.check_arithmetic, self.check_currency,
                      self.check_inventory, self.check_pricing, self.check_vendor, self.check_dates):
            findings += check(inv, ctx)
        findings += self.check_duplicates(inv, ex.content_hash, ctx)
        disagreements = [c for c in ex.corrections if c.startswith("cross-check")]
        if disagreements:
            findings.append(Finding(code="extraction_disagreement", severity=W, check="extraction",
                                    message="Independent readings of the document disagree: " + "; ".join(disagreements)[:300]))
        findings += self.check_fraud_signals(inv, raw_text, findings, ctx)
        if ctx.amount_due_usd is None:
            ctx.amount_due_usd = ctx.total_usd
        return findings, ctx

    # -- checks -----------------------------------------------------------------------------------
    def check_completeness(self, inv: Invoice, ctx) -> list[Finding]:
        f = []
        if not inv.vendor:
            f.append(Finding(code="missing_vendor", severity=E, check="completeness", message="Vendor name is missing; cannot identify payee."))
        if not inv.invoice_number:
            f.append(Finding(code="missing_invoice_number", severity=E, check="completeness", message="Invoice number is missing."))
        if inv.total is None:
            f.append(Finding(code="missing_total", severity=E, check="completeness", message="No invoice total found."))
        if not inv.line_items:
            f.append(Finding(code="no_line_items", severity=E, check="completeness", message="No line items found."))
        if inv.due_date is None:
            if inv.due_date_raw:
                f.append(Finding(code="invalid_due_date", severity=E, check="completeness", message=f"Due date '{inv.due_date_raw}' is not a real date."))
            else:
                f.append(Finding(code="missing_due_date", severity=W, check="completeness", message="Due date is missing."))
        return f

    def check_integrity(self, inv: Invoice, ctx) -> list[Finding]:
        f = []
        for li in inv.line_items:
            if li.quantity <= 0:
                f.append(Finding(code="non_positive_quantity", severity=E, check="integrity", message=f"{li.item}: quantity {li.quantity:g} is not positive."))
            elif li.quantity != int(li.quantity):
                f.append(Finding(code="fractional_quantity", severity=W, check="integrity", message=f"{li.item}: fractional quantity {li.quantity}."))
            if li.unit_price is not None and li.unit_price < 0:
                f.append(Finding(code="negative_price", severity=E, check="integrity", message=f"{li.item}: negative unit price."))
        if inv.total is not None and inv.total <= 0:
            f.append(Finding(code="non_positive_total", severity=E, check="integrity", message=f"Total {_money(inv.total)} is not payable."))
        return f

    def check_arithmetic(self, inv: Invoice, ctx) -> list[Finding]:
        f, tol = [], self.p.money_tolerance
        for li in inv.line_items:
            if li.unit_price is not None and li.amount is not None and abs(li.quantity * li.unit_price - li.amount) > tol:
                f.append(Finding(code="line_math", severity=E, check="arithmetic",
                                 message=f"{li.item}: {li.quantity:g} x {_money(li.unit_price)} = {_money(li.quantity * li.unit_price)}, invoice says {_money(li.amount)}."))
        lines = sum(li.amount if li.amount is not None else li.quantity * (li.unit_price or 0) for li in inv.line_items)
        if inv.subtotal is not None and abs(lines - inv.subtotal) > tol:
            f.append(Finding(code="subtotal_mismatch", severity=E, check="arithmetic",
                             message=f"Line items sum to {_money(lines)} but subtotal says {_money(inv.subtotal)}."))
        if inv.tax_rate is not None and inv.tax is not None:
            base = inv.subtotal if inv.subtotal is not None else lines
            expected_tax = round(base * inv.tax_rate, 2)
            if abs(expected_tax - inv.tax) > max(tol, 0.01):
                f.append(Finding(code="tax_mismatch", severity=E, check="arithmetic",
                                 message=f"Tax printed as {inv.tax_rate:.2%} of {_money(base)} = {_money(expected_tax)}, but invoice charges {_money(inv.tax)}."))
        if inv.total is not None:
            base = inv.subtotal if inv.subtotal is not None else lines
            expected = base + (inv.tax or 0) + (inv.shipping or 0)
            if abs(expected - inv.total) > tol:
                f.append(Finding(code="total_mismatch", severity=E, check="arithmetic",
                                 message=f"Subtotal + tax + shipping = {_money(expected)} but total says {_money(inv.total)} (off by {_money(abs(expected - inv.total))})."))
        return f

    def check_currency(self, inv: Invoice, ctx: ValidationContext) -> list[Finding]:
        cur = (inv.currency or "USD").upper()
        rate = self.p.fx_to_usd.get(cur)
        if rate is None:
            ctx.total_usd = None
            return [Finding(code="unsupported_currency", severity=E, check="currency", message=f"No FX rate for {cur}.")]
        ctx.fx_rate = rate
        ctx.total_usd = round(inv.total * rate, 2) if inv.total is not None else None
        if cur != "USD":
            return [Finding(code="foreign_currency", severity=W, check="currency",
                            message=f"Billed in {cur}; {_money(inv.total).replace('$', '')} {cur} ≈ {_money(ctx.total_usd)} at mock rate {rate}. Treasury must confirm the rate.")]
        return []

    def check_inventory(self, inv: Invoice, ctx) -> list[Finding]:
        f = []
        catalog = self.repo.catalog()
        qty: dict[str, float] = defaultdict(float)
        lines: dict[str, int] = defaultdict(int)
        for li in inv.line_items:
            li.sku = match_sku(li.item, catalog)
            if li.sku is None:
                f.append(Finding(code="unknown_item", severity=E, check="inventory", message=f"'{li.item}' is not in the inventory catalog."))
                continue
            if li.quantity > 0:
                qty[li.sku] += li.quantity
                lines[li.sku] += 1
        for sku, q in qty.items():
            stock = catalog[sku]["stock"]
            spread = f" across {lines[sku]} lines" if lines[sku] > 1 else ""
            if stock == 0:
                f.append(Finding(code="zero_stock_item", severity=E, check="inventory",
                                 message=f"{sku} has 0 units in inventory but {q:g} billed. Item is inactive or fictitious."))
            elif q > stock:
                f.append(Finding(code="exceeds_stock", severity=E, check="inventory",
                                 message=f"{sku}: {q:g} billed{spread} but only {stock} in stock."))
            elif lines[sku] > 1:
                f.append(Finding(code="split_lines", severity=I, check="inventory", message=f"{sku} billed{spread} ({q:g} total, within stock of {stock})."))
        return f

    def check_pricing(self, inv: Invoice, ctx: ValidationContext) -> list[Finding]:
        f = []
        catalog = self.repo.catalog()
        for li in inv.line_items:
            if li.note and re.search(r"(?i)\b(sample|replacement|warranty|free)\b", li.note) and (li.unit_price or 0) > 0:
                f.append(Finding(code="charged_for_free_goods", severity=W, check="pricing",
                                 message=f"{li.item} marked '{li.note}' but charged {_money(li.unit_price)}/unit. These are normally free."))
            ref = catalog.get(li.sku or "", {}).get("unit_price")
            if not ref or li.unit_price is None:
                continue
            usd = li.unit_price * ctx.fx_rate
            delta = (usd - ref) / ref
            if delta > self.p.price_variance_warn:
                f.append(Finding(code="price_above_catalog", severity=W, check="pricing",
                                 message=f"{li.item}{' (' + li.note + ')' if li.note else ''}: {_money(usd)} vs catalog {_money(ref)} (+{delta:.0%})."))
            elif delta < -self.p.price_variance_warn:
                f.append(Finding(code="price_below_catalog", severity=I, check="pricing",
                                 message=f"{li.item}: {_money(usd)} vs catalog {_money(ref)} ({delta:.0%})."))
        return f

    def check_vendor(self, inv: Invoice, ctx: ValidationContext) -> list[Finding]:
        if not inv.vendor:
            return []
        rec, how = match_vendor(inv.vendor, self.repo.vendors())
        ctx.vendor_record = rec
        if rec is None:
            return [Finding(code="unknown_vendor", severity=W, check="vendor", message=f"'{inv.vendor}' is not in the approved vendor master.")]
        f = []
        if how == "fuzzy":
            f.append(Finding(code="vendor_name_variant", severity=I, check="vendor", message=f"'{inv.vendor}' matched to approved vendor '{rec['name']}'."))
        if how == "alias":
            f.append(Finding(code="vendor_alias", severity=I, check="vendor", message=f"'{inv.vendor}' is a known former name of '{rec['name']}'."))
        if inv.vendor_address and rec.get("address") and re.sub(r"\W", "", inv.vendor_address.lower()) != re.sub(r"\W", "", rec["address"].lower()):
            f.append(Finding(code="remit_address_changed", severity=W, check="vendor",
                             message=f"Invoice address '{inv.vendor_address}' differs from vendor master '{rec['address']}'. Verify by phone before paying."))
        return f

    def check_dates(self, inv: Invoice, ctx) -> list[Finding]:
        f = []
        if inv.invoice_date and inv.due_date:
            days = (inv.due_date - inv.invoice_date).days
            if days < 0:
                f.append(Finding(code="due_before_issue", severity=W, check="dates", message=f"Due date {inv.due_date} is before invoice date {inv.invoice_date}."))
            elif days <= self.p.short_terms_days:
                f.append(Finding(code="short_payment_window", severity=W, check="dates",
                                 message=f"Payment due {days} day(s) after issue ({inv.invoice_date} → {inv.due_date})."))
            m = re.search(r"(?i)net\s*(\d+)", inv.payment_terms or "")
            if m and abs(days - int(m.group(1))) > 3:
                f.append(Finding(code="terms_mismatch", severity=I, check="dates",
                                 message=f"Terms say {inv.payment_terms} but due date is {days} days after issue."))
        return f

    def check_duplicates(self, inv: Invoice, chash: str, ctx: ValidationContext) -> list[Finding]:
        same = self.repo.find_by_hash(chash)
        if same:
            prev = same[0]
            return [Finding(code="duplicate_invoice", severity=E, check="duplicates",
                            message=f"Duplicate of {prev['invoice_number']} already processed from {prev['source_file']} ({prev['decision']}, paid {_money(prev['paid_usd'])}).")]
        prior = self.repo.find_invoices(inv.invoice_number) if inv.invoice_number else []
        # Invoice numbers are only unique per vendor: a revision is netted, and reuse is flagged, against the SAME vendor's history.
        payee = (ctx.vendor_record or {}).get("name") or inv.vendor
        others = [p for p in prior if not _same_vendor(p.get("vendor"), payee)]
        prior = [p for p in prior if _same_vendor(p.get("vendor"), payee)]
        if not prior:
            return [Finding(code="invoice_number_other_vendor", severity=I, check="duplicates",
                            message=f"{inv.invoice_number} was also used by {', '.join(sorted({o['vendor'] for o in others}))}; treated as unrelated.")] if others else []
        paid = sum(p["paid_usd"] or 0 for p in prior)
        ctx.previously_paid_usd = paid
        if inv.revision:
            if ctx.total_usd is not None:
                ctx.amount_due_usd = round(ctx.total_usd - paid, 2)
            return [Finding(code="revision_of_processed", severity=W, check="duplicates",
                            message=f"Revision {inv.revision} of {inv.invoice_number}; {_money(paid)} already paid on the original. Only the difference {_money(ctx.amount_due_usd)} is payable.")]
        return [Finding(code="invoice_number_reused", severity=E, check="duplicates",
                        message=f"{inv.invoice_number} was already processed with different content and this copy is not marked as a revision.")]

    def check_fraud_signals(self, inv: Invoice, raw: str, findings: list[Finding], ctx: ValidationContext) -> list[Finding]:
        codes = {f.code for f in findings}
        signals = []
        hit = URGENCY.findall(raw or "")
        if hit:
            signals.append(f"pressure language ({', '.join(sorted({h[0].lower() for h in hit}))})")
        if re.search(r"(?i)immediate|upon receipt", inv.payment_terms or ""):
            signals.append(f"immediate payment terms ('{inv.payment_terms}')")
        if codes & {"invalid_due_date", "due_before_issue", "short_payment_window"}:
            signals.append("abnormal due date")
        if "unknown_vendor" in codes:
            signals.append("vendor not in master")
        if codes & {"zero_stock_item", "unknown_item"}:
            signals.append("billed for goods we don't stock")
        if "vendor_name_variant" in codes:
            signals.append("vendor name only approximately matches the master (possible lookalike vendor)")
        if "remit_address_changed" in codes:
            signals.append("remit address changed")
        total = ctx.total_usd or 0
        for threshold in (self.p.scrutiny_threshold,):
            if threshold * (1 - self.p.near_threshold_band) <= total < threshold:
                signals.append(f"amount {_money(total)} sits just under the {_money(threshold)} approval threshold")
        ctx.fraud_signals = signals
        if not signals:
            return []
        sev = W if len(signals) >= 2 else I  # one weak signal is context; several together is a pattern
        return [Finding(code="fraud_signals", severity=sev, check="fraud",
                        message=f"{len(signals)} risk signal(s): " + "; ".join(signals) + ".")]


# -------------------------------------------------------------------------------------------------
# LLM risk analyst
# -------------------------------------------------------------------------------------------------
class AnalystFinding(BaseModel):
    code: str = Field(description="snake_case identifier")
    severity: str = Field(description="'warning' or 'info' only")
    message: str


class AnalystOutput(BaseModel):
    additional_findings: list[AnalystFinding] = Field(default_factory=list)
    summary: str = Field(description="2-3 sentence plain-English assessment for the approver")


ANALYST_SYSTEM = """You are the Validation Risk Analyst in Acme Corp's accounts-payable team.
Deterministic checks have already run (inventory, arithmetic, duplicates, dates, vendor master). Do NOT repeat them.
Your job: look for what rules miss. Examples: an address that DIFFERS from the vendor master and looks like a landmark or
residential/fictional address, notes that contradict the line items, unusual product mixes, mismatched sender domains,
signs the document was altered.
Master data is the source of truth: a vendor on the approved master whose invoice address matches the address on file is
verified by AP. Do not raise findings about that address however it looks. An invoice that prints NO address is normal and
not a risk: payment goes to the address on file. Only a printed address that DIFFERS from the one on file (or a printed address
for a vendor with none on file) is a remit-address concern. Use tools to check vendor history or catalog data when it helps. Be concise and factual; if nothing extra,
return no findings. Never raise a duplicate/already-paid finding from memory or wiki: that is the ledger control's job.
Source-of-truth order: the system of record (ledger, vendor master, inventory, and the deterministic control results computed from
them) overrides memory and the wiki. Memory and wiki notes describe earlier runs and may be stale or wrong. Whether an invoice is a
duplicate or already paid is decided ONLY by the ledger control (duplicate_invoice / revision_of_processed findings), never by memory."""


class ValidationAgent:
    name = "validation"

    def __init__(self, repo: Repository, llm: LLM, policy: Policy = SETTINGS.policy):
        self.repo, self.llm, self.rules = repo, llm, Validator(repo, policy)

    def tools(self) -> list[Tool]:
        return [
            Tool("lookup_inventory_item", "Get stock level, catalog unit price and category for an item SKU.",
                 {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]},
                 lambda item: self.repo.get_item(item) or {"found": False}),
            Tool("get_vendor_master", "Get the approved vendor master list (names, addresses on file, former names).",
                 {"type": "object", "properties": {}}, lambda: self.repo.vendors()),
            Tool("get_vendor_history", "Get previously processed invoices for a vendor name.",
                 {"type": "object", "properties": {"vendor": {"type": "string"}}, "required": ["vendor"]},
                 lambda vendor: self.repo.vendor_history(vendor)),
        ]

    @staticmethod
    def _rule_summary(findings: list[Finding], ctx: ValidationContext) -> str:
        errs = [f for f in findings if f.severity == E]
        warns = [f for f in findings if f.severity == W]
        if not errs and not warns:
            return "All checks passed: items in stock, arithmetic reconciles, vendor approved, no duplicates."
        bits = []
        if errs:
            bits.append(f"{len(errs)} blocking issue(s) [{', '.join(sorted({f.code for f in errs}))}]")
        if warns:
            bits.append(f"{len(warns)} warning(s) [{', '.join(sorted({f.code for f in warns}))}]")
        return "Rule checks: " + "; ".join(bits) + "."
