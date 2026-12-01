import { useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Clock, Cpu, GitBranch, Route } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, money, streamRun } from '../api'
import { BatonGraph, type BatonState } from '../components/BatonGraph'
import { EventFeed } from '../components/EventFeed'
import { AgentAvatar, Badge, card, DecisionPill, Empty, ROLE_STYLE, SectionTitle, Skeleton } from '../components/ui'
import type { RunEvent, RunResult } from '../types'

const VERDICT: Record<string, [string, string]> = {
  approved: ['✅ Approved and paid', 'border-emerald-500 bg-emerald-500/10'],
  rejected: ['⛔ Rejected: nothing paid', 'border-red-500 bg-red-500/10'],
  escalated: ['⏸️ Held for a human approver', 'border-amber-500 bg-amber-500/10'],
  error: ['⚠️ Could not process', 'border-purple-500 bg-purple-500/10'],
}
const SEV: Record<string, string> = { error: 'bg-red-500', warning: 'bg-amber-500', info: 'bg-sky-400' }

export default function RunDetailPage() {
  const { id } = useParams()
  const qc = useQueryClient()
  const run = useQuery({ queryKey: ['run', id], queryFn: () => api.run(id!), refetchInterval: (q) => (q.state.data?.status === 'running' || q.state.data?.status === 'queued' ? 1500 : false) })
  const graphV = run.data?.graph_version
  const graph = useQuery({ queryKey: ['directive-version', graphV], queryFn: () => (graphV ? api.directiveVersion(graphV) : api.directives()), enabled: run.isSuccess })
  const [events, setEvents] = useState<RunEvent[]>([])

  useEffect(() => {
    if (!id) return
    setEvents([])
    let stop = () => {}
    api.events(id).then((initial) => {
      setEvents(initial)
      if (!initial.some((e) => e.type === 'run_finished')) {
        stop = streamRun(id, (ev) => {
          setEvents((prev) => (prev.some((p) => p.seq === ev.seq) ? prev : [...prev, ev]))
          if (ev.type === 'run_finished') {
            qc.invalidateQueries({ queryKey: ['run', id] })
            qc.invalidateQueries({ queryKey: ['runs'] })
          }
        })
      }
    })
    return () => stop()
  }, [id, qc])

  const baton: BatonState = useMemo(() => {
    const s: BatonState = { holder: null, visited: {}, traversed: {}, terminal: null }
    for (const e of events) {
      if (e.type === 'baton_received') { s.holder = e.agent; s.visited![e.agent!] = e.data.turn }
      if (e.type === 'baton_passed') { s.holder = null; const k = `${e.agent}>${e.data.to}:${e.data.intent}`; s.traversed![k] = (s.traversed![k] ?? 0) + 1 }
      if (e.type === 'run_closed') s.terminal = e.data.terminal
    }
    return s
  }, [events])

  if (run.isLoading) return <div className="p-6"><Skeleton className="h-64 rounded-xl" /></div>
  if (!run.data) return <div className="p-6"><Empty title="Run not found" /></div>
  const r = run.data
  const res = r.result
  const live = r.status === 'running' || r.status === 'queued'
  const who = Object.fromEntries((graph.data?.graph.nodes ?? []).map((n) => [n.id, { title: n.title, role: n.role }]))

  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-4 px-6 py-5">
      <div className={clsx(card, 'flex flex-wrap items-center gap-x-5 gap-y-2 px-5 py-3.5')}>
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">Run {r.run_id}</div>
          <div className="text-lg font-semibold text-gray-900 dark:text-white">{r.invoice_number ?? r.source_file} <span className="text-sm font-normal text-gray-500">{r.vendor}</span></div>
        </div>
        <DecisionPill decision={r.decision} status={r.status} />
        <Meta icon={<span className="text-xs">💲</span>} label="Payable" value={money(r.amount_usd)} />
        <Meta icon={<Route className="h-3 w-3" />} label="Baton passes" value={String(r.hops ?? 0)} />
        <Meta icon={<Clock className="h-3 w-3" />} label="Duration" value={r.duration_ms ? `${(r.duration_ms / 1000).toFixed(1)} s` : '…'} />
        <Meta icon={<Cpu className="h-3 w-3" />} label="Engine" value={r.llm_model} mono />
        <Meta icon={<GitBranch className="h-3 w-3" />} label="Directive graph" value={r.graph_version ? `v${r.graph_version}` : '…'} />
        <span className="ml-auto font-mono text-[11px] text-gray-400">{r.source_file}</span>
      </div>

      {graph.data ? <BatonGraph graph={graph.data.graph} baton={baton} height={300} /> : <Skeleton className="h-[300px] rounded-xl" />}

      <div className="grid min-h-0 grid-cols-1 gap-4 lg:grid-cols-[1fr_minmax(360px,440px)]">
        <div className="order-2 flex min-w-0 flex-col gap-4 lg:order-1">
          {res ? <Outcome res={res} /> : <Empty title="The case file fills in as the baton moves" sub="Extraction, findings, the decision and the payment land here when the run closes." />}
        </div>
        <div className="order-1 h-[560px] lg:sticky lg:top-4 lg:order-2 lg:h-[calc(100vh-120px)]">
          <EventFeed events={events} who={who} live={live} />
        </div>
      </div>
    </div>
  )
}

