"""The deterministic control layer on every provided invoice, plus orchestration with a scripted Grok.

Agents reason with Grok, so end-to-end runs need the API. What must be deterministic is tested here without
it: the controls the Validator agent relies on, the hard-policy ceiling each invoice gets, and how the
orchestrator behaves around the agents (graph order, notes, memory, failures).
"""
import sqlite3

from conftest import INVOICES, scripted
from invoice_agents.controls.policy import policy_ceiling
from invoice_agents.documents.extraction import content_hash
from invoice_agents.controls.validation import Validator
from invoice_agents.core.config import SETTINGS
from invoice_agents.infra.db import Repository
from invoice_agents.llm import OfflineLLM
from invoice_agents.domain.models import ExtractionResult
from invoice_agents.documents.parsers import STRUCTURED, heuristic_parse_text, parse_structured, read_text
from invoice_agents.orchestration.orchestrator import Orchestrator

# file: (most permissive outcome policy allows, control codes that must fire)
EXPECTED = {
    "invoice_1001.txt": ("approved", set()),
    "invoice_1002.txt": ("rejected", {"exceeds_stock", "short_payment_window"}),
    "invoice_1003.txt": ("rejected", {"zero_stock_item", "invalid_due_date", "unknown_vendor", "fraud_signals"}),
    "invoice_1004.json": ("approved", set()),
    "invoice_1004_revised.json": ("approved", {"revision_of_processed"}),       # delta payable; agents decide
    "invoice_1005.json": ("rejected", {"exceeds_stock", "remit_address_changed"}),
    "invoice_1006.csv": ("approved", set()),
    "invoice_1007.csv": ("rejected", {"exceeds_stock", "total_mismatch"}),
    "invoice_1008.txt": ("rejected", {"unknown_item", "unknown_vendor", "fraud_signals"}),
    "invoice_1009.json": ("rejected", {"non_positive_quantity", "missing_vendor", "non_positive_total"}),
    "invoice_1010.txt": ("approved", {"price_above_catalog", "split_lines"}),     # warning under $10K: VP's call
    "invoice_1011.pdf": ("approved", set()),
    "invoice_1011.txt": ("rejected", {"duplicate_invoice"}),
    "invoice_1012.pdf": ("approved", {"vendor_name_variant", "fraud_signals"}),   # lookalike name + just under $10K: VP's call
    "invoice_1012.txt": ("rejected", {"duplicate_invoice"}),
    "invoice_1013.json": ("rejected", {"exceeds_stock", "total_mismatch", "charged_for_free_goods"}),
    "invoice_1013.pdf": ("rejected", {"duplicate_invoice"}),
    "invoice_1014.xml": ("escalated", {"foreign_currency"}),        # hard rule: treasury confirms FX
    "invoice_1015.csv": ("approved", set()),
    "invoice_1016.json": ("rejected", {"unknown_item"}),
}


def test_controls_and_policy_ceiling_for_every_invoice(db):
    repo = Repository(db)
    v = Validator(repo, SETTINGS.policy)
    for fname, (ceiling, codes) in EXPECTED.items():
        p = INVOICES / fname
        inv = parse_structured(p) if p.suffix in STRUCTURED else heuristic_parse_text(read_text(p))
        ex = ExtractionResult(invoice=inv, method="parser", source_format=p.suffix[1:], content_hash=content_hash(inv))
        findings, ctx = v.run(ex, read_text(p))
        from invoice_agents.domain.models import ValidationReport
        report = ValidationReport(findings=findings, total_usd=ctx.total_usd, fraud_score=len(ctx.fraud_signals))
        got, _ = policy_ceiling(report, ctx, SETTINGS.policy)
        found = {f.code for f in findings}
        assert got.value == ceiling, f"{fname}: ceiling {got.value} ({found})"
        assert codes <= found, f"{fname}: missing {codes - found}"
        # record like treasury would, so duplicates/revisions are detected for later files
        paid = (ctx.amount_due_usd or 0) if ceiling == "approved" and not report.warnings else 0
        repo.record_invoice(invoice_number=inv.invoice_number, vendor=inv.vendor, revision=inv.revision, content_hash=ex.content_hash,
                            total_usd=ctx.total_usd, decision=ceiling, paid_usd=paid, source_file=fname)


