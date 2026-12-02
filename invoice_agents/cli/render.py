"""Rich console rendering for the CLI."""
from __future__ import annotations

import json

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from invoice_agents.orchestration.orchestrator import RunResult

console = Console()
DECISION = {"approved": ("✔ APPROVED", "green"), "rejected": ("✘ REJECTED", "red"), "escalated": ("⏸ HELD FOR HUMAN", "yellow"), "error": ("! ERROR", "magenta")}
ICON = {"intake": "📄", "validator": "🔍", "approver": "⚖️ ", "auditor": "🕵️ ", "treasury": "💸"}
SEV = {"error": "red", "warning": "yellow", "info": "cyan"}


def live_event(ev: dict) -> None:
    d, t = ev["data"], ev["type"]
    if t == "baton_passed":
        note = d.get("note", {})
        console.print(f"  [bold]{ev['agent']:>9}[/] → [bold]{d['to']:<9}[/] [dim]{d['intent']:<11} {d['ms']:>5} ms[/]  {note.get('body', '')[:110]}")
    elif t == "guard_redirect":
        console.print(f"  [yellow]🛡  guard redirect:[/] {d['reason']}")
    elif t == "guard_clamp":
        console.print(f"  [yellow]🛡  policy clamp:[/] {d['proposed']} → {d['ceiling']}")
    elif t == "memory_retained":
        console.print(f"  [green]🧠 {ev['agent']} remembered:[/] [dim]{' | '.join(d['facts'])[:140]}[/]")
    elif t in ("agent_error", "run_error"):
        console.print(f"  [magenta]⚠ {d.get('error')}[/]")


def render_log_lines(records: list[dict], log_file) -> None:
    """The run's structured log, one JSON object per line. For reading on screen the event and agent come first and the
    run_id (shown in the header) is dropped; the log file itself keeps every field. Long lines are cut to fit."""
    run_id = records[0].get("run_id") if records else "-"
    console.print(f"[bold]Structured log[/] [dim]({len(records)} records for run {run_id}; full records in {log_file.name})[/]")
    for rec in records:
        rest = {k: v for k, v in rec.items() if k not in ("ts", "level", "logger", "run_id", "event", "agent")}
        view = {"t": rec.get("ts", "")[11:23], "event": rec.get("event"), **({"agent": rec["agent"]} if rec.get("agent") else {}),
                **({"level": rec["level"]} if rec.get("level") not in (None, "info") else {}), **rest}
        console.print(Text(json.dumps(view, default=str), style="dim"), no_wrap=True, overflow="ellipsis")


def render_result(r: RunResult) -> None:
    label, colour = DECISION.get(r.decision or "error", DECISION["error"])
    c = r.case
    if not c.extraction:
        console.print(Panel(r.baton.error or "failed", title=r.source_file, border_style="magenta"))
        return
    inv = c.extraction.invoice
    head = Table.grid(padding=(0, 2))
    head.add_column(style="dim"); head.add_column()
    head.add_row("Invoice", f"[bold]{inv.invoice_number or '—'}[/]  {inv.vendor or '[red]no vendor[/]'}")
    head.add_row("Total", f"{inv.total:,.2f} {inv.currency}" if inv.total is not None else "—")
    head.add_row("Baton", " → ".join(f"{ICON.get(h.role, '')}{h.agent}{'' if h.guard.allowed else '[yellow]![/]'}" for h in r.baton.trail) + f" → {r.status}")
    ft = Table(box=box.SIMPLE_HEAD, show_edge=False)
    ft.add_column("Sev", width=7); ft.add_column("Finding")
    for f in sorted(c.report.findings if c.report else [], key=lambda f: ["error", "warning", "info"].index(f.severity.value)):
        ft.add_row(f"[{SEV[f.severity.value]}]{f.severity.value}[/]", f.message)
    parts = [head, ft, Text(f"Decision: {c.reasoning}", style="italic")]
    for a in c.audit_rounds:
        parts.append(Text(f"Audit round {a.round}: {'signs off' if a.critic_agrees else 'objects'}: {a.critique}", style="green" if a.critic_agrees else "red"))
    if c.payment:
        parts.append(Text(c.payment.message, style="bold " + colour))
    console.print(Panel(Group(*parts), title=f"[bold {colour}]{label}[/]  {r.source_file}", subtitle=f"run {r.run_id} · {r.llm_model} · graph v{r.graph_version} · {r.duration_ms} ms", border_style=colour))


def render_batch(results: list[RunResult]) -> None:
    t = Table(title="Batch summary", box=box.ROUNDED)
    for col in ["File", "Invoice", "Vendor", "Payable", "Outcome", "Passes"]:
        t.add_column(col, justify="right" if col in ("Payable", "Passes") else "left")
    counts: dict[str, int] = {}
    paid = 0.0
    for r in results:
        counts[r.decision or "error"] = counts.get(r.decision or "error", 0) + 1
        paid += (r.case.payment.amount_usd or 0) if r.case.payment and r.case.payment.status == "paid" else 0
        inv = r.case.extraction.invoice if r.case.extraction else None
        amt = r.case.ctx.amount_due_usd if r.case.ctx else None
        label, colour = DECISION.get(r.decision or "error", DECISION["error"])
        t.add_row(r.source_file, inv.invoice_number if inv else "—", (inv.vendor or "—")[:28] if inv else "—",
                  f"{amt:,.2f}" if amt is not None else "—", f"[{colour}]{r.decision}[/]", str(r.baton.hops))
    console.print(t)
    n = len(results) or 1
    console.print(f"[bold]{len(results)}[/] invoices · [green]{counts.get('approved', 0)} approved (${paid:,.2f} paid)[/] · "
                  f"[yellow]{counts.get('escalated', 0)} held[/] · [red]{counts.get('rejected', 0)} rejected[/] · "
                  f"straight-through {(counts.get('approved', 0) + counts.get('rejected', 0)) / n:.0%}")
