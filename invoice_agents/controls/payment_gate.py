"""The payment gate: treasury pays only if every invariant holds, regardless of what any agent said."""
from __future__ import annotations

from typing import Optional


def payment_gate(*, decision: Optional[str], ceiling: Optional[str], audit_signed: bool, amount_due: Optional[float],
                 blocking_errors: int, already_paid_hash: bool, payee_on_file: bool = True) -> tuple[bool, list[str]]:
    """Returns (ok, reasons it is not ok)."""
    reasons = []
    if not payee_on_file:
        reasons.append("payee is not an approved vendor on file")
    if decision != "approved":
        reasons.append(f"decision is '{decision}'")
    if ceiling != "approved":
        reasons.append(f"policy ceiling is '{ceiling}'")
    if not audit_signed:
        reasons.append("no audit sign-off on the final decision")
    if not amount_due or amount_due <= 0:
        reasons.append("nothing payable")
    if blocking_errors:
        reasons.append(f"{blocking_errors} blocking validation error(s)")
    if already_paid_hash:
        reasons.append("this exact invoice was already paid")
    return not reasons, reasons
