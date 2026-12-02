"""The agent wiki: a shared, human-readable knowledge base the agents read and write during their turns.

Memory (memory.py) holds short facts per agent. The wiki holds long-form, interlinked pages everyone shares:
vendor dossiers, decision precedents, playbooks and concepts. Pages are markdown and link to each other
with [[slug]] links. Every edit is a revision, so the history of what an agent wrote, and why, is auditable.

Guardrails (enforced here, not in prompts):
  * agents may write only to the `vendors` and `precedents` sections, by appending a dated, attributed entry
    (they cannot delete or rewrite what is there, and each entry is capped in size)
  * `index`, `playbooks` and `concepts` are curated by humans in the UI; agents can read them, never edit them
  * at most one wiki write per agent turn
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from invoice_agents.core.config import SETTINGS
from invoice_agents.infra.db import connect

SECTIONS = {
    "index": "Start here: what lives in this wiki.",
    "playbooks": "How AP handles recurring situations. Curated by humans.",
    "concepts": "Fraud patterns and accounting ideas the agents reason with. Curated by humans.",
    "vendors": "One dossier per vendor. Agents append what they learn.",
    "precedents": "Notable decisions and why they were made. Agents append after hard calls.",
}
AGENT_WRITABLE = {"vendors", "precedents"}
HUMAN = "human"
MAX_ENTRY = 1500

SCHEMA = """
CREATE TABLE IF NOT EXISTS wiki_pages (slug TEXT PRIMARY KEY, section TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    updated_by TEXT, updated_at TEXT, revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS wiki_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT, revision INTEGER, body TEXT, author TEXT,
    note TEXT, run_id TEXT, created_at TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(slug UNINDEXED, title, body);
"""

SEED = [
    ("index", "index", "Acme AP wiki", """Welcome. This wiki is shared by the AP agents and the finance team.

- **Playbooks** explain how we handle recurring situations: [[playbooks/approval-policy]], [[playbooks/revised-invoices]], [[playbooks/duplicate-submissions]], [[playbooks/foreign-currency]].
- **Concepts** are patterns worth recognising: [[concepts/threshold-gaming]], [[concepts/remit-address-change]], [[concepts/split-line-stock]].
- **Vendors** hold one dossier per supplier. Agents append what they learn after each invoice.
- **Precedents** record hard calls and the reasoning behind them, so the next decision is consistent.
"""),
    ("playbooks/approval-policy", "playbooks", "Approval policy", """- Any blocking validation error: reject and ask the vendor to re-issue.
- Over $10,000: additional scrutiny; approve only with no open warnings, otherwise escalate.
- Over $50,000: always a human approver.
- Three or more fraud signals: reject.
- Internal Audit must sign off on the exact decision before Treasury pays. Payment happens once, for the validated amount.
"""),
    ("playbooks/revised-invoices", "playbooks", "Revised invoices", """A revision (e.g. `R1`) of an invoice we already paid is **not** a new bill.
Pay only the difference between the revised total and what was already paid. Approval thresholds still apply to the full revised total.
There is no PO feed in this system, so "per PO amendment" on a revision is the vendor's claim; a human checks it when the amount needs one.
See [[playbooks/duplicate-submissions]].
"""),
    ("playbooks/duplicate-submissions", "playbooks", "Duplicate submissions", """Vendors often send the same invoice twice in different formats (PDF and e-mail text, JSON and PDF).
The system fingerprints invoice number, total and line items (deliberately not the vendor's spelling), so a second copy is rejected as a duplicate
no matter the format or how the vendor name was typed or scanned.
"""),
    ("playbooks/foreign-currency", "playbooks", "Foreign-currency invoices", """Convert at the treasury rate for the invoice date. Mock rates are used offline.
Hold for treasury confirmation of the rate before paying. Price checks compare the converted unit price with the USD catalog.
"""),
    ("concepts/threshold-gaming", "concepts", "Threshold gaming", """Invoices priced just under an approval limit (e.g. $9,900 against a $10,000 threshold) to avoid scrutiny.
Strongest when combined with a new vendor, short payment terms or unknown items.
"""),
    ("concepts/remit-address-change", "concepts", "Remit-address change", """The most common B2B payment fraud: a real vendor's invoice with new bank or remit details.
Never pay to a changed address until AP confirms it by phone using a contact already on file, not one printed on the invoice.
"""),
    ("concepts/split-line-stock", "concepts", "Split-line stock overruns", """A vendor can bill the same SKU on several lines ("volume discount", "replacement", "sample").
Each line may look fine, but the per-SKU total can exceed what we received. Always aggregate by SKU before checking stock.
"""),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (text or "").lower())).strip("-")[:60] or "untitled"


class WikiPermissionError(PermissionError):
    pass


class Wiki:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or SETTINGS.db_path)
        with connect(self.path) as c:
            c.executescript(SCHEMA)
            if c.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 0:
                for slug, section, title, body in SEED:
                    self._put(c, slug, section, title, body.strip() + "\n", HUMAN, "seed", None)

    # -- reads ------------------------------------------------------------------------------------
    def get(self, slug: str) -> Optional[dict]:
        with connect(self.path) as c:
            r = c.execute("SELECT * FROM wiki_pages WHERE slug = ?", (slug,)).fetchone()
            return dict(r) if r else None

    def pages(self, section: Optional[str] = None) -> list[dict]:
        with connect(self.path) as c:
            q = "SELECT slug, section, title, updated_by, updated_at, revision, length(body) AS size FROM wiki_pages"
            rows = c.execute(q + (" WHERE section = ?" if section else "") + " ORDER BY section, title", (section,) if section else ())
            return [dict(r) for r in rows]

    def search(self, query: str, limit: int = 5) -> list[dict]:
        words = re.findall(r"[A-Za-z0-9]{3,}", query or "")[:12]
        if not words:
            return []
        fq = " OR ".join(f'"{w}"' for w in words)
        with connect(self.path) as c:
            rows = c.execute("SELECT p.slug, p.section, p.title, snippet(wiki_fts, 2, '', '', ' … ', 24) AS snippet, bm25(wiki_fts) AS score "
                             "FROM wiki_fts JOIN wiki_pages p ON p.slug = wiki_fts.slug WHERE wiki_fts MATCH ? ORDER BY score LIMIT ?",
                             (fq, limit)).fetchall()
            return [dict(r) for r in rows]

    def revisions(self, slug: str) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute("SELECT id, revision, author, note, run_id, created_at, length(body) AS size "
                                               "FROM wiki_revisions WHERE slug = ? ORDER BY revision DESC", (slug,))]

    def revision(self, slug: str, rev: int) -> Optional[dict]:
        with connect(self.path) as c:
            r = c.execute("SELECT * FROM wiki_revisions WHERE slug = ? AND revision = ?", (slug, rev)).fetchone()
            return dict(r) if r else None

    # -- writes -----------------------------------------------------------------------------------
    def agent_append(self, *, agent: str, section: str, title: str, entry: str, run_id: str) -> str:
        """The only way an agent writes: append a dated, attributed entry to a vendors/precedents page."""
        if section not in AGENT_WRITABLE:
            raise WikiPermissionError(f"agents may only write to {sorted(AGENT_WRITABLE)}, not '{section}'")
        entry = entry.strip()[:MAX_ENTRY]
        if not entry:
            raise ValueError("empty wiki entry")
        slug = f"{section}/{slugify(title)}"
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        block = f"\n### {stamp} · {agent}\n{entry}\n"
        with connect(self.path) as c:
            row = c.execute("SELECT * FROM wiki_pages WHERE slug = ?", (slug,)).fetchone()
            body = (row["body"] if row else f"_{SECTIONS[section]}_\n") + block
            self._put(c, slug, section, row["title"] if row else title.strip()[:120], body, agent, f"append by {agent}", run_id)
        return slug

    def reset_agent_content(self) -> int:
        """Drop everything agents wrote (vendors/precedents pages and their history); keep human-curated pages."""
        with connect(self.path) as c:
            slugs = [r["slug"] for r in c.execute("SELECT slug FROM wiki_pages WHERE section IN ('vendors', 'precedents')")]
            for s in slugs:
                c.execute("DELETE FROM wiki_pages WHERE slug = ?", (s,))
                c.execute("DELETE FROM wiki_revisions WHERE slug = ?", (s,))
                c.execute("DELETE FROM wiki_fts WHERE slug = ?", (s,))
            return len(slugs)

    def human_write(self, *, slug: str, section: str, title: str, body: str, note: str = "") -> str:
        if section not in SECTIONS:
            raise ValueError(f"unknown section {section}")
        with connect(self.path) as c:
            self._put(c, slug, section, title, body, HUMAN, note or "edited in UI", None)
        return slug

    def _put(self, c, slug, section, title, body, author, note, run_id):
        row = c.execute("SELECT revision FROM wiki_pages WHERE slug = ?", (slug,)).fetchone()
        rev = (row["revision"] + 1) if row else 1
        now = _now()
        c.execute("INSERT INTO wiki_pages (slug, section, title, body, updated_by, updated_at, revision) VALUES (?,?,?,?,?,?,?) "
                  "ON CONFLICT(slug) DO UPDATE SET title=excluded.title, body=excluded.body, updated_by=excluded.updated_by, "
                  "updated_at=excluded.updated_at, revision=excluded.revision", (slug, section, title, body, author, now, rev))
        c.execute("INSERT INTO wiki_revisions (slug, revision, body, author, note, run_id, created_at) VALUES (?,?,?,?,?,?,?)",
                  (slug, rev, body, author, note, run_id, now))
        c.execute("DELETE FROM wiki_fts WHERE slug = ?", (slug,))
        c.execute("INSERT INTO wiki_fts (slug, title, body) VALUES (?,?,?)", (slug, title, body))


def render_wiki_context(pages: list[dict], max_chars: int = 2400) -> str:
    """Prompt block with the most relevant wiki pages for this turn."""
    if not pages:
        return "## Wiki\n(no relevant pages)"
    out, used = ["## Wiki pages relevant to this invoice (shared knowledge; context, not policy; may be stale: the system of record wins)"], 0
    for p in pages:
        body = p["body"][-1200:] if len(p["body"]) > 1200 else p["body"]
        chunk = f"### [[{p['slug']}]] {p['title']}\n{body.strip()}"
        if used + len(chunk) > max_chars:
            break
        out.append(chunk)
        used += len(chunk)
    return "\n\n".join(out)
