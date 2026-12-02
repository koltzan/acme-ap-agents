# Acme AP: a baton-passing agent desk for invoice processing

Four LLM agents (**Intake → Validator → VP Finance → Internal Audit**, on Grok or Claude) and a gated **Treasury** pass a single baton along an
editable directive graph, orchestrated with **LangGraph**. They talk to each other through notes, remember what they learn
(per-agent **memory**), and keep a shared **wiki**. Hard guardrails sit between every pass, so no agent can move money on its own say-so.

> The original case brief is in [CASE.md](CASE.md). For a three-page overview of the solution (orchestration, Hindsight-style memory, the LLM wiki,
> security and scalability), read the [solution brief (PDF)](docs/solution-brief.pdf).

```bash
# backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # or paste keys on the Settings page: xAI (Grok) and/or Anthropic (Claude)

# frontend (built once, served by the API)
cd frontend && npm install && npm run build && cd ..

uvicorn server:app --port 8000             # UI at http://localhost:8000
python main.py --invoice_path=data/invoices/invoice_1001.txt   # or drive it from the CLI (results + structured JSON logs)
python main.py --invoice_path=data/invoices --reset-db         # the whole inbox
pytest -q                                  # 73 tests, no network needed
```

The brief's own example, `python main.py --invoice_path=data/invoices/invoice1.txt`, works as written. The sample files are numbered
from 1001, so the CLI uses `invoice_1001.txt` and prints a note saying so. An ambiguous or unknown name is an error with suggestions,
never a silent guess. Each run prints the decision, the baton trail and that run's structured JSON log lines (also in `logs/pipeline.jsonl`).

**Just want to look at the results?** The database from the final run is committed in [`data/run-snapshot/`](data/run-snapshot/):
`acme_ap.db` (the complete SQLite state), plus plain-text views you can read on GitHub: [`results.json`](data/run-snapshot/results.json)
(every decision, finding, VP reasoning and audit critique), [`ledger.csv`](data/run-snapshot/ledger.csv), [`memory.json`](data/run-snapshot/memory.json)
and the [wiki](data/run-snapshot/wiki/) as markdown. To browse it in the UI without spending any API calls:

```bash
cp data/run-snapshot/acme_ap.db inventory.db && uvicorn server:app --port 8000
```

---

## How a run works

```mermaid
flowchart LR
    I[📄 Intake] -->|extracted| V[🔍 Validator]
    V -.->|re_extract ⤴| I
    V -->|validated| P[⚖️ VP Finance]
    P -.->|question ⤴| V
    P -->|review| A[🕵️ Internal Audit]
    A -.->|objection ⤴| P
    A -->|signed_off| T[💸 Treasury]
    T -->|closed| D((done))
    T -->|hold| H((human queue))
```

**The baton** is an exclusive control token. Only the holder may act. One turn goes like this:

1. **Receive.** The holder gets the baton and reads the notes addressed to it.
2. **Recall.** It recalls its **memory** bank and the relevant **wiki** pages.
3. **Prompt.** Its standing **directive** and the rendered directive graph go into its prompt.
4. **Act.** It does its job with the LLM (Grok or Claude), calling tools where it has them.
5. **Propose.** It proposes a hand-off: `{to, intent, message}`.
6. **Guard.** The guard layer approves or redirects that proposal. LangGraph then moves the baton.

Agents can send work *backwards*:
- The Validator can ask Intake to re-read a document ("the line total doesn't reconcile").
- The VP can ask the Validator one question.
- Audit can object and send the decision back to the VP.

Every backward edge has a use budget, so loops always terminate.

### What each agent does