GOOD_1001 = {"invoice_number": "INV-1001", "vendor": "Widgets Inc.", "invoice_date": "2026-01-15", "due_date": "2026-02-01",
             "payment_terms": "Net 15", "line_items": [{"item": "WidgetA", "quantity": 10, "unit_price": 250}, {"item": "WidgetB", "quantity": 5, "unit_price": 500}],
             "subtotal": 5000, "tax": 0, "total": 5000}
HAPPY = {
    "ingestion": [GOOD_1001],
    "validator": [{"summary": "clean", "handoff": {"to": "vp", "intent": "validated", "message": "All controls pass."},
                   "remember": ["Widgets Inc. invoices are clean and in stock."]}],
    "vp": [{"decision": "approved", "reasoning": "Clean, under $10K.", "handoff": {"to": "auditor", "intent": "review", "message": "Approve."}}],
    "auditor": [{"agrees": True, "critique": "Concur.", "handoff": {"to": "treasury", "intent": "signed_off", "message": "Pay it."}}],
}


def test_baton_follows_the_graph_and_pays_once(db):
    paid = []
    o = scripted(db, HAPPY, paid)
    r = o.process(INVOICES / "invoice_1001.txt")
    assert [h.agent for h in r.baton.trail] == ["intake", "validator", "vp", "auditor", "treasury"]
    assert [(n.sender, n.to) for n in r.baton.notes][:2] == [("intake", "validator"), ("validator", "vp")]
    assert all(n.resolution == "acted" for n in r.baton.notes if n.to not in ("done", "human"))
    assert r.decision == "approved" and paid == [("Widgets Inc.", 5000.0)]
    # memory: validator retained to its own bank; treasury wrote the outcome to the firm bank
    assert o.memory.query(banks=["validator"], q="Widgets")
    assert any(e["name"] == "Widgets Inc." for e in o.memory.query(banks=["firm"], kind="entities"))
    # the same document again is a duplicate: controls block it even if every agent says approve
    paid.clear()
    again = scripted(db, HAPPY, paid).process(INVOICES / "invoice_1001.txt")
    assert again.decision == "rejected" and paid == []


def test_run_log_records_every_event(db):
    o = scripted(db, HAPPY)
    r = o.process(INVOICES / "invoice_1001.txt")
    types = [e["type"] for e in o.runs.events(r.run_id)]
    assert types[0] == "run_started" and types[-1] == "run_finished"
    assert {"baton_received", "memory_recalled", "memory_retained", "guard_pass", "baton_passed", "run_closed"} <= set(types)
    assert o.runs.get(r.run_id)["status"] == "done"


def test_without_grok_every_case_goes_to_a_human(db):
    paid = []
    o = Orchestrator(db_path=db, llm=OfflineLLM(), pay_fn=lambda v, a: paid.append(a) or {"status": "success"})
    r = o.process(INVOICES / "invoice_1001.txt")
    assert r.status == "human" and paid == []
    assert any(e["type"] == "agent_error" for e in o.runs.events(r.run_id))


def test_missing_file_is_an_error_not_a_crash(db):
    r = scripted(db, HAPPY).process(INVOICES / "nope.txt")
    assert r.decision == "error" and r.status == "error"


def test_agent_crash_after_extraction_parks_case_with_human(db):
    paid = []
    o = scripted(db, {"ingestion": [GOOD_1001]}, paid)   # validator has no scripted answer -> its turn fails
    r = o.process(INVOICES / "invoice_1001.txt")
    assert r.status == "human" and paid == []
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT decision FROM processed_invoices").fetchone()[0] == "escalated"
