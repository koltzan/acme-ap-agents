"""The system guardrails: graph checks, hand-off checks, the policy clamp and the payment gate."""
import pytest

from conftest import INVOICES, scripted
from invoice_agents.controls.payment_gate import payment_gate
from invoice_agents.orchestration.guards import check_handoff, check_workflow
from invoice_agents.orchestration.workflow import DEFAULT_GRAPH, DirectiveGraph, DirectiveStore, Edge, VersionConflict


def g():
    return DEFAULT_GRAPH.model_copy(deep=True)


def test_default_graph_is_clean():
    assert check_workflow(g()) == ([], [])


def test_shortcut_to_treasury_is_blocked():
    x = g()
    x.edges.append(Edge(source="validator", target="treasury", label="fast_track"))
    errors, _ = check_workflow(x)
    assert any("only an approver or auditor" in e for e in errors)
    assert any("skips every approver" in e for e in errors)


def test_disabling_audit_signoff_only_warns_and_approvals_get_held():
    x = g()
    next(e for e in x.edges if e.source == "auditor" and e.target == "treasury").enabled = False
    errors, warnings = check_workflow(x)
    assert any("no route to a closing state" in e for e in errors)  # auditor would be stranded


def test_flow_cycles_are_rejected_but_loopbacks_are_fine():
    with pytest.raises(ValueError, match="cycle"):
        DirectiveGraph.model_validate({**g().dump(), "edges": g().dump()["edges"] + [{"from": "treasury", "to": "vp", "label": "again"}]})
    DirectiveGraph.model_validate(g().dump())  # default has 3 loopbacks


def test_handoff_budget_enforced():
    x = g()
    ok, _ = check_handoff(x, source="auditor", target="vp", intent="objection", hops=3, edge_uses={"auditor>vp:objection": 2}, turns={})
    assert not ok
    ok, why = check_handoff(x, source="intake", target="treasury", intent="extracted", hops=0, edge_uses={}, turns={})
    assert not ok and "no enabled edge" in why


def test_payment_gate():
    ok, _ = payment_gate(decision="approved", ceiling="approved", audit_signed=True, amount_due=10, blocking_errors=0, already_paid_hash=False)
    assert ok
    ok, why = payment_gate(decision="approved", ceiling="approved", audit_signed=False, amount_due=10, blocking_errors=0, already_paid_hash=False)
    assert not ok and "audit" in why[0]


def test_directive_store_compare_and_swap(db):
    s = DirectiveStore(db)
    v, graph, _ = s.get()
    assert s.update(graph, expected_version=v, note="t", updated_by="me") == v + 1
    with pytest.raises(VersionConflict):
        s.update(graph, expected_version=v, note="stale", updated_by="me")
    assert [h["version"] for h in s.history()] == [v + 1, v]


# ---- LLM agents can't talk their way past the guardrails --------------------------------------------
INTAKE_1002 = {"invoice_number": "INV-1002", "vendor": "Gadgets Co.", "invoice_date": "2026-01-30", "due_date": "2026-01-30",
               "line_items": [{"item": "GadgetX", "quantity": 20, "unit_price": 750}], "total": 15000}
VALIDATOR_OK = {"summary": "see findings", "handoff": {"to": "vp", "intent": "validated", "message": "over to you"}}


def test_overconfident_vp_is_clamped_and_never_paid(db):
    paid = []
    o = scripted(db, {
        "ingestion": [INTAKE_1002], "validator": [VALIDATOR_OK],
        "vp": [{"decision": "approved", "reasoning": "Trusted vendor, pay it.", "handoff": {"to": "auditor", "intent": "review", "message": "pls sign"}}],
        "auditor": [{"agrees": True, "critique": "fine", "handoff": {"to": "treasury", "intent": "signed_off", "message": "go"}}],
    }, paid)
    r = o.process(INVOICES / "invoice_1002.txt")
    assert r.decision == "rejected" and paid == []
    assert any(e["type"] == "guard_clamp" for e in o.runs.events(r.run_id))


def test_illegal_handoff_is_redirected(db):
    o = scripted(db, {
        "ingestion": [INTAKE_1002],
        "validator": [{"summary": "x", "handoff": {"to": "treasury", "intent": "pay_now", "message": "just pay"}}],
        "vp": [{"decision": "rejected", "reasoning": "over stock", "handoff": {"to": "auditor", "intent": "review", "message": ""}}],
        "auditor": [{"agrees": True, "critique": "ok", "handoff": {"to": "treasury", "intent": "signed_off", "message": ""}}],
    })
    r = o.process(INVOICES / "invoice_1002.txt")
    hop = r.baton.trail[1]
    assert hop.agent == "validator" and not hop.guard.allowed and hop.guard.final_to == "vp"
    assert any(e["type"] == "guard_redirect" for e in o.runs.events(r.run_id))


