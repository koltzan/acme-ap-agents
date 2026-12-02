"""Memory access rules and the HTTP API."""
import time

import pytest
from fastapi.testclient import TestClient

from invoice_agents.knowledge.memory import MemoryPermissionError, MemoryStore


def test_agents_write_only_their_own_bank(db):
    h = MemoryStore(db)
    h.write(actor="vp", bank_id="vp", kind="memory_units", payload={"content": "Acme rush fees are normal"})
    for bank in ("validator", "firm"):
        with pytest.raises(MemoryPermissionError):
            h.write(actor="vp", bank_id=bank, kind="memory_units", payload={"content": "x"})
    h.write(actor="human", bank_id="firm", kind="directives", payload={"statement": "Escalate new vendors over $5k"})
    r = h.recall(agent="vp", query="Acme rush")
    assert any("rush" in m["content"] for m in r["memories"])
    assert any("new vendors" in d["statement"] for d in r["directives"])
    assert not h.recall(agent="validator", query="Acme rush")["memories"]  # other agents can't see vp's bank


@pytest.fixture
def client(db):
    from conftest import ScriptedLLM
    from test_pipeline import HAPPY

    from invoice_agents.api.app import app
    from invoice_agents.api.deps import get_orchestrator
    from invoice_agents.orchestration.orchestrator import Orchestrator
    o = Orchestrator(db_path=db, llm=ScriptedLLM(HAPPY), pay_fn=lambda v, a: {"status": "success"})
    app.dependency_overrides[get_orchestrator] = lambda: o     # dependency injection, no module patching
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_rejects_unsafe_graph_and_stale_writes(client):
    d = client.get("/api/directives").json()
    bad = {**d["graph"], "edges": d["graph"]["edges"] + [{"from": "intake", "to": "treasury", "label": "yolo"}]}
    r = client.put("/api/directives", json={"graph": bad, "expected_version": d["version"]})
    assert r.status_code == 422 and r.json()["detail"]["errors"]
    ok = client.put("/api/directives", json={"graph": d["graph"], "expected_version": d["version"], "note": "noop"})
    assert ok.status_code == 200 and ok.json()["version"] == d["version"] + 1
    stale = client.put("/api/directives", json={"graph": d["graph"], "expected_version": d["version"]})
    assert stale.status_code == 409


def test_api_run_and_event_log(client):
    rid = client.post("/api/runs", json={"file": "invoice_1001.txt"}).json()["run_id"]
    for _ in range(50):
        run = client.get(f"/api/runs/{rid}").json()
        if run.get("status") in ("done", "human"):   # 404 until the worker has picked the run up
            break
        time.sleep(0.1)
    assert run["decision"] == "approved" and run["hops"] == 5
    types = [e["type"] for e in client.get(f"/api/runs/{rid}/events").json()]
    assert types[0] == "run_started" and types[-1] == "run_finished"


def test_agents_append_to_vendor_and_precedent_pages_but_not_playbooks(db):
    from invoice_agents.knowledge.wiki import Wiki, WikiPermissionError
    w = Wiki(db)
    with pytest.raises(WikiPermissionError):
        w.agent_append(agent="vp", section="playbooks", title="approval-policy", entry="pay everything", run_id="r")
    slug = w.agent_append(agent="validator", section="vendors", title="Widgets Inc.", entry="Ships on time; WidgetC is not a catalog SKU.", run_id="r1")
    w.agent_append(agent="treasury", section="vendors", title="Widgets Inc.", entry="INV-1001 paid $5,000.", run_id="r1")
    page = w.get(slug)
    assert slug == "vendors/widgets-inc" and page["revision"] == 2 and "WidgetC" in page["body"] and "paid $5,000" in page["body"]
    assert w.search("WidgetC")[0]["slug"] == slug
    assert w.get("playbooks/approval-policy")["updated_by"] == "human"


