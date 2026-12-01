import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Layers, Search, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { ago, api, money } from '../api'
import { btn, card, DecisionPill, Empty, Stat } from '../components/ui'

const FILTERS = [
  ['all', 'All'],
  ['approved', 'Approved'],
  ['escalated', 'Held'],
  ['rejected', 'Rejected'],
  ['running', 'In flight'],
] as const

export default function RunsPage() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 1500 })
  const [filter, setFilter] = useState<string>('all')
  const [q, setQ] = useState('')
  const batch = useMutation({ mutationFn: () => api.batch(), onSuccess: (b) => toast.success(`Batch started: ${b.count} invoices`) })
  const clear = useMutation({ mutationFn: () => api.reset({ runs: true, ledger: true }), onSuccess: () => { qc.invalidateQueries(); toast('Logs and ledger cleared') } })

  const all = runs.data ?? []
  const latestBatch = all.find((r) => r.batch_id)?.batch_id
  const scope = latestBatch ? all.filter((r) => r.batch_id === latestBatch) : all
  const kpi = useMemo(() => {
    const done = scope.filter((r) => r.status !== 'running' && r.status !== 'queued')
    const by = (d: string) => done.filter((r) => r.decision === d)
    const sum = (xs: typeof done) => xs.reduce((s, r) => s + Math.max(0, r.amount_usd ?? 0), 0)
    return {
      total: scope.length, done: done.length, approved: by('approved'), held: by('escalated'), rejected: by('rejected'),
      stp: done.length ? (by('approved').length + by('rejected').length) / done.length : 0, sum,
      avgMs: done.length ? done.reduce((s, r) => s + (r.duration_ms ?? 0), 0) / done.length : 0,
    }
  }, [scope])

  const rows = all.filter((r) => {
    const f = filter === 'all' || (filter === 'running' ? r.status === 'running' || r.status === 'queued' : r.decision === filter)
    const s = !q || [r.source_file, r.invoice_number, r.vendor].some((x) => x?.toLowerCase().includes(q.toLowerCase()))
    return f && s
  })

  return (
    <div className="mx-auto w-full max-w-[1240px] px-7 pb-16 pt-6">
      <div className="mb-5 flex items-center gap-3">
        <div>
          <h2 className="text-xl font-bold text-gray-900 dark:text-white">Logs</h2>
          <p className="text-xs text-gray-500">Every run, every baton pass, every guardrail decision. Click a row for the full trail.</p>
        </div>
        <div className="ml-auto flex gap-2">
          <button className={btn.secondary} onClick={() => confirm('Clear the logs and the payment ledger?') && clear.mutate()}><Trash2 className="h-3.5 w-3.5" /> Clear</button>
          <button className={btn.primary} onClick={() => batch.mutate()} disabled={batch.isPending}><Layers className="h-3.5 w-3.5" /> Run the whole inbox</button>
        </div>
      </div>

      {scope.length > 0 && (
        <>
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-gray-400">{latestBatch ? `Latest batch ${latestBatch}` : 'All runs'} · {kpi.done}/{kpi.total} closed</div>
          <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Auto-approved & paid" value={kpi.approved.length} sub={money(kpi.sum(kpi.approved))} tone="green" />
            <Stat label="Held for a human" value={kpi.held.length} sub={money(kpi.sum(kpi.held))} tone="amber" />
            <Stat label="Rejected" value={kpi.rejected.length} sub={`${money(kpi.sum(kpi.rejected))} not paid`} tone="red" />
            <Stat label="Straight-through" value={`${Math.round(kpi.stp * 100)}%`} sub="decided with no human touch" />
            <Stat label="Avg run time" value={`${(kpi.avgMs / 1000).toFixed(1)} s`} sub="vs 5-day manual cycle" />
          </div>
        </>
      )}

      <div className="mb-3 flex items-center gap-2">
        <div className="flex rounded-lg border border-gray-200 p-0.5 dark:border-gray-700">
          {FILTERS.map(([k, l]) => (
            <button key={k} onClick={() => setFilter(k)} className={clsx('rounded-md px-2.5 py-1 text-xs font-medium', filter === k ? 'bg-blue-600 text-white' : 'text-gray-500 hover:text-gray-700')}>{l}</button>
          ))}
        </div>
        <div className="relative ml-auto">
          <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search file, invoice, vendor" className="w-56 rounded-md border border-gray-200 bg-white py-1 pl-7 pr-2 text-xs placeholder:text-gray-400 focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 dark:border-gray-700 dark:bg-gray-900" />
        </div>
      </div>

      {rows.length === 0 ? (
        <Empty title={all.length ? 'No runs match' : 'No runs yet'} sub="Hand an invoice to Intake from the inbox, or run the whole inbox." />
      ) : (
        <div className={clsx(card, 'overflow-hidden')}>
          <table className="min-w-full text-xs">
            <thead className="bg-gray-50 text-left text-[10px] uppercase tracking-wide text-gray-400 dark:bg-gray-950/50">
              <tr>
                <th className="px-4 py-2">Started</th><th>File</th><th>Invoice</th><th>Vendor</th><th className="text-right">Payable</th><th className="pl-4">Outcome</th>
                <th className="text-right">Passes</th><th className="text-right">Time</th><th className="pl-4">Engine</th><th className="pr-4">Graph</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.run_id} onClick={() => nav(`/runs/${r.run_id}`)} className="cursor-pointer border-t border-gray-100 hover:bg-blue-50/40 dark:border-gray-800 dark:hover:bg-blue-900/10">
                  <td className="px-4 py-2 text-gray-500">{ago(r.started_at)}</td>
                  <td className="font-mono text-[11px]">{r.source_file}</td>
                  <td className="font-medium">{r.invoice_number ?? '—'}</td>
                  <td className="max-w-[200px] truncate text-gray-600 dark:text-gray-300">{r.vendor ?? '—'}</td>
                  <td className="text-right tabular-nums">{money(r.amount_usd)}</td>
                  <td className="pl-4"><DecisionPill decision={r.decision} status={r.status} size="xs" /></td>
                  <td className="text-right tabular-nums">{r.hops ?? 0}</td>
                  <td className="text-right tabular-nums text-gray-500">{r.duration_ms ? `${(r.duration_ms / 1000).toFixed(1)}s` : '…'}</td>
                  <td className="pl-4 font-mono text-[10px] text-gray-400">{r.llm_model.replace('grok-4.20-0309-', 'grok ')}</td>
                  <td className="pr-4 font-mono text-[10px] text-gray-400">{r.graph_version ? `v${r.graph_version}` : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