INTAKE_1006 = {"invoice_number": "INV-1006", "vendor": "Acme Industrial Supplies", "invoice_date": "2026-01-25", "due_date": "2026-02-10",
               "payment_terms": "Net 15", "line_items": [{"item": "WidgetA", "quantity": 5, "unit_price": 250}, {"item": "WidgetB", "quantity": 3, "unit_price": 500}],
               "subtotal": 2750, "tax": 0, "total": 2750}


def test_vp_asks_validator_a_question_and_gets_an_answer(db):
    o = scripted(db, {
        "ingestion": [INTAKE_1006],
        "validator": [VALIDATOR_OK, {"answer": "Vendor master has no address on file.", "handoff": {"to": "vp", "intent": "validated", "message": ""}}],
        "vp": [{"decision": "escalated", "reasoning": "need a fact", "handoff": {"to": "validator", "intent": "question", "message": "Is the remit address on file?"}},
               {"decision": "approved", "reasoning": "clean", "handoff": {"to": "auditor", "intent": "review", "message": ""}}],
        "auditor": [{"agrees": True, "critique": "ok", "handoff": {"to": "treasury", "intent": "signed_off", "message": ""}}],
    })
    r = o.process(INVOICES / "invoice_1006.csv")
    assert [h.agent for h in r.baton.trail] == ["intake", "validator", "vp", "validator", "vp", "auditor", "treasury"]
    question = next(n for n in r.baton.notes if n.intent == "question")
    answer = next(n for n in r.baton.notes if n.sender == "validator" and n.in_reply_to == question.id)
    assert "no address" in answer.body
    assert r.decision == "approved"


def test_objection_loop_is_budgeted_and_unsigned_approval_is_held(db):
    paid = []
    vp = {"decision": "approved", "reasoning": "ok", "handoff": {"to": "auditor", "intent": "review", "message": ""}}
    no = {"agrees": False, "critique": "no", "handoff": {"to": "vp", "intent": "objection", "message": "no"}}
    o = scripted(db, {"ingestion": [INTAKE_1006], "validator": [VALIDATOR_OK], "vp": [vp] * 3, "auditor": [no] * 3}, paid)
    r = o.process(INVOICES / "invoice_1006.csv")
    assert r.decision == "escalated" and paid == []
    assert sum(1 for h in r.baton.trail if h.agent == "auditor") == 3   # 2 objections allowed, 3rd is redirected
    assert not r.baton.trail[-2].guard.allowed


def test_analyst_cannot_raise_blocking_errors(db):
    o = scripted(db, {
        "ingestion": [INTAKE_1006],
        "validator": [{"summary": "odd address", "additional_findings": [{"code": "landmark", "severity": "error", "message": "White House"}],
                       "handoff": {"to": "vp", "intent": "validated", "message": ""}}],
        "vp": [{"decision": "escalated", "reasoning": "x", "handoff": {"to": "auditor", "intent": "review", "message": ""}}],
        "auditor": [{"agrees": True, "critique": "y", "handoff": {"to": "treasury", "intent": "signed_off", "message": ""}}],
    })
    r = o.process(INVOICES / "invoice_1006.csv")
    f = next(f for f in r.case.report.findings if f.code == "analyst_landmark")
    assert f.severity.value == "warning"


def test_payment_claim_is_idempotent(db):
    from invoice_agents.infra.db import Repository
    repo = Repository(db)
    args = dict(key="hash:orig", invoice_number="INV-1", vendor="V", amount_usd=10.0, run_id="r1")
    assert repo.claim_payment(**args)
    assert not repo.claim_payment(**{**args, "run_id": "r2"})      # second run can't pay the same invoice
    repo.release_claim("hash:orig")                               # bank declined -> claim freed for a retry
    assert repo.claim_payment(**args)
    repo.settle_payment(key="hash:orig", reference="PAY-1", invoice_number="INV-1", vendor="V", amount_usd=10.0)
    repo.release_claim("hash:orig")                               # a settled claim is never released
    assert not repo.claim_payment(**args) and len(repo.payments()) == 1


