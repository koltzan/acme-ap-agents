import { useMutation, useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { ExternalLink, FileText, Layers, Play, Search, Upload, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { api, money } from '../api'
import { DocViewer } from '../components/DocViewer'
import { AgentAvatar, Badge, btn, card, DecisionPill, Skeleton } from '../components/ui'

// What each sample is designed to test (a hint for the reviewer; the agents never see this).
const HINTS: Record<string, [string, string]> = {
  'invoice_1001.txt': ['Clean', 'green'],
  'invoice_1002.txt': ['Typos · over stock', 'red'],
  'invoice_1003.txt': ['Fraud signals', 'red'],
  'invoice_1004.json': ['Clean', 'green'],
  'invoice_1004_revised.json': ['Revision of a paid invoice', 'amber'],
  'invoice_1005.json': ['Address change · over stock', 'red'],
  'invoice_1006.csv': ['Clean', 'green'],
  'invoice_1007.csv': ["Vendor's math is wrong", 'red'],
  'invoice_1008.txt': ['E-mail · unknown items', 'red'],
  'invoice_1009.json': ['Negative qty · no vendor', 'red'],
  'invoice_1010.txt': ['Rush premium +20%', 'amber'],
  'invoice_1011.pdf': ['PDF', 'blue'],
  'invoice_1011.txt': ['Same invoice as the PDF', 'purple'],
  'invoice_1012.pdf': ['OCR damage · renamed vendor', 'amber'],
  'invoice_1012.txt': ['Same invoice as the PDF', 'purple'],
  'invoice_1013.json': ['Split-line stock overrun', 'red'],
  'invoice_1013.pdf': ['Same invoice as the JSON', 'purple'],
  'invoice_1014.xml': ['Billed in EUR', 'amber'],
  'invoice_1015.csv': ['Clean', 'green'],
  'invoice_1016.json': ['Unknown SKU (WidgetC)', 'red'],
}
const EXT_TONE: Record<string, string> = { txt: 'default', pdf: 'red', json: 'blue', csv: 'green', xml: 'purple', eml: 'sky' }
const fmtTime = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'

export default function InboxPage() {
  const nav = useNavigate()
  const files = useQuery({ queryKey: ['invoices'], queryFn: api.invoices, refetchInterval: 4000 })
  const dir = useQuery({ queryKey: ['directives'], queryFn: api.directives })
  const [sel, setSel] = useState<string | null>(null)
  const [q, setQ] = useState('')
  const preview = useQuery({ queryKey: ['invoice', sel], queryFn: () => api.invoiceText(sel!), enabled: !!sel })
  const upload = useRef<HTMLInputElement>(null)

  const run = useMutation({ mutationFn: (f: string) => api.startRun(f), onSuccess: (r) => nav(`/runs/${r.run_id}`), onError: (e) => toast.error('Could not start', { description: String(e) }) })
  const up = useMutation({ mutationFn: (f: File) => api.uploadRun(f), onSuccess: (r) => nav(`/runs/${r.run_id}`), onError: (e) => toast.error('Upload failed', { description: String(e) }) })
  const batch = useMutation({
    mutationFn: () => api.batch(),
    onSuccess: (b) => { toast.success(`Batch started: ${b.count} invoices`, { description: 'Fresh start: ledger, learned memory and agent wiki pages were reset. Watch them land in Logs.' }); nav('/runs') },
  })

  const rows = useMemo(
    () => (files.data ?? []).filter((f) => !q || [f.name, f.vendor, f.invoice_number].some((x) => x?.toLowerCase().includes(q.toLowerCase()))),
    [files.data, q],
  )
  const selected = files.data?.find((f) => f.name === sel)

  return (
    <div className="flex h-full min-h-0 flex-col gap-4 px-6 pb-4 pt-5">
      <div className="flex flex-wrap items-end gap-4">
        <div>
          <h2 className="font-serif text-[26px] font-semibold tracking-[-0.4px] text-gray-900 dark:text-white">Accounts payable, handled by agents.</h2>
          <p className="mt-1 max-w-2xl text-sm text-gray-500">
            Hand an invoice to <b>Intake</b>. Four LLM agents and a gated Treasury pass a single baton along the directive graph. Each reads the notes left
            for it, recalls what it knows from memory and the wiki, does its job and hands off. Guardrails sit between every pass.
          </p>
        </div>
        <div className="ml-auto flex gap-2">
          <input ref={upload} type="file" className="hidden" accept=".txt,.pdf,.json,.csv,.xml,.eml" onChange={(e) => e.target.files?.[0] && up.mutate(e.target.files[0])} />
          <button className={btn.secondary} onClick={() => upload.current?.click()} disabled={up.isPending}><Upload className="h-3.5 w-3.5" /> Upload invoice</button>
          <button className={btn.primaryMd} onClick={() => batch.mutate()} disabled={batch.isPending}><Layers className="h-4 w-4" /> Run the whole inbox</button>
        </div>
      </div>

      {dir.data && (
        <div className={clsx(card, 'flex flex-wrap items-center gap-3 px-4 py-2.5')}>
          <span className="text-[12px] font-bold uppercase tracking-[1.2px] text-blue-600">The desk</span>
          {dir.data.graph.nodes.map((n, i) => (
            <div key={n.id} className="flex items-center gap-2">
              {i > 0 && <span className="text-gray-300 dark:text-gray-600">→</span>}
              <AgentAvatar role={n.role} title={n.title} size="sm" />
              <div className="leading-tight">
                <div className="text-xs font-semibold text-gray-800 dark:text-gray-100">{n.title}</div>
                <div className="text-[10px] text-gray-400">{n.role === 'treasury' ? 'payment gate' : (n.model ?? dir.data.default_model).replace('grok-4.20-0309-', 'grok ')}</div>
              </div>
            </div>
          ))}
          <span className="ml-auto font-mono text-[10px] text-gray-400">directive graph v{dir.data.version}</span>
        </div>
      )}

      <div className="flex min-h-0 flex-1 gap-4">
        <div className={clsx(card, 'flex min-w-0 flex-1 flex-col overflow-hidden')}>
          <div className="flex items-center gap-2 border-b border-gray-100 px-4 py-2.5 dark:border-gray-800">
            <span className="text-sm font-semibold">Inbox</span>
            <span className="rounded bg-gray-100 px-1.5 py-0.5 text-xs font-medium text-gray-500 dark:bg-gray-800">{files.data?.length ?? 0}</span>
            <div className="relative ml-auto">
              <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search vendor, invoice, file" className="w-56 rounded-md border border-gray-200 bg-white py-1 pl-7 pr-2 text-xs placeholder:text-gray-400 focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 dark:border-gray-700 dark:bg-gray-900" />
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <table className="min-w-full text-xs">
              <thead className="sticky top-0 z-10 bg-gray-50 text-left text-[10px] uppercase tracking-wide text-gray-400 dark:bg-gray-950">
                <tr><th className="px-4 py-2">Received</th><th>File</th><th className="hidden lg:table-cell">Vendor</th><th>Invoice</th><th className="hidden xl:table-cell">Dated</th><th className="text-right">Amount</th><th className="hidden pl-4 2xl:table-cell">Hint</th><th className="pl-3 pr-4">Last run</th></tr>
              </thead>
              <tbody>
                {files.isLoading && Array.from({ length: 8 }).map((_, i) => <tr key={i}><td colSpan={8} className="px-4 py-1.5"><Skeleton className="h-5" /></td></tr>)}
                {rows.map((f) => {
                  const hint = HINTS[f.name]
                  return (
                    <tr key={f.name} onClick={() => setSel(sel === f.name ? null : f.name)} onDoubleClick={() => run.mutate(f.name)}
                      className={clsx('cursor-pointer border-t border-gray-100 dark:border-gray-800', sel === f.name ? 'bg-blue-50 dark:bg-blue-900/20' : 'hover:bg-gray-50 dark:hover:bg-gray-800/40')}>
                      <td className="whitespace-nowrap px-4 py-2 tabular-nums text-gray-500">{fmtTime(f.received_at)}</td>
                      <td className="whitespace-nowrap"><span className="inline-flex items-center gap-1.5"><FileText className="h-3.5 w-3.5 text-gray-400" /><span className="font-mono text-[11px]">{f.name}</span><Badge tone={EXT_TONE[f.ext] ?? 'default'} className="!px-1.5 !text-[9px] uppercase">{f.ext}</Badge></span></td>
                      <td className="hidden max-w-[180px] truncate text-gray-700 dark:text-gray-300 lg:table-cell">{f.vendor ?? <span className="text-gray-400">—</span>}</td>
                      <td className="whitespace-nowrap font-medium">{f.invoice_number ?? '—'}</td>
                      <td className="hidden whitespace-nowrap tabular-nums text-gray-500 xl:table-cell">{f.invoice_date ?? '—'}</td>
                      <td className="whitespace-nowrap text-right tabular-nums">{f.total != null ? (f.currency && f.currency !== 'USD' ? `${f.currency} ${f.total.toLocaleString(undefined, { minimumFractionDigits: 2 })}` : money(f.total)) : '—'}</td>
                      <td className="hidden pl-4 2xl:table-cell">{hint && <Badge tone={hint[1]} className="!text-[10px]">{hint[0]}</Badge>}</td>
                      <td className="whitespace-nowrap pl-3 pr-4">
                        {f.last_run ? <Link to={`/runs/${f.last_run.run_id}`} onClick={(e) => e.stopPropagation()}><DecisionPill decision={f.last_run.decision} status={f.last_run.status} size="xs" /></Link> : <span className="text-[10px] text-gray-400">not run</span>}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="border-t border-gray-100 px-4 py-1.5 text-[10px] text-gray-400 dark:border-gray-800">
            Vendor, invoice and amount are a quick parser preview so you can find files. The Intake agent re-reads every document with the LLM. Click a row to preview it, double-click to run it.
          </div>
        </div>

        {sel && selected && (
          <aside className={clsx(card, 'flex w-[44%] min-w-[340px] max-w-[640px] shrink-0 flex-col overflow-hidden animate-fade-slide-in')}>
            <div className="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
              <div className="flex items-center gap-2">
                <span className="truncate text-sm font-semibold">{selected.vendor ?? sel}</span>
                <button className={clsx(btn.primary, 'ml-auto shrink-0 whitespace-nowrap')} onClick={() => run.mutate(sel)} disabled={run.isPending}><Play className="h-3.5 w-3.5" /> Hand to Intake</button>
                <button className={btn.ghost} onClick={() => setSel(null)} title="Close preview"><X className="h-4 w-4" /></button>
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-gray-500">
                <span className="font-mono">{sel}</span>
                <span>received {fmtTime(selected.received_at)}</span>
                <span>{(selected.bytes / 1024).toFixed(1)} KB</span>
                {selected.last_run && <Link className="inline-flex items-center gap-0.5 text-blue-600 hover:underline" to={`/runs/${selected.last_run.run_id}`}>last run <ExternalLink className="h-3 w-3" /></Link>}
              </div>
            </div>
            <DocViewer key={sel} name={sel} ext={selected.ext} text={preview.data?.text} />
          </aside>
        )}
      </div>
    </div>
  )
}
