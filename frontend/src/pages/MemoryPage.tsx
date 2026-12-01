import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Brain, Plus, Search, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { ago, api } from '../api'
import { btn, card, Empty, input, label, ROLE_STYLE } from '../components/ui'
import type { MemoryItem } from '../types'

const KINDS = [
  ['memory_units', 'Memories'],
  ['entities', 'Entities'],
  ['directives', 'Firm directives'],
  ['mental_models', 'Mental models'],
] as const

export default function MemoryPage() {
  const qc = useQueryClient()
  const banks = useQuery({ queryKey: ['banks'], queryFn: api.banks, refetchInterval: 5000 })
  const graph = useQuery({ queryKey: ['directives'], queryFn: api.directives })
  const [bank, setBank] = useState('firm')
  const [kind, setKind] = useState<string>('memory_units')
  const [q, setQ] = useState('')
  const items = useQuery({ queryKey: ['bank', bank, kind, q], queryFn: () => api.bank(bank, kind, q), refetchInterval: 5000 })
  const forget = useMutation({ mutationFn: (m: MemoryItem) => api.forget(kind, m.id), onSuccess: () => { qc.invalidateQueries({ queryKey: ['bank'] }); qc.invalidateQueries({ queryKey: ['banks'] }) } })
  const resetMem = useMutation({ mutationFn: () => api.reset({ ledger: false, memory: true }), onSuccess: () => { qc.invalidateQueries(); toast('Learned memories cleared (firm directives kept)') } })

  const agentBanks = (graph.data?.graph.nodes ?? []).map((n) => ({ id: n.id, title: n.title, role: n.role }))
  const allBanks = [{ id: 'firm', title: 'Firm', role: 'firm' }, ...agentBanks]
  const count = (id: string) => banks.data?.find((b) => b.bank_id === id)
  const canAdd = bank === 'firm' && (kind === 'directives' || kind === 'mental_models' || kind === 'memory_units')

  return (
    <div className="mx-auto flex w-full max-w-[1240px] gap-5 px-7 pb-16 pt-6">
      <aside className="w-[230px] shrink-0">
        <h2 className="mb-1 text-xl font-bold text-gray-900 dark:text-white">Memory</h2>
        <p className="mb-4 text-xs text-gray-500">Local agent memory: one bank per agent plus a shared firm bank. Agents write only to their own bank.</p>
        <div className="space-y-1">
          {allBanks.map((b) => {
            const c = count(b.id)
            const total = c ? c.memory_units + c.entities + c.directives + c.mental_models : 0
            return (
              <button key={b.id} onClick={() => setBank(b.id)}
                className={clsx('flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm', bank === b.id ? 'bg-blue-50 font-medium text-blue-700 dark:bg-blue-900/30 dark:text-blue-200' : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800')}>
                <span>{b.role === 'firm' ? '🏛️' : ROLE_STYLE[b.role]?.emoji}</span>
                <span>{b.title}</span>
                <span className="ml-auto rounded-full bg-gray-100 px-1.5 text-[10px] text-gray-500 dark:bg-gray-800">{total}</span>
              </button>
            )
          })}
        </div>
        <button className={clsx(btn.tiny, 'mt-4')} onClick={() => confirm('Forget everything the agents learned? Firm directives and mental models are kept.') && resetMem.mutate()}>
          <Trash2 className="h-3 w-3" /> Clear learned memories
        </button>
      </aside>

      <div className="min-w-0 flex-1">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="flex gap-1">
            {KINDS.map(([k, l]) => (
              <button key={k} onClick={() => setKind(k)} className={clsx('rounded-md px-2 py-1 text-[11px] font-medium', kind === k ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300' : 'text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800')}>
                {l} <span className="opacity-60">{(count(bank) as any)?.[k] ?? 0}</span>
              </button>
            ))}
          </div>
          {kind === 'memory_units' || kind === 'entities' ? (
            <div className="relative ml-auto">
              <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={kind === 'entities' ? 'Filter by name' : 'Full-text recall (FTS5)'} className="w-60 rounded-md border border-gray-200 bg-white py-1 pl-7 pr-2 text-xs focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 dark:border-gray-700 dark:bg-gray-900" />
            </div>
          ) : null}
        </div>

        {canAdd && <AddMemory bank={bank} kind={kind} />}

        <div className="space-y-2">
          {items.data?.map((m) => (
            <div key={m.id} className={clsx(card, 'group flex gap-3 px-4 py-3')}>
              <Brain className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
              <div className="min-w-0 flex-1 text-sm">
                {kind === 'memory_units' && <p className="text-gray-800 dark:text-gray-200">{m.content}</p>}
                {kind === 'entities' && (
                  <>
                    <div className="font-medium">{m.name} <span className="text-xs font-normal text-gray-400">{m.kind}</span></div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {Object.entries(m.attributes ?? {}).map(([k, v]) => (
                        <span key={k} className="rounded-full bg-gray-100 px-2 py-0.5 text-[10px] text-gray-600 dark:bg-gray-800 dark:text-gray-300">{k}: {Array.isArray(v) ? v.join(', ') || '—' : String(v)}</span>
                      ))}
                    </div>
                  </>
                )}
                {kind === 'directives' && <p><span className="mr-1 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-medium text-blue-700 dark:bg-blue-900/30 dark:text-blue-300">{m.scope ?? 'general'}</span>{m.statement}</p>}
                {kind === 'mental_models' && (<><div className="font-medium">{m.label}</div><p className="text-xs text-gray-600 dark:text-gray-300">{m.summary}</p><p className="mt-0.5 text-[11px] text-gray-400">applies when: {m.applies_when}</p></>)}
                <div className="mt-1 flex flex-wrap gap-1 text-[10px] text-gray-400">
                  {ago(m.created_at)}{m.source && <span>· {m.source}</span>}
                  {m.tags?.slice(0, 5).map((t) => <span key={t} className="rounded-full bg-gray-100 px-1.5 dark:bg-gray-800">{t}</span>)}
                </div>
              </div>
              <button className="self-start rounded p-1 text-gray-300 opacity-0 hover:text-red-500 group-hover:opacity-100" title="Forget" onClick={() => forget.mutate(m)}><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
          {items.data && !items.data.length && (
            <Empty icon={<Brain className="h-10 w-10" />} title="Nothing in this bank yet" sub={bank === 'firm' ? 'Treasury writes an outcome here after every run.' : 'This agent retains up to two facts per turn: lessons about vendors, accepted premiums, red flags.'} />
          )}
        </div>
      </div>
    </div>
  )
}

function AddMemory({ bank, kind }: { bank: string; kind: string }) {
  const qc = useQueryClient()
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  const [c, setC] = useState('')
  const add = useMutation({
    mutationFn: () => api.remember(bank, kind, kind === 'directives' ? { statement: a, scope: b || 'general' } : kind === 'mental_models' ? { label: a, summary: b, applies_when: c } : { content: a, tags: b ? b.split(',').map((x) => x.trim()) : [], source: 'human' }),
    onSuccess: () => { setA(''); setB(''); setC(''); qc.invalidateQueries({ queryKey: ['bank'] }); qc.invalidateQueries({ queryKey: ['banks'] }); toast.success('Saved to the firm bank', { description: 'Every agent recalls it from its next turn.' }) },
  })
  return (
    <div className={clsx(card, 'mb-3 space-y-2 p-3')}>
      <div className={label}>Teach the agents (firm bank)</div>
      <div className="flex gap-2">
        <input className={input} placeholder={kind === 'directives' ? 'e.g. Always escalate first invoices from a new vendor over $5,000' : kind === 'mental_models' ? 'Label' : 'A fact every agent should know'} value={a} onChange={(e) => setA(e.target.value)} />
        <input className={clsx(input, 'max-w-[180px]')} placeholder={kind === 'directives' ? 'scope (approval…)' : kind === 'mental_models' ? 'Summary' : 'tags, comma separated'} value={b} onChange={(e) => setB(e.target.value)} />
        {kind === 'mental_models' && <input className={clsx(input, 'max-w-[180px]')} placeholder="Applies when…" value={c} onChange={(e) => setC(e.target.value)} />}
        <button className={btn.primary} disabled={!a || add.isPending} onClick={() => add.mutate()}><Plus className="h-3.5 w-3.5" /> Add</button>
      </div>
    </div>
  )
}