def test_failed_db_write_rolls_back(db):
    import sqlite3

    from invoice_agents.infra.db import connect
    with pytest.raises(RuntimeError):
        with connect(db) as c:
            c.execute("INSERT INTO payments (reference, amount_usd) VALUES ('PAY-X', 1)")
            raise RuntimeError("crash mid-transaction")
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM payments WHERE reference='PAY-X'").fetchone()[0] == 0
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_llm_cannot_invent_a_payee_on_structured_files(db):
    """1009.json has a blank vendor. If the LLM 'fills it in' (or fixes the subtotal), the exact parser wins."""
    hallucinated = {"invoice_number": "INV-1009", "vendor": "MegaWidgets Corp", "invoice_date": "2026-01-15",
                    "line_items": [{"item": "WidgetA", "quantity": -5, "unit_price": 250}, {"item": "WidgetB", "quantity": 2, "unit_price": 500}],
                    "subtotal": -250, "tax": 0, "total": -250}
    o = scripted(db, {"ingestion": [hallucinated], "validator": [VALIDATOR_OK],
                      "vp": [{"decision": "rejected", "reasoning": "x", "handoff": {"to": "auditor", "intent": "review", "message": ""}}],
                      "auditor": [{"agrees": True, "critique": "ok", "handoff": {"to": "treasury", "intent": "signed_off", "message": ""}}]})
    r = o.process(INVOICES / "invoice_1009.json")
    codes = {f.code for f in r.case.report.findings}
    assert r.case.extraction.invoice.vendor is None
    assert {"missing_vendor", "subtotal_mismatch", "non_positive_quantity"} <= codes
    assert any("parser override: vendor" in n for n in r.case.extraction.corrections)


def test_intake_sees_only_the_document_not_memory_or_wiki(db):
    from test_pipeline import HAPPY
    o = scripted(db, HAPPY)
    o.memory.write(actor="human", bank_id="firm", kind="memory_units", payload={"content": "Widgets Inc. INV-0999 paid"})
    o.process(INVOICES / "invoice_1001.txt")
    intake_prompt = next(u for a, u in o._llm.prompts if a == "ingestion")
    assert "## Memory" not in intake_prompt and "## Wiki" not in intake_prompt and "INV-0999" not in intake_prompt


def test_unknown_vendor_is_never_auto_paid():
    from invoice_agents.controls.policy import policy_ceiling
    from invoice_agents.controls.validation import ValidationContext
    from invoice_agents.core.config import SETTINGS
    from invoice_agents.domain.models import Finding, Severity, ValidationReport
    rep = ValidationReport(findings=[Finding(code="unknown_vendor", severity=Severity.WARNING, check="vendor", message="x")], total_usd=500)
    ceiling, why = policy_ceiling(rep, ValidationContext(total_usd=500, amount_due_usd=500), SETTINGS.policy)
    assert ceiling.value == "escalated" and "onboarding" in why[0]


def test_vendor_spelling_does_not_break_duplicate_detection():
    from invoice_agents.documents.extraction import content_hash
    from invoice_agents.domain.models import Invoice, LineItem
    lines = [LineItem(item="Widget A", quantity=12, unit_price=250)]
    a = Invoice(invoice_number="INV-1012", vendor="QuickShip Distributors (formerly FastShip Ltd.)", total=9975, line_items=lines)
    b = Invoice(invoice_number="INV-1012", vendor="QuickShip Distributers", total=9975, line_items=lines)
    assert content_hash(a) == content_hash(b)


# --- deep-dive regressions -----------------------------------------------------------------------
def _ceiling(findings, total, due=None):
    from invoice_agents.controls.policy import policy_ceiling
    from invoice_agents.controls.validation import ValidationContext
    from invoice_agents.core.config import SETTINGS
    from invoice_agents.domain.models import ValidationReport
    rep = ValidationReport(findings=findings, total_usd=total)
    return policy_ceiling(rep, ValidationContext(total_usd=total, amount_due_usd=due if due is not None else total), SETTINGS.policy)


def test_changed_remit_address_is_always_held_even_when_small():
    from invoice_agents.domain.models import Finding, Severity
    ceiling, why = _ceiling([Finding(code="remit_address_changed", severity=Severity.WARNING, check="vendor", message="x")], 900)
    assert ceiling.value == "escalated" and "number on file" in why[0]


def test_revision_cannot_split_a_large_invoice_under_the_threshold():
    """Original $9K paid, R1 raises it to $18K: the $9K delta must not ride under the $10K scrutiny line."""
    from invoice_agents.domain.models import Finding, Severity
    rev = Finding(code="revision_of_processed", severity=Severity.WARNING, check="duplicates", message="x")
    ceiling, why = _ceiling([rev], total=18_000, due=9_000)
    assert ceiling.value == "escalated" and "18,000" in why[0]