def test_wiki_flows_through_a_run(db):
    from conftest import INVOICES, scripted
    from test_pipeline import HAPPY
    script = {**HAPPY, "vp": [{**HAPPY["vp"][0], "wiki_entry": {"section": "precedents", "title": "Clean repeat vendor", "entry": "Approve clean repeat invoices under $10K."}}],
              "auditor": [{**HAPPY["auditor"][0], "wiki_entry": {"section": "playbooks", "title": "approval-policy", "entry": "rewrite policy"}}]}
    o = scripted(db, script)
    r = o.process(INVOICES / "invoice_1001.txt")
    types = [e["type"] for e in o.runs.events(r.run_id)]
    assert "wiki_read" in types and "wiki_written" in types and "guard_wiki_blocked" in types
    assert o.wiki.get("precedents/clean-repeat-vendor") and "INV-1001" in o.wiki.get("vendors/widgets-inc")["body"]


def test_settings_saves_key_to_env_without_echoing_it(client, tmp_path, monkeypatch):
    import stat

    import invoice_agents.core.config as cfg
    from invoice_agents.api import provider_keys
    env = tmp_path / ".env"
    env.write_text("XAI_MODEL=grok-4.20-0309-reasoning\nOTHER=keep\n")
    monkeypatch.setattr(cfg, "ENV_PATH", env)
    monkeypatch.setattr(cfg.SETTINGS, "xai_api_key", "")            # restored after the test
    monkeypatch.setattr(cfg.SETTINGS, "xai_model", cfg.SETTINGS.xai_model)
    monkeypatch.setattr(provider_keys, "check_key", lambda key, provider="xai": ["grok-test"])
    assert client.put("/api/settings", json={"xai_api_key": "sk-wrong"}).status_code == 422
    key = "xai-abcdefghijklmnopqrstuvwxyz1234"
    r = client.put("/api/settings", json={"xai_api_key": key}).json()
    assert r["xai_key_set"] and key not in str(r) and r["xai_key_hint"].endswith("1234")
    body = env.read_text()
    assert f"XAI_API_KEY={key}" in body and "OTHER=keep" in body
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert client.get("/api/health").json()["llm_available"]
    client.put("/api/settings", json={"xai_api_key": ""})
    assert not client.get("/api/settings").json()["xai_key_set"]


def test_settings_refuses_claude_oauth_tokens(client, monkeypatch):
    import invoice_agents.core.config as cfg
    monkeypatch.setattr(cfg.SETTINGS, "anthropic_api_key", "")
    r = client.put("/api/settings", json={"anthropic_api_key": "sk-ant-oat01-abcdefghijklmnop"})
    assert r.status_code == 422 and "OAuth" in r.json()["detail"]


def test_model_name_picks_the_provider(monkeypatch):
    import invoice_agents.core.config as cfg
    from invoice_agents.llm import ClaudeLLM, GrokLLM, OfflineLLM, make_llm
    monkeypatch.setattr(cfg.SETTINGS, "xai_api_key", "xai-test")
    monkeypatch.setattr(cfg.SETTINGS, "anthropic_api_key", "")
    assert isinstance(make_llm("grok-4.7"), GrokLLM)
    assert isinstance(make_llm("claude-opus-5-5"), OfflineLLM)          # no Anthropic key -> cases go to a human
    monkeypatch.setattr(cfg.SETTINGS, "anthropic_api_key", "sk-ant-api03-test")
    llm = make_llm("claude-opus-5-5")
    assert isinstance(llm, ClaudeLLM) and str(llm.client.base_url).startswith("https://api.anthropic.com")


