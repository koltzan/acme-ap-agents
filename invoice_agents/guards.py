"""System guardrails: the part of the system that agents and workflow edits cannot change.

Three layers:
1. Save-time graph checks (`check_workflow`): reject any directive graph that could move money without
   intake -> validation -> approval -> audit, or that could strand the baton.
2. Run-time hand-off checks (`check_handoff`): every baton pass must follow an enabled edge, within its
   use budget, the holder's turn budget and the run's hop budget. Violations are redirected, never obeyed.
3. The payment gate (`payment_gate`): treasury pays only if every invariant holds, regardless of what any
   agent said.
"""
from __future__ import annotations

from collections import deque
from typing import Optional

from .workflow import TERMINALS, DirectiveGraph as Workflow

PAYERS_MAY_RECEIVE_FROM = {"auditor", "approver"}


def _reachable(wf: Workflow, start: str, removed: set[str] = frozenset()) -> set[str]:
    seen, q = {start}, deque([start])
    while q:
        n = q.popleft()
        if n in TERMINALS:
            continue
        for e in wf.out_edges(n):
            if e.target not in seen and e.target not in removed:
                seen.add(e.target)
                q.append(e.target)
    return seen


def check_workflow(wf: Workflow) -> tuple[list[str], list[str]]:
    """Returns (errors, warnings). Errors block saving."""
    errors, warnings = [], []
    role = {a.id: a.role for a in wf.nodes}
    by_role = lambda r: {a.id for a in wf.nodes if a.role == r}  # noqa: E731

    if role.get(wf.entry) != "intake":
        errors.append("The baton must start with an Intake agent.")
    for r in ("intake", "validator", "approver", "treasury"):
        if not by_role(r):
            errors.append(f"The workflow needs at least one {r} agent.")
    if errors:
        return errors, warnings

    for e in wf.edges:
        if not e.enabled:
            continue
        if role.get(e.target) == "treasury" and role[e.source] not in PAYERS_MAY_RECEIVE_FROM:
            errors.append(f"{e.source} → {e.target}: only an approver or auditor may hand the baton to treasury.")
        if role[e.source] == "treasury" and e.target not in TERMINALS:
            errors.append(f"{e.source} → {e.target}: treasury can only close the case (done / human).")
        if e.target == wf.entry and role[e.source] not in ("validator",):
            warnings.append(f"{e.source} → {e.target}: only the validator normally sends work back to intake.")

    treasuries = by_role("treasury")
    reach = _reachable(wf, wf.entry)
    if not treasuries & reach:
        errors.append("Treasury is unreachable from intake, so no invoice could ever be closed.")
    # Every path to treasury must pass through a validator and an approver.
    for gate in ("validator", "approver"):
        if treasuries & _reachable(wf, wf.entry, removed=by_role(gate)):
            errors.append(f"There is a path to treasury that skips every {gate}. Money could move unchecked.")
    if not by_role("auditor") or not treasuries & {e.target for e in wf.edges if e.enabled and role.get(e.source) == "auditor"}:
        warnings.append("No auditor hands off to treasury: approvals can't be signed off, so they will be held for a human.")
    for a in wf.nodes:
        if a.id not in reach:
            warnings.append(f"{a.title} is unreachable from intake and will never hold the baton.")
        elif not (_reachable(wf, a.id) & set(TERMINALS)):
            errors.append(f"{a.title} has no route to a closing state; the baton could get stuck there.")
    return errors, warnings


def check_handoff(wf: Workflow, *, source: str, target: str, intent: str, hops: int,
                  edge_uses: dict[str, int], turns: dict[str, int]) -> tuple[bool, str]:
    edge = wf.edge(source, target, intent)
    if edge is None:
        return False, f"no enabled edge {source} → {target} ({intent})"
    key = f"{source}>{target}:{intent}"
    if edge_uses.get(key, 0) >= edge.max_uses:
        return False, f"edge {source} → {target} ({intent}) already used {edge.max_uses}×"
    if hops + 1 > wf.max_hops:
        return False, f"run hit the {wf.max_hops}-hop budget"
    if target not in TERMINALS and turns.get(target, 0) >= wf.node(target).max_turns:
        return False, f"{target} already held the baton {wf.node(target).max_turns}×"
    return True, "ok"


def payment_gate(*, decision: Optional[str], ceiling: Optional[str], audit_signed: bool, amount_due: Optional[float],
                 blocking_errors: int, already_paid_hash: bool, payee_on_file: bool = True) -> tuple[bool, list[str]]:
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
