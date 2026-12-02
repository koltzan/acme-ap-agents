"""Command-line entry point: hand one invoice (or a folder) to the agent desk and print the results and structured logs.

  python main.py --invoice_path=data/invoices/invoice_1001.txt
  python main.py --invoice_path=data/invoices --reset-db           # the whole inbox
  python main.py --invoice_path=data/invoices/invoice_1003.txt --json
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Optional

from invoice_agents.cli.inputs import InvoiceNotFound, resolve
from invoice_agents.core.config import SETTINGS
from invoice_agents.core.observability import configure_logging
from invoice_agents.infra.db import init_db
from invoice_agents.orchestration.orchestrator import Orchestrator


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Hand invoices to the agent desk: intake → validator → VP → audit → treasury.")
    ap.add_argument("--invoice_path", "--invoice-path", required=True, help="An invoice file or a folder of invoices")
    ap.add_argument("--reset-db", action="store_true", help="Recreate inventory.db (ledger, runs, memory, directive graph) from seed")
    ap.add_argument("--json", action="store_true", help="Print machine-readable results only")
    ap.add_argument("--logs", action=argparse.BooleanOptionalAction, default=None,
                    help="Print each run's structured JSON log lines (default: on for one invoice, off for a folder)")
    ap.add_argument("--verbose", "-v", action="store_true", help="Also stream every JSON log line to stderr as it happens")
    return ap.parse_args(argv)


def run_log_lines(log_file: Path, run_id: str) -> list[dict]:
    """The structured log records for one run (the log file holds every run, one JSON object per line)."""
    out = []
    with log_file.open() as fh:
        for line in fh:
            if f'"run_id": "{run_id}"' in line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    try:
        target = resolve(args.invoice_path)
    except InvoiceNotFound as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not target.files:
        print(f"error: no invoices found in {args.invoice_path}", file=sys.stderr)
        return 2

    log_file = configure_logging(SETTINGS.log_dir, verbose=args.verbose)
    init_db(SETTINGS.db_path, reset=args.reset_db)

    if args.json:
        orch = Orchestrator()
        with contextlib.redirect_stdout(sys.stderr):   # keep stdout pure JSON (the mock bank prints "Paid ...")
            out = [r.model_dump(mode="json", by_alias=True, exclude={"case": {"raw_text"}}) for r in map(orch.process, target.files)]
        print(json.dumps(out if len(out) > 1 else out[0], indent=2, default=str))
        return 0 if all(r["decision"] != "error" for r in out) else 1

    from invoice_agents.cli import render
    show_logs = args.logs if args.logs is not None else len(target.files) == 1
    if target.note:
        render.console.print(f"[yellow]note:[/] {target.note}")
    orch = Orchestrator(listener=render.live_event)
    if not orch.llm_for(None).available:
        render.console.print("[yellow]No LLM API key is configured (.env). The agents need one; every case will go to the human queue.[/]")
    render.console.rule(f"[bold]Acme AP agent desk[/] · {len(target.files)} invoice(s) · [green]{orch.model_label}[/]")
    results = []
    for f in target.files:
        render.console.print(f"\n[bold cyan]▶ {f.name}[/]")
        r = orch.process(f)
        results.append(r)
        render.render_result(r)
        if show_logs:
            render.render_log_lines(run_log_lines(log_file, r.run_id), log_file)
    if len(results) > 1:
        render.render_batch(results)
    shown = log_file.relative_to(Path.cwd()) if log_file.is_relative_to(Path.cwd()) else log_file
    render.console.print(f"[dim]Structured logs: {shown} (JSON lines, one per event, keyed by run_id) · run log + audit trail in "
                         f"{SETTINGS.db_path.name} · UI: uvicorn server:app[/]")
    return 0 if all(r.decision != "error" for r in results) else 1
