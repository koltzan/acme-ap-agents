"""Export the live database as a shareable snapshot: data/run-snapshot/.

Writes a consistent copy of the SQLite file (ledger, runs and their event logs, agent memory, wiki, directive graph)
plus plain-text views of it, so the results can be read on GitHub without running anything.
Machine-specific absolute paths are rewritten to repo-relative ones.

    python scripts/export_snapshot.py [--batch BATCH_ID]
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from invoice_agents.core.config import SETTINGS  # noqa: E402

OUT = ROOT / "data" / "run-snapshot"


def scrub(db: Path) -> None:
    """Replace this machine's paths (e.g. /Users/<name>/...) with repo-relative ones in every plain text column."""
    roots = sorted({str(ROOT), str(ROOT.resolve()), str(Path.home())}, key=len, reverse=True)
    c = sqlite3.connect(db)
    tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'")]
    for t in tables:
        if "_fts" in t:
            continue
        for col in [r[1] for r in c.execute(f"PRAGMA table_info('{t}')") if (r[2] or "").upper() in ("TEXT", "")]:
            for i, r in enumerate(roots):
                c.execute(f'UPDATE "{t}" SET "{col}" = replace("{col}", ?, ?) WHERE instr("{col}", ?) > 0', (r, "." if i < len(roots) - 1 else "~", r))
    c.commit()
    c.execute("VACUUM")
    c.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", help="batch id to summarise (default: latest batch)")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "wiki").mkdir(exist_ok=True)
    db = OUT / "acme_ap.db"
    db.unlink(missing_ok=True)
    src = sqlite3.connect(SETTINGS.db_path)
    dst = sqlite3.connect(db)
    src.backup(dst)   # consistent copy even while WAL is active
    dst.close()
    src.close()
    scrub(db)

    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    batch = args.batch or c.execute("SELECT batch_id FROM runs WHERE batch_id IS NOT NULL AND batch_id != '' "
                                    "ORDER BY started_at DESC LIMIT 1").fetchone()[0]
    runs = []
    for r in c.execute("SELECT * FROM runs WHERE batch_id = ? ORDER BY source_file", (batch,)):
        case = (json.loads(r["result"] or "{}").get("case") or {})
        rep, pay = case.get("report") or {}, case.get("payment") or {}
        runs.append({
            "file": r["source_file"], "run_id": r["run_id"], "decision": case.get("final_decision") or r["decision"],
            "policy_ceiling": case.get("ceiling"), "invoice": r["invoice_number"], "vendor": r["vendor"],
            "amount_due_usd": (case.get("ctx") or {}).get("amount_due_usd"), "paid_usd": pay.get("amount_usd") if pay.get("status") == "paid" else 0,
            "payment": pay.get("message"), "hops": r["hops"], "model": r["llm_model"], "duration_s": round((r["duration_ms"] or 0) / 1000),
            "findings": [f"{f['severity']}: {f['code']}: {f['message']}" for f in rep.get("findings", [])],
            "vp_reasoning": case.get("reasoning"),
            "audit": [{"round": a.get("round"), "agrees": a.get("agrees"), "critique": a.get("critique")} for a in case.get("audit_rounds") or []],
        })
    (OUT / "results.json").write_text(json.dumps({"batch_id": batch, "runs": runs}, indent=2, default=str))

    with open(OUT / "ledger.csv", "w", newline="") as fh:
        rows = [dict(r) for r in c.execute("SELECT invoice_number, vendor, revision, total_usd, decision, paid_usd, source_file, processed_at "
                                             "FROM processed_invoices ORDER BY id")]
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["invoice_number"])
        w.writeheader()
        w.writerows(rows)

    memory = {t: [dict(r) for r in c.execute(f"SELECT * FROM {t}")] for t in ("memory_units", "memory_entities", "memory_mental_models", "memory_directives")}
    (OUT / "memory.json").write_text(json.dumps(memory, indent=2, default=str))

    for old in (OUT / "wiki").rglob("*.md"):
        old.unlink()
    for p in c.execute("SELECT slug, title, body, updated_by, revision FROM wiki_pages ORDER BY slug"):
        f = OUT / "wiki" / f"{p['slug']}.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"# {p['title']}\n\n_revision {p['revision']}, last edited by {p['updated_by']}_\n\n{p['body']}")

    paid = sum(r["paid_usd"] or 0 for r in runs)
    counts = {d: sum(1 for r in runs if r["decision"] == d) for d in ("approved", "escalated", "rejected")}
    print(f"snapshot of batch {batch}: {len(runs)} runs, {counts}, paid ${paid:,.2f} -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