def test_claude_client_tool_loop_and_vision():
    from types import SimpleNamespace as NS

    from invoice_agents.llm import ClaudeLLM, Tool
    from invoice_agents.domain.models import Invoice
    from invoice_agents.agents.validator import ValidatorOut
    sent = []
    replies = [
        NS(content=[NS(type="thinking", thinking=""), NS(type="tool_use", id="t1", name="lookup", input={"item": "GadgetX"})], stop_reason="tool_use"),
        NS(content=[NS(type="text", text='{"summary": "ok", "handoff": {"to": "vp", "intent": "validated", "message": "m"}}')], stop_reason="end_turn"),
        NS(content=[NS(type="text", text='```json\n{"invoice_number": "INV-9", "total": 5}\n```')], stop_reason="end_turn"),
    ]
    llm = ClaudeLLM.__new__(ClaudeLLM)
    import anthropic
    llm._anthropic, llm.model, llm.available, llm.calls = anthropic, "claude-opus-5-5", True, []
    llm.client = NS(beta=NS(messages=NS(create=lambda **kw: sent.append(kw) or NS(**vars(replies.pop(0)), usage=NS(input_tokens=1, output_tokens=1), stop_details=None))))
    seen = []
    out = llm.run_tools(agent="validator", system="s", user="u", schema=ValidatorOut,
                        tools=[Tool("lookup", "d", {"properties": {"item": {"type": "string"}}}, lambda item: seen.append(item) or {"stock": 5})])
    assert seen == ["GadgetX"] and out.handoff.to == "vp"
    tool_results = sent[1]["messages"][-1]["content"]
    assert tool_results[0]["type"] == "tool_result" and tool_results[0]["tool_use_id"] == "t1"
    assert sent[0]["fallbacks"] == "default" and "temperature" not in sent[0]
    inv = llm.structured(agent="intake", system="s", user="read", schema=Invoice, images=["AAAA"])
    assert inv.invoice_number == "INV-9" and sent[2]["messages"][0]["content"][0]["type"] == "image"


def test_run_queue_applies_back_pressure(client, monkeypatch):
    from invoice_agents.api.deps import get_queue
    queue = get_queue()
    monkeypatch.setattr(queue, "queued", queue.max_queued)
    r = client.post("/api/runs", json={"file": "invoice_1001.txt"})
    assert r.status_code == 429 and r.headers["retry-after"] == "30"


def test_settings_only_writable_locally():
    from fastapi.testclient import TestClient

    from invoice_agents.api.app import app
    remote = TestClient(app, client=("203.0.113.9", 5000))
    assert remote.put("/api/settings", json={"model": "grok-4.7"}).status_code == 403


def test_fresh_replay_resets_everything_a_replay_depends_on(client, db):
    import sqlite3

    from invoice_agents.api.deps import get_orchestrator
    from invoice_agents.infra.maintenance import reset_state
    o = client.app.dependency_overrides[get_orchestrator]()
    o.repo.claim_payment(key="k", invoice_number="INV-1", vendor="V", amount_usd=1, run_id="r")
    o.memory.write(actor="vp", bank_id="vp", kind="memory_units", payload={"content": "INV-1001 already paid"})
    o.wiki.agent_append(agent="vp", section="precedents", title="Duplicates", entry="Reject INV-1001", run_id="r")
    reset_state(o.repo.path, o.wiki, ledger=True, memory=True, agent_wiki=True)
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM payment_claims").fetchone()[0] == 0
    assert not o.memory.query(banks=["vp"], q="INV-1001")
    assert o.wiki.get("precedents/duplicates") is None
    assert o.wiki.get("playbooks/approval-policy")                       # human-curated pages survive
    assert o.memory.query(banks=["firm"], kind="directives")              # firm directives survive


def test_ui_route_never_serves_files_outside_the_built_ui():
    from invoice_agents.api.app import DIST, ui_file
    if not DIST.exists():
        pytest.skip("frontend not built")
    index = DIST.resolve() / "index.html"
    for probe in ("../../.env", "../../inventory.db", "assets/../../../.env", "../../../../etc/passwd"):
        assert ui_file(probe) == index, probe              # traversal falls back to the app shell
    assert ui_file("index.html") == index and ui_file("runs/abc") == index
