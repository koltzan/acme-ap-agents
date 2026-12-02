"""Typed contracts passed between agents. Every hand-off is a validated pydantic model, never a loose dict."""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    item: str = Field(description="Product name exactly as written on the invoice")
    quantity: float = Field(description="Quantity billed; may be negative if the invoice says so")
    unit_price: Optional[float] = Field(default=None, description="Price per unit")
    amount: Optional[float] = Field(default=None, description="Line total as stated on the invoice")
    note: Optional[str] = Field(default=None, description="Any qualifier such as 'rush order', 'sample', 'discount'")
    sku: Optional[str] = Field(default=None, description="Catalog SKU after normalization (set by the system, not the extractor)")


class Invoice(BaseModel):
    invoice_number: Optional[str] = None
    vendor: Optional[str] = None
    vendor_address: Optional[str] = None
    vendor_email: Optional[str] = None
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    due_date_raw: Optional[str] = Field(default=None, description="Due date text as written, kept when it cannot be parsed (e.g. 'yesterday')")
    currency: str = "USD"
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    tax_rate: Optional[float] = Field(default=None, description="Tax rate as a fraction when the invoice prints one, e.g. 'Tax (5%)' -> 0.05")
    shipping: Optional[float] = None
    total: Optional[float] = None
    payment_terms: Optional[str] = None
    notes: Optional[str] = None
    revision: Optional[str] = None


class Severity(str, Enum):
    ERROR = "error"      # blocks payment
    WARNING = "warning"  # requires scrutiny / human eyes
    INFO = "info"


class Finding(BaseModel):
    code: str
    severity: Severity
    message: str
    check: str


class Decision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"   # held for a human; nothing paid


class ExtractionResult(BaseModel):
    invoice: Invoice
    method: str                       # structured | llm | heuristic
    source_format: str
    attempts: int = 1
    corrections: list[str] = Field(default_factory=list)
    content_hash: str = ""


class ValidationReport(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    total_usd: Optional[float] = None
    fraud_score: int = 0
    summary: str = ""

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.ERROR]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.WARNING]


class CritiqueRound(BaseModel):
    round: int
    proposal: Decision
    reasoning: str
    critic_agrees: bool
    critique: str


class ApprovalResult(BaseModel):
    decision: Decision
    reasoning: str
    policy_ceiling: Decision            # most permissive outcome the hard rules allow
    policy_reasons: list[str] = Field(default_factory=list)
    rounds: list[CritiqueRound] = Field(default_factory=list)
    overridden_by_policy: bool = False


class PaymentResult(BaseModel):
    status: str                         # paid | not_paid
    amount_usd: Optional[float] = None
    reference: Optional[str] = None
    message: str = ""