def test_tax_overcharge_is_caught_even_when_the_total_adds_up():
    from invoice_agents.controls.validation import ValidationContext, Validator
    from invoice_agents.core.config import SETTINGS
    from invoice_agents.infra.db import Repository
    from invoice_agents.domain.models import Invoice, LineItem
    import tempfile, pathlib
    from invoice_agents.infra.db import init_db
    p = pathlib.Path(tempfile.mkdtemp()) / "t.db"; init_db(p, reset=True)
    v = Validator(Repository(p), SETTINGS.policy)
    inv = Invoice(invoice_number="INV-1", vendor="Widgets Inc.", line_items=[LineItem(item="WidgetA", quantity=4, unit_price=250)],
                  subtotal=1000, tax=80, tax_rate=0.05, total=1080)   # 5% of 1000 is 50, not 80
    codes = {f.code for f in v.check_arithmetic(inv, ValidationContext())}
    assert codes == {"tax_mismatch"}


def test_every_sample_tax_rate_is_parsed_and_consistent():
    from invoice_agents.documents.parsers import heuristic_parse_text, parse_structured, read_text
    expect = {"invoice_1004.json": 0.08, "invoice_1005.json": 0.05, "invoice_1007.csv": 0.06, "invoice_1012.txt": 0.05,
              "invoice_1013.json": 0.07, "invoice_1014.xml": 0.10, "invoice_1016.json": 0.06, "invoice_1001.txt": 0.0}
    for name, rate in expect.items():
        p = INVOICES / name
        inv = parse_structured(p) if p.suffix in (".json", ".csv", ".xml") else heuristic_parse_text(read_text(p))
        assert inv.tax_rate == rate, name
        assert abs(round((inv.subtotal or 0) * rate, 2) - (inv.tax or 0)) < 0.01, name


def test_invoice_numbers_are_scoped_to_the_vendor(db):
    from invoice_agents.controls.validation import ValidationContext, Validator
    from invoice_agents.core.config import SETTINGS
    from invoice_agents.infra.db import Repository
    from invoice_agents.domain.models import Invoice
    repo = Repository(db)
    repo.record_invoice(invoice_number="INV-1004", vendor="Precision Parts Ltd.", revision=None, content_hash="h1",
                        total_usd=1890, decision="approved", paid_usd=1890, source_file="a.json")
    v = Validator(repo, SETTINGS.policy)
    # A different vendor's R1 of "INV-1004" must not be netted against Precision Parts' payment.
    other = Invoice(invoice_number="INV-1004", vendor="Atlas Industrial Supply", revision="R1", total=5940)
    ctx = ValidationContext(total_usd=5940, vendor_record={"name": "Atlas Industrial Supply"})
    codes = {f.code for f in v.check_duplicates(other, "h2", ctx)}
    assert codes == {"invoice_number_other_vendor"} and ctx.previously_paid_usd == 0
    # The same vendor's revision is netted.
    same = Invoice(invoice_number="INV-1004", vendor="Precision Parts Ltd.", revision="R1", total=5940)
    ctx = ValidationContext(total_usd=5940, vendor_record={"name": "Precision Parts Ltd."})
    assert {f.code for f in v.check_duplicates(same, "h3", ctx)} == {"revision_of_processed"} and ctx.amount_due_usd == 4050


def test_payment_goes_to_the_vendor_master_record_not_the_printed_name(db):
    """1012 prints 'QuickShip Distributers (formerly FastShip Ltd.)': the bank call must name the master record."""
    paid = []
    pdf_reading = {"invoice_number": "INV-1012", "vendor": "QuickShip Distributers (formerly FastShip Ltd.)", "invoice_date": "2026-01-26",
                   "due_date": "2026-02-25", "payment_terms": "Net 30",
                   "line_items": [{"item": "WidgetA", "quantity": 12, "unit_price": 250}, {"item": "WidgetB", "quantity": 7, "unit_price": 500},
                                  {"item": "GadgetX", "quantity": 4, "unit_price": 750}],
                   "subtotal": 9500, "tax": 475, "tax_rate": 0.05, "total": 9975}
    o = scripted(db, {"ingestion": [pdf_reading], "validator": [VALIDATOR_OK],
                      "vp": [{"decision": "approved", "reasoning": "x", "handoff": {"to": "auditor", "intent": "review", "message": ""}}],
                      "auditor": [{"agrees": True, "critique": "ok", "handoff": {"to": "treasury", "intent": "signed_off", "message": ""}}]},
                 paid=paid)
    r = o.process(INVOICES / "invoice_1012.txt")
    assert r.case.final_decision == "approved" and paid == [("QuickShip Distributors", 9975.0)]


def test_payment_gate_requires_a_payee_on_file():
    ok, why = payment_gate(decision="approved", ceiling="approved", audit_signed=True, amount_due=10, blocking_errors=0,
                           already_paid_hash=False, payee_on_file=False)
    assert not ok and "not an approved vendor" in why[0]
