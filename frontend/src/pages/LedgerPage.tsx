import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { useState } from 'react'
import { api, money } from '../api'
import { card, DecisionPill, Empty } from '../components/ui'

const TABS = [
  ['payments', 'Payments'],
  ['invoices', 'Processed invoices'],
  ['inventory', 'Inventory'],
  ['vendors', 'Vendor master'],
] as const

export default function LedgerPage() {
  const ledger = useQuery({ queryKey: ['ledger'], queryFn: api.ledger, refetchInterval: 3000 })
  const [tab, setTab] = useState<(typeof TABS)[number][0]>('payments')
  const rows: any[] = ledger.data?.[tab] ?? []
  const cols = rows[0] ? Object.keys(rows[0]).filter((c) => c !== 'id' && c !== 'content_hash') : []
  const paid = (ledger.data?.payments ?? []).reduce((s, p) => s + p.amount_usd, 0)

  return (
    <div className="mx-auto w-full max-w-[1240px] px-7 pb-16 pt-6">
      <div className="mb-4 flex items-end gap-3">
        <div>
          <h2 className="text-xl font-bold text-gray-900 dark:text-white">Ledger</h2>
          <p className="text-xs text-gray-500">The system of record agents read from and Treasury writes to (SQLite).</p>
        </div>
        <div className="ml-auto text-right">
          <div className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Paid through mock bank API</div>
          <div className="text-[21px] font-bold tabular-nums text-emerald-700 dark:text-emerald-400">{money(paid)}</div>
        </div>
      </div>
      <nav className="-mb-px flex gap-1 border-b border-gray-200 dark:border-gray-800">
        {TABS.map(([k, l]) => (
          <button key={k} onClick={() => setTab(k)} className={clsx('inline-flex items-center gap-1 border-b-2 px-3 py-2 text-sm font-medium transition-colors', tab === k ? 'border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300' : 'border-transparent text-gray-500 hover:border-gray-300 hover:text-gray-700')}>
            {l}<span className="ml-1.5 rounded bg-gray-100 px-1.5 py-0.5 text-xs font-medium text-gray-500 dark:bg-gray-800">{ledger.data?.[k]?.length ?? 0}</span>
          </button>
        ))}
      </nav>
      <div className="mt-4">
        {rows.length === 0 ? (
          <Empty title="Nothing here yet" sub="Run some invoices from the inbox." />
        ) : (
          <div className={clsx(card, 'overflow-x-auto')}>
            <table className="min-w-full border-collapse text-xs">
              <thead className="bg-gray-50 text-left text-[10px] uppercase tracking-wide text-gray-400 dark:bg-gray-950/50">
                <tr>{cols.map((c) => <th key={c} className="px-3 py-2">{c.replace(/_/g, ' ')}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i} className="border-t border-gray-100 even:bg-gray-50 dark:border-gray-800 dark:even:bg-gray-950/40">
                    {cols.map((c) => (
                      <td key={c} className={clsx('px-3 py-1.5', typeof r[c] === 'number' && 'text-right tabular-nums')}>
                        {c === 'decision' ? <DecisionPill decision={r[c]} size="xs" /> : /usd|price/.test(c) && typeof r[c] === 'number' ? money(r[c]) : r[c] ?? '—'}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