function Meta({ icon, label, value, mono }: { icon: React.ReactNode; label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wide text-gray-400">{icon}{label}</div>
      <div className={clsx('text-sm font-semibold tabular-nums text-gray-800 dark:text-gray-100', mono && 'font-mono text-xs')}>{value}</div>
    </div>
  )
}

function Outcome({ res }: { res: RunResult }) {
  const c = res.case
  const inv = c.extraction?.invoice
  const [title, tone] = VERDICT[res.decision ?? 'error'] ?? VERDICT.error
  const sorted = [...(c.report?.findings ?? [])].sort((a, b) => ['error', 'warning', 'info'].indexOf(a.severity) - ['error', 'warning', 'info'].indexOf(b.severity))
  return (
    <div className="flex flex-col gap-4">
      <div className={clsx('rounded-xl border-l-[6px] px-5 py-3.5', tone)}>
        <div className="text-[15px] font-semibold text-gray-900 dark:text-white">{title} · {money(c.payment?.amount_usd ?? c.ctx?.amount_due_usd)}</div>
        <p className="mt-1 text-sm text-gray-700 dark:text-gray-300">{c.reasoning || res.baton.error}</p>
        {c.payment && <p className="mt-1 text-xs text-gray-500">💸 {c.payment.message}{c.payment.reference ? ` · ref ${c.payment.reference}` : ''}</p>}
      </div>

      <div className="grid grid-cols-1 gap-4 2xl:grid-cols-2">
        <div className={clsx(card, 'p-4')}>
          <SectionTitle right={c.extraction && <Badge>{c.extraction.method} · .{c.extraction.source_format}</Badge>}>Extracted invoice</SectionTitle>
          {inv ? (
            <>
              <dl className="grid grid-cols-[90px_1fr] gap-y-1 text-xs">
                <dt className="text-gray-400">Vendor</dt><dd className="font-medium">{inv.vendor ?? <span className="text-red-600">missing</span>}{inv.vendor_address && <span className="block text-gray-400">{inv.vendor_address}</span>}</dd>
                <dt className="text-gray-400">Issued / due</dt><dd>{inv.invoice_date ?? '—'} → {inv.due_date ?? inv.due_date_raw ?? <span className="text-red-600">missing</span>}</dd>
                <dt className="text-gray-400">Total</dt><dd className="font-medium tabular-nums">{inv.total?.toLocaleString(undefined, { minimumFractionDigits: 2 })} {inv.currency}{inv.revision && <Badge tone="amber" className="ml-2 !text-[10px]">rev {inv.revision}</Badge>}</dd>
                <dt className="text-gray-400">Terms</dt><dd>{inv.payment_terms ?? '—'}</dd>
              </dl>
              <table className="mt-3 w-full text-xs">
                <thead><tr className="border-b border-gray-200 text-left text-[10px] uppercase tracking-wide text-gray-400 dark:border-gray-800"><th className="py-1">Item</th><th>SKU</th><th className="text-right">Qty</th><th className="text-right">Unit</th><th className="pl-2">Note</th></tr></thead>
                <tbody>
                  {inv.line_items.map((li, i) => (
                    <tr key={i} className="even:bg-gray-50 dark:even:bg-gray-950/40">
                      <td className="py-1">{li.item}</td>
                      <td>{li.sku ? <span className="font-mono text-[11px]">{li.sku}</span> : <span className="text-red-600">unknown</span>}</td>
                      <td className={clsx('text-right tabular-nums', li.quantity <= 0 && 'text-red-600')}>{li.quantity}</td>
                      <td className="text-right tabular-nums">{li.unit_price?.toFixed(2) ?? '—'}</td>
                      <td className="pl-2 text-gray-500">{li.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {c.extraction!.corrections.length > 0 && <p className="mt-2 text-[11px] italic text-gray-400">↻ {c.extraction!.corrections.join(' · ')}</p>}
            </>
          ) : <Empty title="Nothing extracted" />}
        </div>

        <div className={clsx(card, 'p-4')}>
          <SectionTitle right={c.report && <span className="text-[11px] text-gray-400">fraud signals {c.report.fraud_score}</span>}>Validation findings</SectionTitle>
          <ul className="space-y-1.5">
            {sorted.map((f, i) => (
              <li key={i} className="flex gap-2 text-xs">
                <span className={clsx('mt-1 h-1.5 w-1.5 shrink-0 rounded-full', SEV[f.severity])} />
                <span><span className="font-mono text-[10px] text-gray-400">{f.check}</span> <span className="text-gray-800 dark:text-gray-200">{f.message}</span></span>
              </li>
            ))}
            {c.report && !sorted.length && <li className="text-xs text-emerald-700">Every check passed.</li>}
          </ul>
          {c.report?.summary && <p className="mt-3 border-t border-gray-100 pt-2 text-xs italic text-gray-500 dark:border-gray-800">{c.report.summary}</p>}
        </div>
      </div>

      <div className={clsx(card, 'p-4')}>
        <SectionTitle right={c.ceiling && <span className="text-[11px] text-gray-400">hard-policy ceiling: <b>{c.ceiling}</b></span>}>VP ⇄ Internal Audit</SectionTitle>
        <div className="space-y-2">
          {c.audit_rounds.map((a) => (
            <div key={a.round} className="grid grid-cols-1 gap-2 md:grid-cols-2">
              <div className="rounded-lg border border-blue-200 bg-blue-50/60 px-3 py-2 dark:border-blue-900/50 dark:bg-blue-950/30">
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-blue-800 dark:text-blue-300"><AgentAvatar role="approver" title="VP" size="sm" /> VP · round {a.round} · proposes <DecisionPill decision={a.proposal} size="xs" /></div>
                <p className="text-xs text-gray-700 dark:text-gray-300">{a.reasoning}</p>
              </div>
              <div className={clsx('rounded-lg border px-3 py-2', a.critic_agrees ? 'border-emerald-200 bg-emerald-50/60 dark:border-emerald-900/50 dark:bg-emerald-950/30' : 'border-red-200 bg-red-50/60 dark:border-red-900/50 dark:bg-red-950/30')}>
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold"><AgentAvatar role="auditor" title="Audit" size="sm" /> Internal Audit {a.critic_agrees ? '✅ signs off' : '❌ objects'}</div>
                <p className="text-xs text-gray-700 dark:text-gray-300">{a.critique}</p>
              </div>
            </div>
          ))}
          {!c.audit_rounds.length && <p className="text-xs text-gray-400">Audit never received the baton on this run.</p>}
        </div>
        {c.ceiling_reasons.length > 0 && <p className="mt-2 text-[11px] text-gray-400">Ceiling reasons: {c.ceiling_reasons.join('; ')}</p>}
      </div>

      <div className={clsx(card, 'p-4')}>
        <SectionTitle>Hops</SectionTitle>
        <table className="w-full text-xs">
          <thead><tr className="border-b border-gray-200 text-left text-[10px] uppercase tracking-wide text-gray-400 dark:border-gray-800"><th className="py-1">#</th><th>Agent</th><th>Handed to</th><th className="text-right">ms</th><th className="text-right">LLM calls</th><th className="text-right">tokens</th><th className="text-right">recalled</th><th>retained</th><th>guard</th></tr></thead>
          <tbody>
            {res.baton.trail.map((h) => (
              <tr key={h.seq} className="border-b border-gray-100 align-top dark:border-gray-800/60">
                <td className="py-1.5 tabular-nums text-gray-400">{h.seq}</td>
                <td className={clsx('font-medium', ROLE_STYLE[h.role]?.text)}>{h.title}</td>
                <td><span className="font-mono text-[11px]">{h.guard.final_to}</span> <span className="text-gray-400">({h.guard.final_intent})</span></td>
                <td className="text-right tabular-nums">{h.ms}</td>
                <td className="text-right tabular-nums">{h.llm_calls.length}</td>
                <td className="text-right tabular-nums">{h.llm_calls.reduce((s, c) => s + (c.prompt_tokens ?? 0) + (c.completion_tokens ?? 0), 0) || '—'}</td>
                <td className="text-right tabular-nums">{h.recalled}</td>
                <td className="max-w-[220px] truncate text-gray-500" title={h.retained.join('\n')}>{h.retained.length ? `${h.retained.length} fact(s)` : '—'}</td>
                <td>{h.guard.allowed ? <span className="text-emerald-600">ok</span> : <span className="text-amber-600" title={h.guard.reason}>redirected</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] text-gray-400">Run another: <Link to="/" className="text-blue-600 hover:underline">back to the inbox</Link></p>
      </div>
    </div>
  )
}
