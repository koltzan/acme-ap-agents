"""Structural contracts: the role registry, the audit trail, injected dependencies and the CLI's input handling."""
import sqlite3

import pytest
from conftest import INVOICES, scripted
from test_pipeline import HAPPY

from invoice_agents.agents import AgentRole, get_role, register, registered_roles
from invoice_agents.cli.inputs import InvoiceNotFound, resolve
from invoice_agents.orchestration.workflow import DEFAULT_GRAPH, ROLES


def test_every_graph_role_has_exactly_one_registered_agent():
    agents = registered_roles()
    assert set(agents) == set(ROLES)
    assert all(isinstance(a, AgentRole) and a.name == name for name, a in agents.items())
    assert {n.role for n in DEFAULT_GRAPH.nodes} <= set(agents)


def test_roles_declare_their_own_context_needs():
    # The orchestrator never branches on a role's name: each agent says what it reads.
    assert not get_role("intake").reads_memory and not get_role("intake").reads_wiki   # document only
    assert get_role("treasury").always_writes_wiki and not get_role("treasury").reads_memory
    assert get_role("validator").reads_memory and get_role("approver").reads_wiki


def test_a_role_name_cannot_be_registered_twice():
    class Impostor(AgentRole):
        name = "treasury"

        def run(self, tc):
            raise AssertionError("never called")
    with pytest.raises(ValueError):
        register(Impostor)
    assert type(get_role("treasury")).__name__ == "Treasury"


def test_every_hand_off_and_the_close_land_in_the_append_only_audit_trail(db):
    paid = []
    r = scripted(db, HAPPY, paid).process(INVOICES / "invoice_1001.txt")
    assert r.decision == "approved" and paid
    with sqlite3.connect(db) as c:
        rows = c.execute("SELECT stage, event FROM audit_log WHERE run_id = ? ORDER BY id", (r.run_id,)).fetchall()
    events = [e for _, e in rows]
    assert events[0] == "run_started" and events[-1] == "run_closed"
    assert [s for s, e in rows if e == "baton_passed"] == ["intake", "validator", "vp", "auditor", "treasury"]


def test_orchestrator_uses_the_payment_gateway_it_is_given(db):
    calls = []
    scripted(db, HAPPY, calls).process(INVOICES / "invoice_1001.txt")
    assert calls == [("Widgets Inc.", 5000.0)]          # the injected gateway, never the module-level mock


@pytest.mark.parametrize("asked,used", [
    ("invoice1.txt", "invoice_1001.txt"),           # the brief's own example
    ("invoice3.txt", "invoice_1003.txt"),
    ("invoice_1004.json", "invoice_1004.json"),     # an exact path is used as-is
    ("invoice12.pdf", "invoice_1012.pdf"),           # 1012 exists as .pdf and .txt: the extension decides
])
def test_cli_resolves_the_briefs_invoice_names(asked, used):
    r = resolve(INVOICES / asked)
    assert [p.name for p in r.files] == [used]
    assert (r.note is None) == (asked == used)


def test_cli_refuses_to_guess_when_ambiguous_or_unknown():
    with pytest.raises(InvoiceNotFound) as e:
        resolve(INVOICES / "invoice11")                # 1011 is both .pdf and .txt, no extension given
    assert set(e.value.suggestions) == {"invoice_1011.pdf", "invoice_1011.txt"}
    with pytest.raises(InvoiceNotFound):
        resolve(INVOICES / "receipt.txt")


def test_cli_exits_cleanly_without_starting_a_run_for_a_missing_file(capsys):
    from invoice_agents.cli.main import main
    assert main(["--invoice_path", str(INVOICES / "invoice99.txt")]) == 2
    assert "No invoice at" in capsys.readouterr().err
