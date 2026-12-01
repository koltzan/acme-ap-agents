"""Acme AP: baton-passing multi-agent invoice pipeline (CLI).

  python main.py --invoice_path=data/invoices/invoice_1001.txt
  python main.py --invoice_path=data/invoices --reset-db           # the whole inbox
  python main.py --invoice_path=data/invoices/invoice_1003.txt --json

The web UI (run log, live baton view, directive-graph editor, memory and wiki) is served by `uvicorn server:app`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from invoice_agents.config import SETTINGS
from invoice_agents.db import init_db
from invoice_agents.logging_utils import configure_logging
from invoice_agents.pipeline import Orchestrator

SUPPORTED = {".txt", ".pdf", ".json", ".csv", ".xml", ".eml"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hand invoices to the agent desk: intake → validator → VP → audit → treasury.")
    ap.add_argument("--invoice_path", "--invoice-path", required=True, help="An invoice file or a folder of invoices")
    ap.add_argument("--reset-db", action="store_true", help="Recreate inventory.db (ledger, runs, memory, directive graph) from seed")
    ap.add_argument("--json", action="store_true", help="Print machine-readable results")
    ap.add_argument("--verbose", "-v", action="store_true", help="Also stream JSON logs to stderr")
    args = ap.parse_args(argv)

    log_file = configure_logging(SETTINGS.log_dir, verbose=args.verbose)
    init_db(SETTINGS.db_path, reset=args.reset_db)
    target = Path(args.invoice_path)
    files = sorted(p for p in target.iterdir() if p.suffix.lower() in SUPPORTED) if target.is_dir() else [target]
    if not files:
        print(f"No invoices found at {target}", file=sys.stderr)
        return 2

    if args.json:
        orch = Orchestrator(pay_fn=lambda vendor, amount: {"status": "success"})
        out = [r.model_dump(mode="json", by_alias=True, exclude={"case": {"raw_text"}}) for r in map(orch.process, files)]
        print(json.dumps(out if len(out) > 1 else out[0], indent=2, default=str))
        return 0

    from invoice_agents import render
    if not SETTINGS.xai_api_key:
        print("XAI_API_KEY is not set (.env). The agents reason with Grok; without it every case goes to the human queue.", file=sys.stderr)
    orch = Orchestrator(listener=render.live_event)
    mode = f"[green]Grok ({orch.model_label})[/]"
    render.console.rule(f"[bold]Acme AP agent desk[/] · {len(files)} invoice(s) · {mode}")
    results = []
    for f in files:
        render.console.print(f"\n[bold cyan]▶ {f.name}[/]")
        r = orch.process(f)
        results.append(r)
        render.render_result(r)
    if len(results) > 1:
        render.render_batch(results)
    render.console.print(f"[dim]Logs: {log_file.relative_to(Path.cwd()) if log_file.is_relative_to(Path.cwd()) else log_file} · run log + audit trail in inventory.db · UI: uvicorn server:app[/]")
    return 0 if all(r.decision != "error" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