| Agent | Reasons with | Tools | Writes |
|---|---|---|---|
| **Intake** | LLM, plus **vision on rendered PDF pages** | Deterministic parsers produce a reference copy to cross-check against | Case file (extraction) |
| **Validator** | LLM, tool loop | Inventory lookup, vendor master, vendor history, memory recall, wiki search/read. Deterministic controls (stock aggregated per SKU, arithmetic, duplicates, revisions, FX, dates, fraud signals) run first and are its evidence | Findings (warning/info), memory, wiki vendor dossier |
| **VP Finance** | LLM | Its memory + wiki precedents | Decision, memory, wiki precedents |
| **Internal Audit** | LLM | Its memory + wiki | Sign-off or objection |
| **Treasury** | No LLM: the system's payment executor | `mock_payment` behind the payment gate | Ledger, firm memory, vendor dossier |

Intake's self-correction loop works like this:
- If its extraction doesn't reconcile, the model sees the discrepancies and re-reads.
- If the *document* is wrong, Intake keeps the printed numbers and Validation flags the error.

### Where LangGraph fits

LangGraph is the **runtime**, and the directive graph is the **program**:

- **Compile.** On every run, the versioned directive graph is compiled into a `StateGraph`: one node per agent, plus `done` / `human` terminals. Each node's `destinations` are exactly its enabled edges.
- **Hand off.** Each node returns `Command(goto=…)`. That is the baton pass. The guard check runs inside the node before the `Command` is returned, so LangGraph only ever executes approved transitions.
- **Bound.** LangGraph supplies the state machine, the routing and a recursion limit (tied to the graph's hop budget).
- **Extend.** It is the natural place to add checkpointing and `interrupt()` for a human-in-the-loop queue.

---

## Agents vs. guardrails: the balance

The agents own **judgment** (see 1004 below, where only the LLM spotted a fictional vendor address): reading messy documents, deciding what a finding means, choosing who to ask, approving, objecting, and writing down what they learned. The system owns **invariants**: anything whose failure costs money or trust.

| Guardrail (in code, not editable by agents or graph edits) | Where |
|---|---|
| A hand-off must follow an enabled edge, within that edge's use budget, the receiver's turn budget and the run's hop budget. Otherwise it is **redirected** and logged | `orchestration/guards.check_handoff` |
| Every path to Treasury passes through a Validator **and** an Approver; only an Approver or Auditor may hand to Treasury; flow edges must be acyclic | `orchestration/guards.check_workflow` (blocks saving the graph) |
| Any decision is **clamped** to the hard-policy ceiling: blocking error → reject, >$50K → human, >$10K with warnings → escalate, 3+ fraud signals → reject | `policy_ceiling` + orchestrator clamp |
| Treasury pays only if: approved, ceiling approved, Audit signed off on *that exact* decision version, amount > 0, no blocking errors, never paid before | `controls/payment_gate.py` |
| LLM findings are capped at *warning*: only deterministic controls can block payment | Validator |
| Agents write memory only to their own bank; the firm bank is system/human-only | `knowledge/memory.MemoryStore` |
| Agents can only **append** to wiki `vendors/` and `precedents/`, one entry per turn; playbooks and concepts are human-curated | `knowledge/wiki.Wiki.agent_append` |
| If the LLM fails or no key is configured, the case goes to the human queue. Nothing falls back to rules | orchestrator |

| A changed remit address is always held for a phone check, however small the invoice | `policy_ceiling` |
| Approval thresholds apply to the **whole** invoice: a revision can't slip a large bill under $10K as a small delta | `policy_ceiling` |
| Money goes to the **vendor master record**, never to a name or address printed on the invoice; no record, no payment | `agents/treasury.py` + `payment_gate` |

Tests prove each one. For example, `test_overconfident_vp_is_clamped_and_never_paid` has the VP and Audit both say "pay" on an over-stock invoice; it is rejected and nothing is paid.

## Memory and wiki

- **Memory** (`invoice_agents/knowledge/memory.py`): short facts. Each agent has its own bank, and there is a shared `firm` bank.
  - Four kinds: memory units, entities (e.g. vendors, with running totals and flags), standing firm directives, and mental models.
  - Recall is SQLite FTS5 search over the agent's bank plus the firm bank, injected every turn.
  - Agents may retain up to two facts per turn.
- **Wiki** (`invoice_agents/knowledge/wiki.py`): long-form, interlinked markdown pages, shared by everyone. Every edit is a revision tied to the run that made it.
  - Sections: `index`, `playbooks`, `concepts` (human-curated), plus `vendors` and `precedents` (agents append).
  - Each turn the agent gets its vendor's dossier plus the best full-text matches.
  - The Validator can also call `wiki_search` / `wiki_read` as tools.

Over a batch, the agents build up vendor dossiers and decision precedents that inform later invoices.

## The directive graph (editable workflow)

The workflow is data:
- **Agents** carry a title, standing instruction, model, max turns, tools, memory/wiki access.
- **Edges** carry an intent, a kind (`flow` or `loopback`), a use budget and an enabled flag.

Editing and versioning:
- It's edited on the **Directives** page.
- Validation runs live, against the same guardrails the server enforces on save.
- Saves are versioned with compare-and-swap (`expected_version`, 409 on conflict), with full history and one-click restore.
- Every run records which graph version it used.

Try the **Guardrails → "Try to break it"** buttons: letting the Validator pay directly, disabling Audit's sign-off, or adding a flow cycle are all blocked or flagged before they can be saved.

## The UI (`uvicorn server:app`)

- **Inbox:** timestamped rows with a quick parser preview, the source document on the right, and one-click hand-off to Intake (or run the whole inbox).
- **Run view:** the directive graph with the baton moving live, and a streaming feed of every pass, note, memory/wiki access and guardrail decision. When the run closes: the extracted invoice, findings, the VP ⇄ Audit exchange, and a hop table with latency and tokens.
- **Logs:** every run, with KPIs for the latest batch: paid, held, rejected, straight-through rate, average time.
- **Directives:** the graph editor described above.
- **Memory:** browse and search each agent's bank. Humans can teach the firm bank.
- **Wiki:** browse, search, read revisions (linked to the run that wrote them), and edit.
- **Ledger:** payments, processed invoices, inventory, vendor master.
- **Settings:** paste and test an xAI or Anthropic API key, and pick the default model.
  - Keys are verified with the provider, saved to the gitignored `.env` (owner-only), never echoed back to the browser, and applied from the next agent turn.
  - Claude Code / claude.ai OAuth tokens are refused: apps must use API keys.

## Results on the sample inbox

The full inbox on `grok-4.20-0309-reasoning` with the final code, starting from a clean ledger, memory and wiki (batch `8bbb6e6c`, committed in
[`data/run-snapshot/`](data/run-snapshot/)). **7 paid ($30,375.00), 2 held for a human, 11 rejected.** Every deterministic outcome matches an
independent audit of the source documents. The one judgment call that varies between runs is 1012 (see below). Every payment went to the vendor master record.

| Invoice | Outcome | Paid | Why |
|---|---|---|---|
| 1001 | ✅ approved | $5,000.00 | Clean; no printed address, so it's paid to the address on file |
| 1002 | ⛔ rejected | | 20× GadgetX vs 5 in stock; due the day it was issued |
| 1003 | ⛔ rejected | | FakeItem (0 stock), due "yesterday", unknown vendor, pressure language: 5 fraud signals |
| 1004 | ✅ approved | $1,890.00 | Clean; address matches the vendor master |
| 1004 R1 | ✅ approved | $4,050.00 | Revision of a paid invoice: **only the difference** is paid |
| 1005 | ⛔ rejected | | Over stock, plus the White House as the remit address (master says Baltimore) |
| 1006 | ✅ approved | $2,750.00 | Clean |
| 1007 | ⛔ rejected | | Over stock on two SKUs; the vendor's own total is $110 off |
| 1008 | ⛔ rejected | | Unknown items and vendor, $100 under the $10K threshold |
| 1009 | ⛔ rejected | | No vendor, negative quantity, negative total, broken subtotal |
| 1010 | ✅ approved | $7,185.00 | VP judged the documented +20% rush premium acceptable; Audit agreed |
| 1011.pdf | ✅ approved | $3,000.00 | Clean (read with vision) |
| 1011.txt | ⛔ rejected | | Duplicate of the PDF already paid |
| 1012.pdf | ⏸️ held | | Matched to the vendor via its former name; the policy allowed approval, but the VP held a **first** invoice from this vendor landing $25 under the $10K line, and Audit agreed |
| 1012.txt | ⛔ rejected | | Same invoice as the PDF (already in the human queue) |
| 1013.json | ⛔ rejected | | Each line fits stock, but per-SKU totals don't (22 WidgetA vs 15); $50 total error; sample and replacement charged |
| 1013.pdf | ⛔ rejected | | Duplicate (and the same overruns) |
| 1014 | ⏸️ held | | EUR invoice ($4,455 at mock rate): treasury must confirm FX |
| 1015 | ✅ approved | $6,500.00 | Clean |
| 1016 | ⛔ rejected | | WidgetC is not a catalog item |

Each run takes 36–187 s and 5–7 baton passes.

**Run-to-run variance.** 1012 is the only invoice the hard policy leaves to the VP's judgment that also carries risk signals. In an earlier replay the
VP approved it ($40,350.00 paid in total); in this one it held it ($30,375.00). Both are inside policy. That is the intended split: the guardrails fix
what *must* happen, and the agents decide what *should* happen when the rules allow either. Holding is the more conservative answer, and the one I'd defend.

## Business impact

What the final run did with the money, from the committed snapshot (batch `8bbb6e6c`). The amounts add up to the inbox total exactly.

| | Invoices | Amount | What happened |
|---|---|---|---|
| **Billed** | 20 | **$263,428.60** | Everything in the inbox, in USD (the EUR invoice at the mock rate) |
| **Paid** | 7 | **$30,375.00** | Clean invoices, each paid once, to the address in the vendor master |
| **Stopped before payment** | 8 | **$181,445.80** | Fraud signals (1003: $100,000), billing for stock never received (1002, 1005, 1007, 1013), unknown items (1008, 1016), and the broken 1009 (a −$250 total that is not counted in the amount) |
| **Double payments prevented** | 4 | **$37,427.80** | Second copies of 1011, 1012 and 1013 ($35,537.80), and the $1,890 already paid that the 1004 revision billed again (only the $4,050 difference was paid) |
| **Held for a person** | 2 | **$14,430.00** | 1012 (a renamed vendor $25 under the $10K line) and 1014 (EUR, needs a confirmed rate), each with written reasons |

- **Human workload:** 18 of 20 invoices were decided without anyone touching them. The two that need a person arrive with the
  findings, the VP's reasoning and Audit's critique already written.
- **Speed:** about 70 s per invoice (36–187 s) and 23 minutes for the whole inbox, unattended.
- **Model usage:** 156 LLM calls and about 640K tokens for the batch, roughly 32K tokens per invoice.
- **Read this with care:** the sample inbox is deliberately adversarial, so paying only 12% of the billed dollars is not a forecast
  for a real inbox. The useful claim is narrower: every trap in the data was caught, and no payment went out that a control would have refused.

## Engineering practices

| Concern | What the prototype does | What production would change |
|---|---|---|
| **Concurrency** | Runs go through **one background worker** fed by a **bounded queue**. A full queue returns `429` with `Retry-After`. Only one batch at a time (`409` otherwise). The API is never blocked: endpoints run in FastAPI's threadpool, and the live event stream reads the DB off the event loop (`asyncio.to_thread`). | A durable job table or queue (Postgres `SKIP LOCKED`, SQS, …) with N workers, partitioned **per vendor** so duplicate and revision checks stay serial where they need to be |
| **Database safety** | SQLite in **WAL** mode with `busy_timeout`. One short connection per unit of work. **Commit on success, rollback on any error** (tested). Indexes on the ledger lookups. | Postgres, real migrations (Alembic), row-level locking |
| **Money movement** | **Idempotent payments**: claim (unique key = invoice fingerprint + revision) → bank call → settle the claim and write the payment in **one transaction**. If the bank declines, the claim is released. A crash between the bank call and the ledger write leaves a `pending` claim that blocks any second payment. | Pass the same key to the bank as its idempotency key; reconcile `pending` claims against bank statements |
| **LLM calls** | Timeouts and SDK retries with backoff. Errors and refusals never crash a run; the case goes to the human queue. Hop and turn budgets bound cost and loops. Token usage and latency are recorded per call. | Per-tenant rate limits and spend budgets, prompt caching, an eval gate before changing prompts or models |
| **Restarts** | Runs in flight when the server stops are marked closed on the next start (no zombie "running" rows). | Resumable runs via LangGraph checkpointing |
| **Security** | Keys live only in the gitignored `.env` (mode 0600), are verified before saving, and are never returned to the browser. Settings and reset endpoints only accept **loopback** clients. Path traversal is blocked on file endpoints. Uploads are size-capped (10 MB) and type-checked. | Real auth (SSO) and roles, a secrets manager, audit of every settings change |
| **Observability** | Structured JSON logs with a `run_id` on every line. A per-run event log (every pass, note, guard decision, memory and wiki access). An append-only audit table. Health endpoint reports queue depth. | OpenTelemetry traces, metrics and alerting on queue depth, error rate and LLM latency |
| **Quality gates** | 73 offline tests: controls on all 20 invoices, adversarial agents vs guardrails, idempotency, rollback, back-pressure, API contracts. CI (`.github/workflows/ci.yml`) runs lint, tests and the type-checked frontend build. | Add an eval suite of labeled invoices that runs against the real models |

## Independent validation

Outcomes were checked against an **independent audit** done from the source documents only, without access to the code or the system's results. It agreed on every deterministic check and on 9 of the first 11 live decisions. The disagreements led to three fixes:

- **1004:** the LLM had flagged 742 Evergreen Terrace (the Simpsons' address) even though it matches the approved vendor master. Master data is now explicitly authoritative.
- **1014:** foreign-currency invoices are now a hard escalation rule, not just a memory directive.
- **1012:** a lookalike vendor name ("Distributers" vs "Distributors") now counts as a fraud signal.

A second finding came from replaying the inbox: **stale memory poisoned decisions**.
- The replay had reset the ledger but not memory or the wiki. The agents "remembered" 1001 being paid in an earlier replay and rejected it as a duplicate, even though the ledger said it had never been processed.
- The earlier false positive on 1004 had also been written into the wiki as a precedent, so it kept repeating.

Fixes:
- **The system of record always wins.** Every agent prompt now says the ledger, vendor master and control results override memory and the wiki. Only the ledger control can declare a duplicate.
- **A fresh replay resets everything it depends on:** ledger, payment claims, learned memory and agent-written wiki pages. Human-curated playbooks and firm directives are kept.

A third pass checked that the right answers came for the right reasons, and found extraction-fidelity bugs:
- **1009:** Intake **invented a payee**, copying the previous invoice's vendor from memory context into a blank vendor field, and "fixed" the vendor's subtotal.
- **1012:** vision normalised the vendor's spelling, which broke vendor matching and the duplicate fingerprint.

Fixes:
- Intake now sees **only the document**.
- On JSON, CSV and XML the **exact parser overrides the LLM** on every money- or identity-bearing field.
- Any disagreement between the LLM and the parser on a PDF or text file becomes a warning the VP must weigh.
- Vendor matching understands "(formerly X)", and the duplicate fingerprint ignores vendor spelling.
- **A vendor that isn't in the master can never be auto-paid** (it needs onboarding first).

A fourth pass re-read every source document line by line, looking for traps that were caught for the wrong reason or not at all.
Every hidden trap in the data is caught. **1013's** JSON total is $50 more than its own subtotal plus tax, and **1007's** is $110 less. **1013**
also bills a "Replacement" and a "Sample" at full price. It found six gaps in the controls themselves:

| Gap | Risk | Fix |
|---|---|---|
| Treasury paid the name **printed** on 1012 ("QuickShip Distributer**s** (formerly FastShip Ltd.)") instead of the vendor master record | A renamed or lookalike vendor redirects the payment | Payment always goes to the master record; the gate refuses a payee that isn't on file |
| A changed remit address was only a warning: under $10K the VP could approve it | Contradicted our own wiki ("never pay a changed address until confirmed by phone") | Hard escalation in the policy ceiling |
| Thresholds used the *amount still due* on revisions | $9K original + $18K revision = a $9K delta that auto-approves | Thresholds use the full invoice total |
| Revisions and "number reused" checks matched invoice numbers across **all** vendors | Vendor B's "INV-1004 R1" would be netted against vendor A's payment | Matched per vendor; another vendor's identical number is noted, not netted |
| No check that tax = printed rate × subtotal | "Tax (5%): $575" on $9,500 passes because the total still adds up | `tax_mismatch` control; rates parsed from every format |
| The VP cited "PO matches" that no system checked (there is no PO feed) | Unverifiable claims in the audit trail | Prompts forbid claiming evidence no control produced; Audit objects to it |

Making agents aware of today's date (to stop false "future-dated" flags) caused one regression in the next replay. The VP escalated the clean 1001
invoice as "10 months stale", because the January 2026 samples were replayed in December 2026. Agents are now told that an invoice's age is not a risk signal.
The date controls (due before issue, very short terms, terms mismatch) already judge the dates that matter.

Judgment calls the reviewer might make differently:
- **1010:** a $200 rush premium (+20%) is approved because it's labelled and small. A stricter AP desk would pay catalog price and query the premium.
- **1012:** $9,975, $25 under the scrutiny line, from a vendor that renamed itself. Approving it is acceptable only because the rename is on file in
  the vendor master and the money goes to the bank details on file; without that alias it is an unknown vendor and is held. The final run held it.
- **Known limitation:** vision sometimes "corrects" the vendor's spelling on the 1012 PDF (Distributers → Distributors), so the PDF misses the lookalike
  signal that the text copy raises. The decision is unaffected because the payee is the master record, but extraction should keep spelling verbatim.

## Assumptions

- **Stock is checked per invoice.** Across the batch, approved invoices bill 58 WidgetA against 15 in stock. The brief's own table expects 1001, 1004 and 1006
  (18 WidgetA together) all to pass, so stock is read as "received and billable per invoice", not depleted. A real system would match each invoice to its goods receipt.
- **Extended seed data.** Catalog unit prices and an approved vendor master (addresses on file, former names) were added to enable price, rename and remit-address checks.
  The vendor master was written by reading these same invoices, so "matches the master" is only as good as that seed. In production it comes from vendor onboarding.
- **FX.** Mock rates, since there are no live rates offline.
- **Models and providers.** The model name picks the provider: `grok-*` uses xAI, `claude-*` uses Anthropic (official SDK, adaptive thinking, server-side refusal fallback).
  - The default is `grok-4.20-0309-reasoning`, about 1 minute per invoice.
  - Any agent can override the model on the Directives page, so the providers can be mixed (e.g. Grok for Intake, Claude Opus for the VP).

## Project layout

Each package has one job, and the dependencies point inward: agents and the orchestrator depend on small interfaces
(`LLM`, `PaymentGateway`, `EventListener`), never on a concrete provider, bank or UI.

```
main.py  server.py           Thin entry points: the CLI and `uvicorn server:app`
invoice_agents/
  agents/                    One module per agent, each a subclass of AgentRole registered by name
    base.py                    AgentRole contract, TurnContext, AgentServices (injected dependencies)
    registry.py                @register / get_role: a new agent is a new module, not an orchestrator edit
    intake.py  validator.py  approver.py  auditor.py  treasury.py
  orchestration/             Running a case
    orchestrator.py            Compiles the directive graph to LangGraph and runs baton turns
    routing.py                 Approves or redirects each proposed hand-off
    knowledge.py               Memory recall and wiki pages before a turn; what an agent keeps after it
    events.py                  One event bus: run log, JSON log, append-only audit trail, live listener
    guards.py  workflow.py     Graph and hand-off guardrails; the versioned directive graph
    baton.py  outcomes.py      Baton, notes and case file; recording the final outcome in the ledger
  controls/                  Deterministic money controls: validation checks, policy ceiling, payment gate
  documents/                 Parsers for every format, plus LLM extraction (vision on PDFs) cross-checked against them
  knowledge/                 Memory banks (after Hindsight) and the shared wiki (after Karpathy's LLM Wiki)
  llm/                       The LLM protocol, one module per provider (Grok, Claude, offline), and a factory
  infra/                     SQLite repository, run store, mock bank, state resets
  api/                       FastAPI app factory, injected dependencies, the run queue, one router per resource
  cli/                       Argument handling, invoice-path resolution, rich rendering
  core/                      Config, structured JSON logging, ports (interfaces)
frontend/                    React + Vite + Tailwind UI
tests/                       Controls on all 20 invoices, guardrails vs. adversarial agents, memory/wiki rules, API, architecture contracts
docs/solution-brief.pdf      Three-page solution brief (source: docs/solution-brief.html)
scripts/export_snapshot.py   Exports the live DB to data/run-snapshot/ (SQLite copy + readable JSON/CSV/markdown)
data/invoices/               The 20 sample invoices
data/run-snapshot/           Database and readable results from the final run
```

How the SOLID principles show up:

| Principle | Where |
|---|---|
| **Single responsibility** | The old 330-line `roles.py` is five agent modules; the 550-line `server.py` is six routers plus a run queue; the orchestrator delegates routing, knowledge I/O and event publishing |
| **Open/closed** | Agents register themselves by role name and declare what they read (`reads_memory`, `reads_wiki`, `fallback_intents`). The orchestrator has no `if role == ...` branches. LLM providers plug in the same way |
| **Liskov substitution** | Every agent honours `AgentRole.run(tc) -> AgentTurn`; every provider (Grok, Claude, offline, the tests' scripted fake) honours `LLM` |
| **Interface segregation** | Agents get a small `AgentServices` bundle and per-turn `TurnContext`; the bank is a one-method `PaymentGateway`; the API reads only what each router needs |
| **Dependency inversion** | The orchestrator takes its stores, LLM factory, payment gateway, listener and audit sink as constructor arguments. The API injects the orchestrator with `Depends`, so tests use `dependency_overrides` instead of patching modules |

## Scope: what I cut, and why

I put the effort into what decides whether money moves: the controls, the guardrails around the agents, idempotent payments and
an audit trail. Breadth that the case didn't need, or that needs systems the case doesn't provide, was cut on purpose:

| Cut | Why | The path to production |
|---|---|---|
| Real bank integration | The brief specifies `mock_payment` | Pass the existing idempotency key to the bank; reconcile pending claims against statements |
| Three-way match (PO ↔ goods receipt ↔ invoice) | The case has no PO or receiving data | Stock on hand stands in for receipts (see Assumptions); match against a PO feed |
| Live FX rates | Offline by design | Mock rates, and every foreign-currency invoice is held for treasury to confirm |
| Acting on escalations in the UI | Escalations already park in a human queue with reasons | LangGraph `interrupt()` + a checkpointer, then feed human decisions back into precedents |
| Logins and roles | It's a local operator console | Settings and resets only accept local requests today; add SSO and roles |
| E-mail inbox connector | Files and uploads cover the case (`.eml` files are read as text) | An IMAP or Graph listener that drops attachments into the queue |
| Postgres and parallel workers | One SQLite writer keeps "never pay twice" simple | A durable job queue with N workers, partitioned per vendor |
| Eval suite against the live models | The 73 tests fake the LLM so they're fast and deterministic | A labelled eval set that gates every prompt, model or graph change |
| A rules-only fallback | The case asks for agents; a silent fallback would hide model failures | Kept cut: without a model, every case goes to a person |
